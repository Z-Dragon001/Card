import io
import os
import tarfile
import threading
from pathlib import Path

import pytest

from test_integration_settings import integration_app
from test_model_downloads import asset
from test_model_runtime import gguf, local_runtime, wait_task


def test_catalog_only_lists_models_inside_project(tmp_path):
    from card_audit.integrations.library import ModelLibrary
    library = ModelLibrary(tmp_path)
    gguf(library.models/'中文模型.gguf')
    (library.models/'nested').mkdir()
    gguf(library.models/'nested'/'second.GGUF')
    (library.models/'download.gguf.part').write_bytes(b'partial')
    (library.models/'notes.txt').write_text('not a model')
    items = library.catalog()
    assert {v['id'] for v in items} == {'中文模型.gguf', 'nested/second.GGUF'}
    assert all(v['size_bytes'] > 0 for v in items)
    assert library.runtime == tmp_path/'runtime'/'llama'
    for bad in ['../outside.gguf', '/tmp/outside.gguf', 'C:\\outside.gguf', 'nested/../中文模型.gguf', 'notes.txt']:
        with pytest.raises(ValueError): library.model(bad)


def test_catalog_and_resolution_reject_external_links(tmp_path):
    from card_audit.integrations.library import ModelLibrary
    library = ModelLibrary(tmp_path)
    outside = gguf(tmp_path/'outside.gguf')
    try: (library.models/'escape.gguf').symlink_to(outside)
    except OSError: pytest.skip('symlinks require OS permission')
    assert library.catalog() == []
    with pytest.raises(ValueError): library.model('escape.gguf')


@pytest.mark.parametrize('machine,backend,main,companion', [
    ('x86_64','cpu','llama-b12359-bin-ubuntu-x64.tar.gz',None),
    ('aarch64','cpu','llama-b12359-bin-ubuntu-arm64.tar.gz',None),
    ('x86_64','cuda','llama-b12359-bin-ubuntu-cuda-12.8-x64.tar.gz','cudart-llama-b12359-bin-ubuntu-cuda-12.8-x64.tar.gz'),
    ('aarch64','cuda','llama-b12359-bin-ubuntu-cuda-13.5-arm64.tar.gz','cudart-llama-b12359-bin-ubuntu-cuda-13.5-arm64.tar.gz'),
])
def test_linux_release_matches_architecture(monkeypatch,machine,backend,main,companion):
    from card_audit.integrations import downloads
    monkeypatch.setattr(downloads.platform,'system',lambda:'Linux')
    monkeypatch.setattr(downloads.platform,'machine',lambda:machine)
    names = [main] + ([companion] if companion else [])
    monkeypatch.setattr(downloads,'_release',lambda _:dict(tag_name='b12359',assets=[asset(n) for n in names]))
    result = downloads.runtime_release(backend)
    assert [v['name'] for v in result['archives']] == names


def tar_bundle(path, entries):
    with tarfile.open(path,'w:gz') as out:
        for name, body, link in entries:
            item = tarfile.TarInfo(name);item.mode=0o755
            if link:
                item.type=tarfile.SYMTYPE;item.linkname=link;out.addfile(item)
            else:
                item.size=len(body);out.addfile(item,io.BytesIO(body))
    return path


def test_linux_archive_materializes_libraries_and_places_cuda_next_to_server(tmp_path):
    from card_audit.integrations.downloads import extract_runtime
    archive = tar_bundle(tmp_path/'runtime.tar.gz',[
        ('llama-b12359/llama-server',b'server',None),
        ('llama-b12359/libllama.so.0',b'library',None),
        ('llama-b12359/libllama.so',b'', 'libllama.so.0'),
    ])
    binary = Path(extract_runtime(archive,tmp_path/'runtime',threading.Event()))
    assert binary.name=='llama-server'
    assert (binary.parent/'libllama.so').read_bytes()==b'library'
    assert not (binary.parent/'libllama.so').is_symlink()
    if os.name!='nt':assert binary.stat().st_mode & 0o111
    companion=tar_bundle(tmp_path/'cuda.tar.gz',[('cudart-llama-b12359/libcudart.so.12',b'cuda',None)])
    extract_runtime(companion,binary.parent,threading.Event(),require_server=False)
    assert (binary.parent/'libcudart.so.12').read_bytes()==b'cuda'


@pytest.mark.parametrize('entries',[
    [('../escape',b'bad',None)],
    [('lib.so',b'', '../escape')],
    [('a',b'','b'),('b',b'','a')],
    [('C:/escape',b'bad',None)],
])
def test_linux_archive_rejects_unsafe_members(tmp_path,entries):
    from card_audit.integrations.downloads import extract_runtime
    path=tar_bundle(tmp_path/'bad.tar.gz',entries)
    with pytest.raises(ValueError):extract_runtime(path,tmp_path/'runtime',threading.Event(),require_server=False)
    assert not (tmp_path/'escape').exists()


def test_start_automatically_selects_local_for_audits(local_runtime,integration_app):
    manager,payload=local_runtime
    service=integration_app[0].state.integrations
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    service.start_local();assert wait_task(manager)['status']=='completed'
    config=service.store.models()
    assert config['active_source']=='local'
    assert service.snapshot().llm.model==payload.model_name


def test_start_does_not_overwrite_concurrent_config(local_runtime,integration_app,monkeypatch):
    from card_audit.integrations import runtime
    manager,payload=local_runtime;service=integration_app[0].state.integrations
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    entered,release=threading.Event(),threading.Event()
    def generation(*a,**k):entered.set();assert release.wait(5)
    monkeypatch.setattr(runtime,'test_generation',generation)
    service.start_local()
    try:
        assert entered.wait(5)
        version,config=service.store.read('models')
        config['source']='external';service.store.save('models',version,config)
    finally:release.set()
    assert wait_task(manager)['status']=='failed'
    assert service.store.models()['source']=='external'
    assert service.store.models()['active_source'] is None
    assert manager.process is None


def test_cancel_after_activation_commit_begins_does_not_kill_ready_model(local_runtime,integration_app,monkeypatch):
    manager,payload=local_runtime;service=integration_app[0].state.integrations
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    entered,release,attempted=threading.Event(),threading.Event(),threading.Event()
    original=service.store.save
    def blocked_save(*a):entered.set();assert release.wait(5);return original(*a)
    monkeypatch.setattr(service.store,'save',blocked_save)
    service.start_local();assert entered.wait(5)
    def cancel():attempted.set();manager.cancel_task()
    canceller=threading.Thread(target=cancel);canceller.start()
    try:
        assert attempted.wait(2)
        # If cancellation is not serialized, this becomes set while save waits.
        manager.cancel.wait(.15)
    finally:release.set()
    canceller.join(5)
    assert not canceller.is_alive()
    assert wait_task(manager)['status']=='completed'
    assert manager.state=='running' and manager.loaded and manager.process
    assert service.store.models()['active_deployment_id']==manager.loaded['id']


def test_catalog_refresh_and_deleted_file_are_checked_again(local_runtime,integration_app):
    manager,payload=local_runtime;client=integration_app[1]
    response=client.get('/api/models/catalog')
    assert response.status_code==200 and response.json()['models'][0]['id']=='model.gguf'
    manager.library.model(payload.model_file).unlink()
    assert client.get('/api/models/catalog').json()=={'models':[]}
    response=client.post('/api/models/deployments',json=payload.model_dump())
    assert response.status_code==422 and '刷新' in response.text


@pytest.mark.parametrize('cancel',[False,True])
def test_failed_or_cancelled_start_preserves_active_source(local_runtime,integration_app,monkeypatch,cancel):
    from card_audit.integrations import runtime
    manager,payload=local_runtime;service=integration_app[0].state.integrations
    manager.deploy(payload);assert wait_task(manager)['status']=='completed'
    version,config=service.store.read('models')
    config['active']=dict(source='external',external=config['external'])
    service.store.save('models',version,config)
    entered,release=threading.Event(),threading.Event()
    def generation(*a,**k):
        entered.set();assert release.wait(5)
        if not cancel:raise ValueError('generation failed')
    monkeypatch.setattr(runtime,'test_generation',generation)
    service.start_local()
    try:
        assert entered.wait(5)
        if cancel:manager.cancel_task()
    finally:release.set()
    assert wait_task(manager)['status']==('cancelled' if cancel else 'failed')
    assert service.store.models()['active_source']=='external'
    assert manager.process is None


def test_auto_start_does_not_override_external_choice(local_runtime,integration_app,monkeypatch):
    manager,_=local_runtime;store=integration_app[0].state.integrations.store
    version,config=store.read('models');config['auto_start']=True
    config['active']=dict(source='external',external=config['external'])
    store.save('models',version,config)
    manager.deployment={'id':'already-deployed'}
    monkeypatch.setattr(manager,'start',lambda:pytest.fail('external active: do not auto-start local'))
    manager.resume()


def test_auto_start_does_not_activate_newly_deployed_unselected_model(local_runtime,integration_app,monkeypatch):
    manager,_=local_runtime;store=integration_app[0].state.integrations.store
    version,config=store.read('models');config['auto_start']=True
    config['active']=dict(source='local',deployment_id='previous',model_name='local-model')
    store.save('models',version,config)
    manager.deployment={'id':'newly-deployed','model_name':'local-model'}
    monkeypatch.setattr(manager,'start',lambda:pytest.fail('only restore the previously active deployment'))
    manager.resume()


def test_install_keeps_relative_component_record_and_last_good_build(integration_app,tmp_path,monkeypatch):
    import shutil
    from card_audit.integrations import downloads
    from card_audit.integrations.library import host_platform
    manager=integration_app[0].state.integrations.runtime
    old=manager.library.runtime/('llama-server.exe' if os.name=='nt' else 'llama-server')
    old.write_bytes(b'old');old.chmod(0o755)
    archive=tar_bundle(tmp_path/'package.tar.gz',[(f'build/{old.name}',b'new',None)])
    metadata=downloads._verified_asset(asset('runtime.tar.gz',archive.read_bytes()))
    monkeypatch.setattr(downloads,'runtime_release',lambda _:dict(version='b-test',platform=host_platform(),archives=[metadata],**metadata))
    monkeypatch.setattr(downloads,'download',lambda url,path,*a:shutil.copyfile(archive,path))
    manager.install('cpu');assert wait_task(manager)['status']=='completed'
    installed=manager.store.task('_runtime_install')
    assert not Path(installed['file']).is_absolute()
    assert manager._runtime_path().read_bytes()==b'new' and old.read_bytes()==b'old'
    record=installed.copy()
    def fail(*a,**k):raise InterruptedError()
    monkeypatch.setattr(downloads,'extract_runtime',fail)
    manager.install('cpu');assert wait_task(manager)['status']=='cancelled'
    assert manager.store.task('_runtime_install')==record
    assert manager._runtime_path().read_bytes()==b'new'
