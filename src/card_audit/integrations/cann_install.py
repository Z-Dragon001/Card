"""Prepare an isolated CANN runtime from local files, an offline bundle or pinned source."""
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import tarfile
import time
import uuid
from pathlib import Path

import psutil

from . import cann, downloads

VERSION='b12499'
COMMIT='401563f10ec60754e688cd3165c1343cf4be9642'
REPOSITORY='https://github.com/ggml-org/llama.cpp.git'


def run(command,cwd,env,cancel,log,timeout=3600):
    """Own and reap the whole build process group, including compiler children."""
    if cancel.is_set():raise InterruptedError()
    log=Path(log);log.parent.mkdir(parents=True,exist_ok=True)
    with log.open('ab') as stream:
        start=stream.tell()
        process=subprocess.Popen([str(v) for v in command],cwd=str(cwd),env=env,
            stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,
            start_new_session=os.name=='posix',
            **({'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}))
        deadline=time.monotonic()+timeout
        try:
            while process.poll() is None:
                if cancel.wait(.2):raise InterruptedError()
                if time.monotonic()>deadline:raise ValueError('CANN 组件操作超时，请查看安装日志')
        finally:
            if process.poll() is None:
                if os.name=='posix':
                    try:os.killpg(process.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                else:
                    try:
                        for child in psutil.Process(process.pid).children(recursive=True):child.kill()
                    except psutil.Error:pass
                    process.kill()
                process.wait(timeout=10)
    if cancel.is_set():raise InterruptedError()
    with log.open('rb') as stream:
        stream.seek(max(start,log.stat().st_size-16000));output=stream.read().decode('utf-8',errors='replace')
    if process.returncode:
        raise ValueError('CANN 组件操作失败（'+Path(command[0]).name+'），请查看安装日志：'+output[-1200:])
    return output


def verify_binary(binary,root,env,cancel,log):
    binary=Path(binary)
    with binary.open('rb') as stream:header=stream.read(64)
    machine={'arm64':183,'x64':62}.get(cann.host_platform()['arch'])
    if len(header)<20 or header[:6]!=b'\x7fELF\x02\x01' or struct.unpack_from('<H',header,18)[0]!=machine:
        raise ValueError('CANN 运行组件不是适合当前 Linux 架构的 64 位程序')
    if os.name=='posix' and not os.access(binary,os.X_OK):raise ValueError('CANN 组件缺少执行权限，请执行 chmod +x bin/llama-server')
    output=run([binary,'--list-devices'],binary.parent,cann.library_environment(env,binary),cancel,log,timeout=60)
    if not re.search(r'^\s*CANN\d+\s*:',output,re.M):
        raise ValueError('组件未识别 CANN NPU；请检查运行器、驱动、环境及服务用户权限')


def read_manifest(stage,cancel):
    path=stage/'runtime.json'
    if not path.is_file() or path.stat().st_size>1024**2:raise ValueError('离线 CANN 组件缺少有效 runtime.json')
    try:data=json.loads(path.read_text(encoding='utf-8'))
    except (ValueError,UnicodeError):raise ValueError('离线组件清单无法读取') from None
    if data.get('backend')!='cann' or data.get('arch')!=cann.host_platform()['arch']:
        raise ValueError('离线组件后端或系统架构不匹配')
    files=data.get('files')
    if not isinstance(files,dict) or 'bin/llama-server' not in files:raise ValueError('离线组件清单缺少文件校验值')
    actual={p.relative_to(stage).as_posix() for p in stage.rglob('*') if p.is_file() and p!=path}
    if set(files)!=actual:raise ValueError('离线组件文件清单不完整')
    for name,digest in files.items():
        candidate=(stage/name).resolve()
        if not candidate.is_relative_to(stage.resolve()) or not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):
            raise ValueError('离线组件包含不安全路径或校验值')
        if downloads.digest_file(candidate,cancel)!=digest:raise ValueError('离线组件文件校验失败：'+name)
    return data


def build(root,env,cancel,update,log):
    missing=[name for name in ('git','cmake','c++','make') if not shutil.which(name,path=env.get('PATH'))]
    if missing:raise ValueError('缺少 CANN 编译依赖：'+', '.join(missing)+'。请管理员安装 git cmake build-essential，或放入离线组件包')
    if shutil.disk_usage(root).free<6*1024**3:raise ValueError('CANN 编译至少需要 6 GiB 可用磁盘空间')
    work=root/('build-'+uuid.uuid4().hex);source=work/'source';source.mkdir(parents=True)
    update(phase='下载 CANN 运行器源码',message=VERSION+'；首次构建需要较长时间，可取消')
    run(['git','init',source],work,env,cancel,log,timeout=30)
    run(['git','-C',source,'remote','add','origin',REPOSITORY],work,env,cancel,log,timeout=30)
    run(['git','-C',source,'fetch','--depth','1','origin',COMMIT],work,env,cancel,log,timeout=900)
    run(['git','-C',source,'checkout','--detach','FETCH_HEAD'],work,env,cancel,log,timeout=60)
    actual=run(['git','-C',source,'rev-parse','HEAD'],work,env,cancel,log,timeout=30).strip()
    if actual!=COMMIT:raise ValueError('llama.cpp 源码提交校验失败')
    output=work/'build'
    update(phase='配置 CANN 编译',message='使用服务器已有 Toolkit，不修改驱动或系统 Python')
    run(['cmake','-S',source,'-B',output,'-G','Unix Makefiles','-DGGML_CANN=ON',
         '-DCMAKE_BUILD_TYPE=Release','-DLLAMA_BUILD_TESTS=OFF','-DLLAMA_BUILD_EXAMPLES=OFF',
         '-DLLAMA_BUILD_SERVER=ON','-DLLAMA_BUILD_APP=OFF','-DLLAMA_OPENSSL=OFF',
         '-DGGML_NATIVE=OFF'],work,env,cancel,log,timeout=300)
    jobs=max(1,min(4,os.cpu_count() or 1,int(psutil.virtual_memory().available/(3*1024**3))))
    update(phase='编译 CANN 运行组件',message=f'{jobs} 个编译任务；可展开安装日志查看进度')
    run(['cmake','--build',output,'--config','Release','--target','llama-server','--parallel',str(jobs)],work,env,cancel,log)
    stage=work/'runtime';destination=stage/'bin';destination.mkdir(parents=True)
    binary=output/'bin/llama-server'
    if not binary.is_file():raise ValueError('编译结束但没有找到 llama-server，请查看安装日志')
    for file in (output/'bin').iterdir():
        if not file.is_file() or (file.name!='llama-server' and '.so' not in file.name):continue
        if not file.resolve().is_relative_to(output.resolve()):raise ValueError('构建产物指向构建目录之外')
        shutil.copyfile(file,destination/file.name)
        (destination/file.name).chmod(0o755 if file.name=='llama-server' else 0o644)
    files={p.relative_to(stage).as_posix():downloads.digest_file(p,cancel) for p in stage.rglob('*') if p.is_file()}
    manifest=dict(backend='cann',version=VERSION,commit=COMMIT,arch=cann.host_platform()['arch'],
                  cann_version=cann.toolkit_info().get('version',''),files=files)
    (stage/'runtime.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return stage,manifest


def install(root,cancel,update):
    cann.require_linux()
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    env=cann.runtime_environment(root);log=root/'install.log';log.write_bytes(b'')
    imports=root/'imports';imports.mkdir(exist_ok=True)
    packages=sorted(imports.glob('*.tar.gz'))
    if len(packages)>1:raise ValueError('离线导入目录中有多个组件包，请只保留本次需要安装的一个包')
    if packages:
        archive=packages[0];checksum=Path(str(archive)+'.sha256')
        if not checksum.is_file() or checksum.stat().st_size>4096:raise ValueError('离线组件缺少同名 .sha256 校验文件')
        words=checksum.read_text(encoding='utf-8-sig').split()
        digest=words[0] if words else ''
        if not re.fullmatch('[0-9a-fA-F]{64}',digest) or downloads.digest_file(archive,cancel)!=digest.lower():
            raise ValueError('离线组件包 SHA-256 校验失败')
        update(phase='导入离线 CANN 组件',message=archive.name)
        stage=root/('import-'+uuid.uuid4().hex)
        downloads.extract_runtime(archive,stage,cancel)
        manifest=read_manifest(stage,cancel)
        binary=stage/'bin/llama-server'
    elif (root/'bin/llama-server').is_file():
        update(phase='检查已有 CANN 组件',message='验证架构、动态库及设备可见性')
        binary=root/'bin/llama-server'
        manifest=dict(version='本机已有组件',backend='cann')
    else:
        stage,manifest=build(root,env,cancel,update,log);binary=stage/'bin/llama-server'
    update(phase='验证 CANN 设备',message='组件必须识别昇腾 NPU 才会登记成功')
    verify_binary(binary,root,env,cancel,log)
    if cancel.is_set():raise InterruptedError()
    # Export locally built components for another matching, offline server.
    if not packages and manifest.get('commit'):
        exports=root/'exports';exports.mkdir(exist_ok=True)
        archive=exports/f'llama-cann-{manifest["version"]}-{manifest["arch"]}-{uuid.uuid4().hex[:8]}.tar.gz'
        with tarfile.open(archive,'w:gz') as bundle:
            for file in sorted(stage.rglob('*')):
                if cancel.is_set():raise InterruptedError()
                if file.is_file():bundle.add(file,arcname=file.relative_to(stage).as_posix(),recursive=False)
        Path(str(archive)+'.sha256').write_text(downloads.digest_file(archive,cancel)+'  '+archive.name+'\n')
    update(message='CANN 组件已就绪；选择模型后还需部署与生成验证')
    return dict(file=binary.relative_to(root).as_posix(),platform=cann.host_platform(),backend='cann',
                version=manifest.get('version','本机组件'),commit=manifest.get('commit',''),
                cann_version=cann.toolkit_info().get('version',''),sha256=downloads.digest_file(binary,cancel))
