"""Bounded, verified downloads from official model/runtime distribution hosts."""
import hashlib
import os
import platform
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .archives import extract_runtime
from .library import host_platform


def validate_model_url(url):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname!='huggingface.co' or parsed.username or parsed.password:
        raise ValueError('在线模型只接受 huggingface.co 的 HTTPS GGUF 文件地址')
    if not re.fullmatch(r'/[^/]+/[^/]+/resolve/[^/]+/.+\.gguf',parsed.path):
        raise ValueError('请填写模型的 resolve/.../*.gguf 文件下载地址')
    return url


def _allowed(url):
    part=urlsplit(url);host=part.hostname or ''
    return part.scheme=='https' and not part.username and not part.password and (
        host in {'huggingface.co','github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'}
        or host.endswith('.huggingface.co') or host.endswith('.hf.co'))


def digest_file(path,cancel=None):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk:=stream.read(4*1024**2):
            if cancel and cancel.is_set():raise InterruptedError('操作已取消')
            digest.update(chunk)
    return digest.hexdigest()


def download(url,path,expected,cancel,progress):
    if not expected:raise ValueError('在线文件必须提供 SHA-256 校验值')
    path=Path(path);part=path.with_suffix(path.suffix+'.part')
    if path.exists() and digest_file(path,cancel)==expected.lower():return path
    if part.exists() and digest_file(part,cancel)==expected.lower():
        os.replace(part,path);return path
    offset=part.stat().st_size if part.exists() else 0
    headers={'Range':f'bytes={offset}-'} if offset else {}
    with httpx.Client(timeout=httpx.Timeout(30,read=60),follow_redirects=False) as client:
        for _ in range(8):
            if not _allowed(url):raise ValueError('下载重定向到了不受信任的来源')
            with client.stream('GET',url,headers=headers) as response:
                if response.is_redirect:
                    url=str(response.url.join(response.headers['location']));continue
                response.raise_for_status()
                if response.status_code==206:
                    match=re.match(r'bytes (\d+)-(\d+)/(\d+)',response.headers.get('content-range',''))
                    if not match or int(match[1])!=offset:raise ValueError('下载续传位置不一致，请重试')
                    total=int(match[3])
                else:
                    offset=0;total=int(response.headers.get('content-length',0))
                if total<=0 or total>200*1024**3:raise ValueError('下载大小未知或超出 200 GB 上限')
                import shutil
                if shutil.disk_usage(path.parent).free<total-offset+1024**3:raise ValueError('磁盘空间不足')
                with part.open('ab' if offset else 'wb') as stream:
                    for chunk in response.iter_bytes(1024**2):
                        if cancel.is_set():raise InterruptedError('操作已取消')
                        stream.write(chunk);offset+=len(chunk);progress(offset,total)
                        if offset>total:raise ValueError('下载数据超过声明大小')
                break
        else:raise ValueError('下载重定向次数过多')
    if digest_file(part,cancel)!=expected.lower():
        # Only remove this owned, invalid partial file; never touch user model files.
        part.unlink(missing_ok=True)
        raise ValueError('下载文件 SHA-256 校验失败')
    os.replace(part,path)
    return path


def _verified_asset(asset):
    digest=asset.get('digest') or ''
    if not re.fullmatch(r'sha256:[a-fA-F0-9]{64}',digest):
        raise ValueError('官方未提供组件校验摘要，请手动安装可信组件')
    url=asset['browser_download_url']
    if not url.startswith('https://github.com/ggml-org/llama.cpp/releases/download/'):
        raise ValueError('运行组件不是官方发布地址')
    return dict(url=url,sha256=digest[7:].lower(),name=asset['name'])


def read_small_asset(asset):
    verified=_verified_asset(asset);url=verified['url']
    with httpx.Client(timeout=20,follow_redirects=False) as client:
        for _ in range(8):
            if not _allowed(url):raise ValueError('组件标签跳转到了不受信任的来源')
            with client.stream('GET',url) as response:
                if response.is_redirect:
                    url=str(response.url.join(response.headers['location']));continue
                response.raise_for_status();content=bytearray()
                for chunk in response.iter_bytes(1024):
                    content.extend(chunk)
                    if len(content)>1024:raise ValueError('组件标签大小异常')
                if hashlib.sha256(content).hexdigest()!=verified['sha256']:raise ValueError('组件标签校验失败')
                return bytes(content)
    raise ValueError('组件标签跳转次数过多')


def _release(endpoint):
    response=httpx.get('https://api.github.com/repos/ggml-org/llama.cpp/releases/'+endpoint,timeout=20,follow_redirects=False)
    if response.status_code in {403,429}:raise ValueError('官方发布查询受到限流，请稍后重试安装')
    response.raise_for_status();return response.json()


def runtime_release(backend):
    host=host_platform()
    if not host['supported']:raise ValueError('自动安装支持 Windows x64、Linux x64 和 Linux ARM64')
    if backend not in {'cpu','cuda'}:raise ValueError('不支持的运行组件类型')
    release=_release('latest')
    marker=next((a for a in release['assets'] if a['name']=='nightly-tag.txt'),None)
    if marker:
        tag=read_small_asset(marker).decode('ascii').strip()
        if not re.fullmatch(r'b\d+',tag):raise ValueError('官方组件标签无法识别')
        release=_release('tags/'+tag)
    tag=re.escape(release['tag_name']);arch=host['arch']
    if host['system']=='Windows':
        pattern=rf'llama-{tag}-bin-win-cpu-x64\.zip' if backend=='cpu' else rf'llama-{tag}-bin-win-cuda-([\d.]+)-x64\.zip'
    else:
        pattern=rf'llama-{tag}-bin-ubuntu-{arch}\.tar\.gz' if backend=='cpu' else rf'llama-{tag}-bin-ubuntu-cuda-([\d.]+)-{arch}\.tar\.gz'
    candidates=[a for a in release['assets'] if re.fullmatch(pattern,a['name'])]
    if not candidates:raise ValueError('官方发布中没有匹配当前系统、架构和设备类型的组件')
    # Prefer the lower CUDA toolkit version to support more installed drivers.
    asset=min(candidates,key=lambda a:tuple(map(int,re.fullmatch(pattern,a['name'])[1].split('.')))) if backend=='cuda' else candidates[0]
    archives=[_verified_asset(asset)]
    if backend=='cuda':
        cuda=re.fullmatch(pattern,asset['name'])[1]
        companion_name=f'cudart-llama-bin-win-cuda-{cuda}-x64.zip' if host['system']=='Windows' else 'cudart-'+asset['name']
        companion=next((a for a in release['assets'] if a['name']==companion_name),None)
        if not companion:raise ValueError('官方发布缺少同版本 CUDA 依赖，请手动准备完整组件')
        archives.append(_verified_asset(companion))
    return dict(version=release['tag_name'],platform=host,archives=archives,**archives[0])
