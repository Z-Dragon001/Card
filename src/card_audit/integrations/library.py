"""Project-owned model and runtime directories; the UI uses relative model IDs."""
import os
import platform
from pathlib import Path, PurePosixPath


def host_platform():
    system = platform.system()
    machine = platform.machine().lower()
    arch = {'amd64':'x64','x86_64':'x64','aarch64':'arm64','arm64':'arm64'}.get(machine,machine)
    supported = (system == 'Windows' and arch == 'x64') or (system == 'Linux' and arch in {'x64','arm64'})
    return dict(system=system,arch=arch,supported=supported)


class ModelLibrary:
    def __init__(self, project_dir):
        self.root = Path(project_dir).resolve()
        self.models = self.root/'models'
        self.runtime = self.root/'runtime'/'llama'
        self.cann_runtime = self.root/'runtime'/'llama-cann'
        for directory in (self.models,self.runtime,self.cann_runtime):
            if not directory.resolve().is_relative_to(self.root):
                raise ValueError('模型和组件目录必须位于项目内')
            directory.mkdir(parents=True,exist_ok=True)

    def model(self, identifier):
        if not identifier or '\\' in identifier or ':' in identifier:
            raise ValueError('请从模型列表中选择文件')
        parts = identifier.split('/')
        if any(part in {'','..','.'} for part in parts) or PurePosixPath(identifier).is_absolute():
            raise ValueError('模型标识不能包含目录跳转或绝对路径')
        path = (self.models/identifier).resolve()
        if not path.is_relative_to(self.models) or not path.is_file() or path.suffix.lower() != '.gguf':
            raise ValueError('模型文件不存在或不在模型目录内，请刷新模型列表')
        return path

    def catalog(self):
        result = []
        for root,dirs,files in os.walk(self.models,followlinks=False):
            dirs[:] = sorted(d for d in dirs if not (Path(root)/d).is_symlink()
                             and (Path(root)/d).resolve().is_relative_to(self.models))
            for name in files:
                candidate = Path(root)/name
                if candidate.suffix.lower() != '.gguf':continue
                identifier = candidate.relative_to(self.models).as_posix()
                try:
                    path = self.model(identifier)
                    from .hardware import inspect_gguf
                    inspect_gguf(path)
                    result.append(dict(id=identifier,name=identifier,size_bytes=path.stat().st_size))
                except (ValueError,OSError):continue
        return sorted(result,key=lambda v:v['id'].casefold())

    def executable(self, installed=None):
        host = host_platform()
        name = 'llama-server.exe' if host['system']=='Windows' else 'llama-server'
        relative = (installed or {}).get('file')
        if relative and installed.get('platform') == host:
            path = (self.runtime/relative).resolve()
        else:
            path = (self.runtime/name).resolve()
        if not path.is_relative_to(self.runtime) or not path.is_file() or path.name != name:
            raise ValueError('请先安装适合当前系统的运行组件')
        if host['system']=='Linux' and not os.access(path,os.X_OK):
            raise ValueError('运行组件缺少执行权限，请重新安装组件')
        return path
