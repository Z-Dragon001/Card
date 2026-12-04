import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import tarfile
import threading
import time

import pytest

from test_integration_settings import integration_app
from test_model_runtime import wait_task


def elf(machine=183):
    value=bytearray(64);value[:6]=b'\x7fELF\x02\x01';struct.pack_into('<H',value,18,machine)
    return bytes(value)


def setup_host(monkeypatch):
    from card_audit.integrations import cann
    monkeypatch.setattr(cann,'host_platform',lambda:dict(system='Linux',arch='arm64',supported=True))
    monkeypatch.setattr(cann,'runtime_environment',lambda _:dict(os.environ))
    monkeypatch.setattr(cann,'toolkit_info',lambda:dict(ready=True,version='9.2.0'))


def test_import_checks_hash_and_backend_before_replacing_installed_component(integration_app,tmp_path,monkeypatch):
    from card_audit.integrations import cann_install
    setup_host(monkeypatch)
    manager=integration_app[0].state.integrations.runtime
    root=manager.library.root/'runtime/llama-cann';imports=root/'imports';imports.mkdir(parents=True)
    binary=elf()
    manifest={'backend':'cann','version':'validated-build','arch':'arm64',
              'files':{'bin/llama-server':hashlib.sha256(binary).hexdigest()}}
    archive=imports/'runtime.tar.gz'
    with tarfile.open(archive,'w:gz') as out:
        for name,body in [('runtime.json',json.dumps(manifest).encode()),('bin/llama-server',binary)]:
            entry=tarfile.TarInfo(name);entry.size=len(body);entry.mode=0o755;out.addfile(entry,io.BytesIO(body))
    archive.with_suffix(archive.suffix+'.sha256').write_text(hashlib.sha256(archive.read_bytes()).hexdigest())
    monkeypatch.setattr(cann_install,'run',lambda *a,**k:'Available devices:\n  CANN2: Ascend910B\n')
    manager.install('cann');assert wait_task(manager)['status']=='completed',manager.status()
    record=manager.store.task('_runtime_install_cann')
    assert record['backend']=='cann' and record['version']=='validated-build'
    assert manager._runtime_path('cann').read_bytes()==binary
    assert manager.store.task('_runtime_install') is None
    archive.with_suffix(archive.suffix+'.sha256').write_text('0'*64)
    manager.install('cann');task=wait_task(manager)
    assert task['status']=='failed' and '校验' in task['message']
    assert manager.store.task('_runtime_install_cann')==record


def test_existing_component_is_checked_for_architecture_and_cann_devices(tmp_path,monkeypatch):
    from card_audit.integrations import cann_install
    setup_host(monkeypatch)
    binary=tmp_path/'bin/llama-server';binary.parent.mkdir();binary.write_bytes(elf(62));binary.chmod(0o755)
    with pytest.raises(ValueError,match='架构'):
        cann_install.install(tmp_path,threading.Event(),lambda **_:None)
    binary.write_bytes(elf())
    monkeypatch.setattr(cann_install,'run',lambda *a,**k:'Available devices:\n CPU: CPU\n')
    with pytest.raises(ValueError,match='CANN'):
        cann_install.install(tmp_path,threading.Event(),lambda **_:None)


def test_missing_build_tools_gives_actionable_error_without_download(tmp_path,monkeypatch):
    from card_audit.integrations import cann_install
    setup_host(monkeypatch)
    monkeypatch.setattr(cann_install.shutil,'which',lambda name,**kwargs:None)
    with pytest.raises(ValueError,match='cmake|编译依赖'):
        cann_install.install(tmp_path,threading.Event(),lambda **_:None)
    assert not list(tmp_path.glob('build-*'))


def test_build_command_is_cancelled_and_process_reaped(tmp_path):
    from card_audit.integrations import cann_install
    event=threading.Event();pid=tmp_path/'child.pid';log=tmp_path/'build.log';result=[]
    script='import os,time;open("child.pid","w").write(str(os.getpid()));time.sleep(120)'
    def work():
        try:cann_install.run([sys.executable,'-c',script],tmp_path,dict(os.environ),event,log,timeout=20)
        except InterruptedError:result.append('cancelled')
    worker=threading.Thread(target=work);worker.start()
    deadline=time.monotonic()+5
    while not pid.exists() and time.monotonic()<deadline:time.sleep(.02)
    assert pid.exists();event.set();worker.join(5)
    assert result==['cancelled'] and not worker.is_alive()
    import psutil
    assert not psutil.pid_exists(int(pid.read_text()))


def test_cann_environment_is_loaded_without_changing_parent(tmp_path,monkeypatch):
    from card_audit.integrations import cann
    monkeypatch.setattr(cann,'host_platform',lambda:dict(system='Linux',arch='arm64',supported=True))
    monkeypatch.setattr(cann,'toolkit_info',lambda:dict(ready=True,env_script='/opt/SDK with spaces/set_env.sh'))
    def source(args,**kwargs):
        assert args[-1]=='/opt/SDK with spaces/set_env.sh'
        assert 'SDK with spaces' not in args[4]
        return subprocess.CompletedProcess(args,0,b'PATH=/usr/bin\0LD_LIBRARY_PATH=/opt/cann/lib\0LLAMA_ARG_PORT=80\0ASCEND_RT_VISIBLE_DEVICES=4\0',b'')
    monkeypatch.setattr(cann.subprocess,'run',source)
    before=dict(os.environ);env=cann.runtime_environment(tmp_path)
    assert env['LD_LIBRARY_PATH']=='/opt/cann/lib' and env['HOME']==str(tmp_path/'home')
    assert 'LLAMA_ARG_PORT' not in env and 'ASCEND_RT_VISIBLE_DEVICES' not in env
    assert dict(os.environ)==before


def test_pinned_source_build_produces_reusable_verified_offline_package(tmp_path,monkeypatch):
    from card_audit.integrations import cann_install
    setup_host(monkeypatch)
    monkeypatch.setattr(cann_install.shutil,'which',lambda name,**kwargs:'/usr/bin/'+name)
    calls=[]
    def command(args,cwd,env,cancel,log,timeout=3600):
        args=[str(v) for v in args];calls.append(args)
        if 'rev-parse' in args:return '401563f10ec60754e688cd3165c1343cf4be9642\n'
        if args[:2]==['cmake','--build']:
            binary=Path(args[2])/'bin/llama-server';binary.parent.mkdir(parents=True)
            binary.write_bytes(elf());binary.chmod(0o755)
            (binary.parent/'libggml-cann.so').write_bytes(b'cann-library')
        if '--list-devices' in args:return '  CANN0: Ascend910B\n'
        return ''
    from pathlib import Path
    monkeypatch.setattr(cann_install,'run',command)
    updates=[]
    record=cann_install.install(tmp_path,threading.Event(),lambda **kw:updates.append(kw))
    assert record['backend']=='cann' and (tmp_path/record['file']).read_bytes()==elf()
    assert any('-DGGML_CANN=ON' in args for args in calls)
    assert not any('sudo' in args or 'apt' in args for args in calls)
    package,=list((tmp_path/'exports').glob('*.tar.gz'))
    assert Path(str(package)+'.sha256').read_text().startswith(hashlib.sha256(package.read_bytes()).hexdigest())
    with tarfile.open(package) as archive:
        assert set(archive.getnames())=={'runtime.json','bin/llama-server','bin/libggml-cann.so'}


def test_empty_offline_checksum_is_a_clear_validation_failure(tmp_path,monkeypatch):
    from card_audit.integrations import cann_install
    setup_host(monkeypatch)
    imports=tmp_path/'imports';imports.mkdir()
    (imports/'runtime.tar.gz').write_bytes(b'invalid')
    (imports/'runtime.tar.gz.sha256').write_text('')
    with pytest.raises(ValueError,match='校验'):
        cann_install.install(tmp_path,threading.Event(),lambda **_:None)
