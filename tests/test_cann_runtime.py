import os
import struct
import subprocess
import threading
from pathlib import Path

import pytest

from test_integration_settings import integration_app
from test_model_runtime import gguf, local_runtime, wait_task


MAPPING = '''NPU ID  Chip ID  Chip Logic ID  Chip Name
0       0        2              Ascend 910B3
0       1        -              Mcu
1       0        3              Ascend 910B3
'''


def npu_check():
    return {'status':'available', 'message':'', 'toolkit':{'ready':True,'version':'9.2.0'},
            'devices':[{'index':2,'npu_id':0,'chip_id':0,'name':'Ascend 910B3',
                        'total_bytes':32*1024**3,'available_bytes':30*1024**3,'backend':'cann'}]}


def test_npu_detection_maps_logical_devices_and_hbm_without_nvidia(monkeypatch):
    from card_audit.integrations import cann
    monkeypatch.setattr(cann,'host_platform',lambda:dict(system='Linux',arch='arm64',supported=True))
    monkeypatch.setattr(cann.shutil,'which',lambda name:'/usr/local/bin/npu-smi' if name=='npu-smi' else None)
    monkeypatch.setattr(cann,'toolkit_info',lambda:dict(ready=True,version='9.2.0',env_script='/opt/cann/set_env.sh'))
    def run(args, **kwargs):
        if args[1:]==['info','-m']: value=MAPPING
        elif '-t' in args and args[args.index('-t')+1]=='memory':
            assert args[-4:]==['-i', '0' if args[-3]=='0' else '1','-c','0']
            value='DDR Capacity(MB) : 0\nHBM Capacity(MB) : 32768\n'
        elif '-t' in args and args[args.index('-t')+1]=='usages':value='HBM Usage Rate(%) : 10\n'
        else:raise AssertionError(args)
        return subprocess.CompletedProcess(args,0,value,'')
    monkeypatch.setattr(cann.subprocess,'run',run)
    info=cann.detect_npus()
    assert info['status']=='available'
    assert [d['index'] for d in info['devices']]==[2,3]
    assert all(d['total_bytes']==32*1024**3 for d in info['devices'])
    assert all(28*1024**3<d['available_bytes']<29*1024**3 for d in info['devices'])


def test_npu_query_failure_does_not_report_no_hardware_or_fall_back(monkeypatch):
    from card_audit.integrations import cann
    monkeypatch.setattr(cann,'host_platform',lambda:dict(system='Linux',arch='arm64',supported=True))
    monkeypatch.setattr(cann.shutil,'which',lambda name:'/usr/local/bin/npu-smi')
    monkeypatch.setattr(cann,'toolkit_info',lambda:dict(ready=True,version='9.2.0'))
    monkeypatch.setattr(cann.subprocess,'run',lambda *a,**k:subprocess.CompletedProcess(a,1,'','permission denied'))
    info=cann.detect_npus()
    assert info['status']=='unknown' and info['devices']==[]
    assert '权限' in info['message']


@pytest.mark.parametrize('kind',['missing','toolkit','memory','capacity'])
def test_cann_resources_reject_unusable_device(kind):
    from card_audit.integrations.hardware import validate_resources
    npu=npu_check()
    if kind=='missing':npu['devices']=[]
    elif kind=='toolkit':npu['toolkit']['ready']=False
    elif kind=='memory':npu['devices'][0]['available_bytes']=None
    else:npu['devices'][0]['available_bytes']=1
    check={'memory':{'available_bytes':64*1024**3},'npu':npu}
    with pytest.raises(ValueError,match='NPU|CANN|昇腾'):
        validate_resources(check,{'required_bytes':10*1024**3,'weight_bytes':8*1024**3},'cann',2)


def test_cann_api_accepts_backend_and_reports_missing_environment(integration_app,monkeypatch):
    from card_audit.integrations import cann
    app,client=integration_app
    monkeypatch.setattr(cann,'host_platform',lambda:dict(system='Windows',arch='x64',supported=True))
    response=client.post('/api/models/runtime/install',json={'backend':'cann'})
    assert response.status_code==202
    result=wait_task(app.state.integrations.runtime)
    assert result['status']=='failed' and 'Linux' in result['message']


def test_catalog_excludes_vocab_zero_tensor_corrupt_and_split_files(tmp_path):
    from card_audit.integrations.library import ModelLibrary
    library=ModelLibrary(tmp_path)
    gguf(library.models/'real.gguf')
    vocab=gguf(library.models/'ggml-vocab-starcoder.gguf')
    body=bytearray(vocab.read_bytes());struct.pack_into('<Q',body,8,0);vocab.write_bytes(body)
    (library.models/'corrupt.gguf').write_bytes(b'GGUF broken')
    gguf(library.models/'split.gguf',**{'split.count':2})
    assert [m['id'] for m in library.catalog()]==['real.gguf']


def test_zero_tensor_file_cannot_be_deployed_even_with_capacity_metadata(tmp_path):
    from card_audit.integrations.hardware import inspect_gguf
    model=gguf(tmp_path/'vocab.gguf')
    body=bytearray(model.read_bytes());struct.pack_into('<Q',body,8,0);model.write_bytes(body)
    with pytest.raises(ValueError,match='权重|张量'):inspect_gguf(model)


def prepare_cann_runtime(manager,monkeypatch):
    from card_audit.integrations import cann, runtime
    binary=manager.library.root/'runtime/llama-cann/bin/llama-server'
    binary.parent.mkdir(parents=True,exist_ok=True);binary.touch();binary.chmod(0o755)
    manager.store.task('_runtime_install_cann',{'file':'bin/llama-server','backend':'cann',
        'version':'local','platform':{'system':'Linux','arch':'arm64','supported':True}})
    monkeypatch.setattr(cann,'host_platform',lambda:dict(system='Linux',arch='arm64',supported=True))
    monkeypatch.setattr(cann,'runtime_environment',lambda *_:dict(os.environ))
    monkeypatch.setattr(runtime.hardware,'detect_hardware',lambda _:dict(errors=[],
        memory={'available_bytes':64*1024**3},disk={'free_bytes':64*1024**3},
        gpu={'devices':[]},npu=npu_check()))


def test_cann_deploy_start_stop_uses_selected_npu_and_preserves_model(local_runtime,monkeypatch):
    from card_audit.integrations.schemas import Deployment
    manager,original=local_runtime
    prepare_cann_runtime(manager,monkeypatch)
    monkeypatch.setenv('CARD_AUDIT_TEST_CANN','2')
    payload=Deployment(**{**original.model_dump(),'device':'cann','gpu_index':2,
                          'check_id':manager.check()['check_id']})
    manager.deploy(payload);assert wait_task(manager)['status']=='completed',manager.status()
    manager.start();assert wait_task(manager)['status']=='completed',manager.status()
    process=manager.process
    assert manager.state=='running' and manager.loaded['device']=='cann'
    assert 'CANN2' in manager.logs()
    manager.stop();assert wait_task(manager)['status']=='completed'
    assert process.poll() is not None and manager.library.model(payload.model_file).exists()


def test_cann_start_rejects_cpu_only_component(local_runtime,monkeypatch):
    manager,payload=local_runtime
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    prepare_cann_runtime(manager,monkeypatch)
    manager.deployment['device']='cann';manager.deployment['gpu_index']=2
    manager.start();result=wait_task(manager)
    assert result['status']=='failed' and 'CANN' in result['message']
    assert manager.process is None


def test_cann_missing_offload_log_allows_start_with_visible_warning(local_runtime,monkeypatch):
    manager,payload=local_runtime
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    prepare_cann_runtime(manager,monkeypatch)
    monkeypatch.setenv('CARD_AUDIT_TEST_CANN','2')
    monkeypatch.setenv('CARD_AUDIT_TEST_NO_OFFLOAD','1')
    manager.deployment['device']='cann';manager.deployment['gpu_index']=2
    manager.start();result=wait_task(manager)
    assert result['status']=='completed', result
    report=manager.status()['offload_verification']
    assert report['status']=='warning' and report['warning']
    assert report['requested_device']=='CANN2' and report['observed_offloaded_layers'] is None
    assert {e['kind'] for e in report['evidence']} >= {'device_probe','launch_request'}
    assert 'card_audit.launch' in manager.logs()
    assert manager.process is not None
    manager.stop();assert wait_task(manager)['status']=='completed'


@pytest.mark.parametrize('line',[
    'load_tensors: layer 0 assigned to device CANN2',
    'load_tensors: CANN2 model buffer size = 1024.00 MiB',
    'CANN2\nload_tensors: offloaded 25/25 layers to GPU',
])
def test_cann_offload_accepts_native_evidence_variants(tmp_path,line):
    from card_audit.integrations.cann import verify_offload
    path=tmp_path/'model.log';path.write_text(line)
    report=verify_offload(path,2)
    assert report['status']=='confirmed' and not report['warning']
    assert any(e['kind']=='runtime_log' for e in report['evidence'])


def test_cann_launch_request_or_other_device_cannot_fake_observed_offload(tmp_path):
    from card_audit.integrations.cann import verify_offload
    path=tmp_path/'model.log'
    path.write_text('card_audit.launch {"device":"CANN2","requested_gpu_layers":999}\nCANN0 offloaded 25/25 layers\n')
    report=verify_offload(path,2)
    assert report['status']=='warning' and report['observed_offloaded_layers'] is None


def test_cann_memory_growth_is_reported_without_claiming_process_ownership(tmp_path):
    from card_audit.integrations.cann import verify_offload
    path=tmp_path/'model.log';path.write_text('model loaded\nlistening\n')
    before=npu_check();after=npu_check();after['devices'][0]['available_bytes']-=8*1024**3
    report=verify_offload(path,2,before=before,after=after)
    assert report['memory_delta_bytes']==8*1024**3
    assert report['status']=='warning'
    assert any(e['kind']=='device_memory' for e in report['evidence'])


def test_cann_auto_resume_reopens_saved_deployment(local_runtime,monkeypatch):
    from card_audit.integrations.runtime import RuntimeManager
    from card_audit.integrations.schemas import Deployment
    manager,original=local_runtime
    prepare_cann_runtime(manager,monkeypatch)
    monkeypatch.setenv('CARD_AUDIT_TEST_CANN','2')
    monkeypatch.setenv('CARD_AUDIT_TEST_THINKING','1')
    monkeypatch.setenv('CARD_AUDIT_TEST_NO_OFFLOAD','1')
    payload=Deployment(**{**original.model_dump(),'device':'cann','gpu_index':2,'check_id':manager.check()['check_id']})
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    version,config=manager.store.read('models')
    config.update(auto_start=True,active={'source':'local','deployment_id':manager.deployment['id']})
    manager.store.save('models',version,config)
    manager.shutdown()
    reopened=RuntimeManager(manager.store)
    try:
        reopened.resume();assert wait_task(reopened)['status']=='completed',reopened.status()
        assert reopened.state=='running' and reopened.deployment['device']=='cann'
        assert reopened.status()['offload_verification']['status']=='warning'
        process=reopened.process
    finally:reopened.shutdown()
    assert process.poll() is not None
