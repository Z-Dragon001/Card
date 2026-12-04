import struct
import threading
import time
from pathlib import Path

import pytest
from test_integration_settings import integration_app


def gguf(path, **metadata):
    values={'general.architecture':'qwen2','general.file_type':1,'qwen2.block_count':24,'qwen2.embedding_length':2048,
            'qwen2.attention.head_count':16,'qwen2.attention.head_count_kv':2,'qwen2.context_length':32768}
    values.update(metadata)
    def string(value):
        data=value.encode();return struct.pack('<Q',len(data))+data
    data=b'GGUF'+struct.pack('<IQQ',3,1,len(values))
    for key,value in values.items():
        data+=string(key)+struct.pack('<I',8 if isinstance(value,str) else 4)
        data+=string(value) if isinstance(value,str) else struct.pack('<I',value)
    data+=string('test.weight')+struct.pack('<IQQIQ',2,2,2,0,0)
    data+=b'\0'*((-len(data))%32)+b'\0'*16
    path.write_bytes(data)
    return path


def test_gguf_capacity_accounts_for_context_and_concurrency(tmp_path):
    from card_audit.integrations.hardware import inspect_gguf, capacity
    info=inspect_gguf(gguf(tmp_path/'model.gguf'))
    one=capacity(info,4096,1)
    two=capacity(info,4096,2)
    assert two['kv_bytes']==2*one['kv_bytes']
    assert one['kv_bytes']==100663296
    assert two['required_bytes']>one['required_bytes']
    with pytest.raises(ValueError):capacity(info,65536,1)


def test_invalid_and_split_gguf_rejected(tmp_path):
    from card_audit.integrations.hardware import inspect_gguf
    bad=tmp_path/'bad.gguf';bad.write_bytes(b'not a model')
    with pytest.raises(ValueError):inspect_gguf(bad)
    with pytest.raises(ValueError):inspect_gguf(gguf(tmp_path/'split.gguf',**{'split.count':2}))


def test_unknown_gpu_is_not_a_usable_device(tmp_path,monkeypatch):
    from card_audit.integrations import hardware
    monkeypatch.setattr(hardware,'detect_gpus',lambda: {'status':'unknown','devices':[],'message':'权限不足'})
    check=hardware.detect_hardware(tmp_path)
    assert check['gpu']['status']=='unknown'
    check['memory']['available_bytes']=8*1024**3
    with pytest.raises(ValueError,match='GPU'):
        hardware.validate_resources(check,dict(required_bytes=1000,weight_bytes=100), 'cuda',0)


def test_insufficient_ram_blocks_cpu(tmp_path):
    from card_audit.integrations.hardware import validate_resources
    check={'memory':{'available_bytes':1024},'disk':{'free_bytes':1024},'gpu':{'status':'unknown','devices':[]}}
    with pytest.raises(ValueError,match='内存'):
        validate_resources(check,dict(required_bytes=2048,weight_bytes=100),'cpu',0)


def test_request_limit_queues_and_releases_after_failure():
    from card_audit.integrations.runtime import RequestGate
    gate=RequestGate(1)
    started=threading.Event();release=threading.Event();entered=[]
    def first():
        with gate.slot():
            entered.append(1);started.set();release.wait(3)
    def second():
        with gate.slot():entered.append(2)
    a=threading.Thread(target=first);b=threading.Thread(target=second)
    a.start();assert started.wait(2);b.start();time.sleep(.03)
    assert entered==[1]
    release.set();a.join(3);b.join(3)
    assert entered==[1,2] and gate.active==0
    with pytest.raises(RuntimeError):
        with gate.slot():raise RuntimeError('fail')
    with gate.slot():assert gate.active==1
    gate.close()
    with pytest.raises(ValueError):
        with gate.slot():pass


def test_download_url_is_not_arbitrary_network_access():
    from card_audit.integrations.downloads import validate_model_url
    for url in ['http://huggingface.co/a','https://evil.example/model.gguf','https://huggingface.co.evil/a']:
        with pytest.raises(ValueError):validate_model_url(url)
    assert validate_model_url('https://huggingface.co/org/repo/resolve/main/model.gguf')


def test_unchecked_deployment_rejected_by_manager(integration_app):
    app,_=integration_app
    from card_audit.integrations.schemas import Deployment
    with pytest.raises(ValueError,match='检测'):
        app.state.integrations.runtime.deploy(Deployment(check_id='unknown'))


@pytest.fixture
def local_runtime(integration_app, tmp_path, monkeypatch, free_tcp_port):
    import sys
    from card_audit.integrations import runtime
    from card_audit.integrations.schemas import Deployment
    manager = integration_app[0].state.integrations.runtime
    monkeypatch.setattr(runtime.hardware, 'detect_hardware', lambda _: {
        'errors': [], 'memory': {'available_bytes': 32*1024**3},
        'disk': {'free_bytes': 32*1024**3}, 'gpu': {'status':'unknown','devices':[]}})
    real_popen = runtime.subprocess.Popen
    helper = str(Path(__file__).parent/'helpers'/'local_model_server.py')
    def popen(command, **kwargs):
        return real_popen([sys.executable, helper, *command[1:]], **kwargs)
    monkeypatch.setattr(runtime.subprocess, 'Popen', popen)
    import os
    executable = manager.library.runtime/('llama-server.exe' if os.name=='nt' else 'llama-server')
    executable.touch();executable.chmod(0o755)
    gguf(manager.directory/'model.gguf')
    payload = Deployment(check_id=manager.check()['check_id'],
        model_file='model.gguf', port=free_tcp_port)
    return manager, payload


def wait_task(manager):
    manager.worker.join(10)
    assert not manager.worker.is_alive()
    return manager.status()['task']


def test_deploy_start_stop_and_proxy_isolation(local_runtime, monkeypatch):
    manager, payload = local_runtime
    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv('ALL_PROXY', 'http://127.0.0.1:1')
    monkeypatch.delenv('NO_PROXY', raising=False)
    manager.deploy(payload)
    assert wait_task(manager)['status'] == 'completed', manager.status()
    assert manager.status()['state'] == 'stopped' and manager.process is None
    assert manager.deployment['model_file'] == payload.model_file
    manager.start()
    assert wait_task(manager)['status'] == 'completed', manager.status()
    process = manager.process
    assert manager.status()['state'] == 'running'
    manager.stop()
    assert wait_task(manager)['status'] == 'completed'
    assert process.poll() is not None and manager.library.model(payload.model_file).exists()
    assert manager.status()['state'] == 'stopped'


def test_cancel_during_generation_never_publishes_running(local_runtime, monkeypatch):
    from card_audit.integrations import runtime
    manager, payload = local_runtime
    manager.deploy(payload)
    assert wait_task(manager)['status'] == 'completed', manager.status()
    entered, release = threading.Event(), threading.Event()
    def generation(*a, **k):
        entered.set(); assert release.wait(5)
    monkeypatch.setattr(runtime, 'test_generation', generation)
    manager.start()
    try:
        assert entered.wait(5)
        manager.cancel_task()
    finally:
        release.set()
    assert wait_task(manager)['status'] == 'cancelled'
    assert manager.status()['state'] == 'stopped' and manager.process is None


def test_occupied_port_does_not_terminate_other_server(local_runtime):
    import socket
    manager, payload = local_runtime
    with socket.socket() as server:
        server.bind(('127.0.0.1', payload.port)); server.listen()
        manager.deploy(payload)
        task = wait_task(manager)
        assert task['status'] == 'failed' and '端口' in task['message']
        assert server.getsockname()[1] == payload.port
        assert manager.process is None


def test_force_stop_releases_process_while_request_is_draining(local_runtime):
    manager,payload=local_runtime
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    manager.start();assert wait_task(manager)['status']=='completed'
    process=manager.process
    with manager.gate.slot():
        manager.stop()
        deadline=time.monotonic()+3
        while manager.state!='stopping' and time.monotonic()<deadline:time.sleep(.01)
        manager.stop(force=True)
        assert wait_task(manager)['status']=='completed'
        assert process.poll() is not None and manager.state=='stopped'


def test_cuda_deployment_rejects_cpu_fallback(local_runtime,monkeypatch):
    from card_audit.integrations import runtime
    manager,payload=local_runtime
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    manager.deployment['device']='cuda'
    monkeypatch.setattr(runtime.hardware,'validate_resources',lambda *args:None)
    manager.start()
    task=wait_task(manager)
    assert task['status']=='failed' and 'CUDA' in task['message']
    assert manager.process is None


@pytest.mark.parametrize('action',['cancel','shutdown'])
def test_cuda_probe_is_owned_and_interruptible(local_runtime,monkeypatch,action):
    from card_audit.integrations import runtime
    manager,payload=local_runtime
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    manager.deployment['device']='cuda'
    monkeypatch.setattr(runtime.hardware,'validate_resources',lambda *args:None)
    monkeypatch.setenv('CARD_AUDIT_TEST_GPU_PROBE','block')
    manager.start()
    deadline=time.monotonic()+3
    while manager.process is None and time.monotonic()<deadline:time.sleep(.01)
    process=manager.process
    assert process is not None, 'CUDA probe must be registered as an owned child'
    if action=='cancel':manager.cancel_task()
    else:manager.shutdown()
    assert wait_task(manager)['status']=='cancelled'
    assert process.poll() is not None and manager.status()['state']=='stopped'


def test_shutdown_during_generation_cleans_up_process_and_lease(local_runtime,monkeypatch):
    from card_audit.integrations import runtime
    manager,payload=local_runtime
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    entered,release=threading.Event(),threading.Event()
    def generation(*a,**k):entered.set();release.wait(8)
    monkeypatch.setattr(runtime,'test_generation',generation)
    manager.start();assert entered.wait(5)
    process=manager.process
    closer=threading.Thread(target=manager.shutdown);closer.start()
    try:
        deadline=time.monotonic()+3
        while not manager.closed and time.monotonic()<deadline:time.sleep(.01)
    finally:release.set()
    closer.join(8)
    assert not closer.is_alive() and process.poll() is not None
    assert manager.lease is None and manager.status()['state']=='stopped'
