"""Extract official ZIP/TAR packages without path escape or live archive links."""
import os
import posixpath
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

LIMIT = 8*1024**3


def _name(raw):
    if '\\' in raw or ':' in raw or raw.startswith('/'):
        raise ValueError('运行组件压缩包包含不安全路径')
    name = posixpath.normpath(raw)
    if name=='..' or name.startswith('../'):
        raise ValueError('运行组件压缩包包含不安全路径')
    return name


def extract_runtime(archive,directory,cancel,require_server=True):
    directory=Path(directory).resolve();directory.mkdir(parents=True,exist_ok=True)
    zipped=zipfile.is_zipfile(archive)
    try:bundle=zipfile.ZipFile(archive) if zipped else tarfile.open(archive,'r:*')
    except (tarfile.TarError,zipfile.BadZipFile) as error:
        raise ValueError('运行组件压缩包无法读取') from error
    with bundle:
        members=bundle.infolist() if zipped else bundle.getmembers()
        files={};links={};sizes={};modes={}
        for member in members:
            name=_name(member.filename if zipped else member.name)
            is_dir=member.is_dir() if zipped else member.isdir()
            if is_dir:continue
            if name=='.' or name in files:raise ValueError('运行组件压缩包包含重复路径')
            if zipped:
                mode=member.external_attr>>16
                if mode&0o170000==0o120000:raise ValueError('ZIP 组件包不能包含符号链接')
                size=member.file_size
            else:
                mode=member.mode;size=member.size
                if member.issym() or member.islnk():
                    link=member.linkname
                    if link.startswith('/') or ':' in link or '\\' in link:
                        raise ValueError('运行组件压缩包包含不安全链接')
                    links[name]=_name(posixpath.join(posixpath.dirname(name),link) if member.issym() else link)
                elif not member.isfile():raise ValueError('运行组件压缩包包含特殊设备文件')
            files[name]=member;sizes[name]=size;modes[name]=mode
        if sum(sizes.values())>LIMIT:raise ValueError('运行组件解压大小异常')
        # CUDA companion tarballs use a different enclosing directory. Remove
        # one common enclosing directory so their libraries land beside server.
        components=[PurePosixPath(n).parts for n in files]
        strip=bool(components) and all(len(p)>1 and p[0]==components[0][0] for p in components)
        total=0
        for name,member in files.items():
            if cancel.is_set():raise InterruptedError('操作已取消')
            actual=name;visited=set()
            while actual in links:
                if actual in visited:raise ValueError('运行组件包含循环链接')
                visited.add(actual);actual=links[actual]
            if actual not in files:raise ValueError('运行组件链接目标不存在')
            total+=sizes[actual]
            if total>LIMIT:raise ValueError('运行组件解压大小异常')
            relative=PurePosixPath(name)
            if strip:relative=PurePosixPath(*relative.parts[1:])
            target=(directory/relative).resolve()
            if not target.is_relative_to(directory):raise ValueError('运行组件压缩包包含不安全路径')
            target.parent.mkdir(parents=True,exist_ok=True)
            source=bundle.open(files[actual]) if zipped else bundle.extractfile(files[actual])
            with source,target.open('wb') as destination:
                while chunk:=source.read(1024**2):
                    if cancel.is_set():raise InterruptedError('操作已取消')
                    destination.write(chunk)
            if os.name!='nt':
                target.chmod(0o755 if target.name=='llama-server' or modes[actual]&0o111 else 0o644)
    if not require_server:return str(directory)
    binaries=[p for p in directory.rglob('*') if p.is_file() and p.name in {'llama-server','llama-server.exe'}]
    if len(binaries)!=1:raise ValueError('组件包中未找到唯一的 llama-server')
    return str(binaries[0])
