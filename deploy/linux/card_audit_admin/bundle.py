import hashlib
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

PLATFORM = 'ubuntu22.04-arm64'
MAX_BYTES = 4 * 1024**3


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            result.update(block)
    return result.hexdigest()


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', value):
        raise ValueError('版本必须是三个非负整数组成的 X.Y.Z')
    return tuple(map(int, value.split('.')))


def safe_name(value):
    path = PurePosixPath(value)
    if (not value or value.startswith('/') or '\\' in value or ':' in value
            or any(p in {'', '.', '..'} for p in value.split('/')) or path.is_absolute()):
        raise ValueError('归档路径不安全')
    return value


def check_upgrade(manifest, current):
    target = version(manifest['version'])
    if current is None:
        return
    if target < version(current):
        raise ValueError('更新不能用于版本回退，请使用 rollback 并检查数据兼容性')
    if target != version(current) and current not in manifest['upgrade_from']:
        raise ValueError('发布包没有声明支持从当前版本升级')


def verify_signature(package, signature, key):
    if Path(package).stat().st_size > MAX_BYTES:
        raise ValueError('安装包超过大小上限')
    if Path(signature).stat().st_size > 16384 or Path(key).stat().st_size > 16384:
        raise ValueError('签名或公钥大小异常')
    result = subprocess.run(['openssl', 'dgst', '-sha256', '-verify', str(key),
                             '-signature', str(signature), str(package)],
                            capture_output=True, timeout=120)
    if result.returncode:
        raise ValueError('安装包签名校验失败；未执行或安装任何包内程序')


def unpack(package, signature, key, target, platform=PLATFORM, before_extract=None):
    """Verify before creating target. Reject every link and special archive entry."""
    package, target = Path(package), Path(target)
    verify_signature(package, signature, key)
    if target.exists():
        raise ValueError('解包目标已存在')
    with tarfile.open(package, 'r:gz') as archive:
        members = archive.getmembers()
        if len(members) > 100000 or sum(m.size for m in members) > MAX_BYTES:
            raise ValueError('归档解压大小超限')
        entries = {}
        for member in members:
            name = safe_name(member.name.rstrip('/') if member.isdir() else member.name)
            if name in entries or not (member.isfile() or member.isdir()) or member.size < 0:
                raise ValueError('归档含重复路径、链接或特殊文件')
            entries[name] = member
        item = entries.get('release.json')
        if not item or not item.isfile() or item.size > 8 * 1024**2:
            raise ValueError('缺少有效发布清单')
        manifest = json.load(archive.extractfile(item))
        version(manifest['version'])
        if manifest.get('format') != 1 or manifest.get('platform') != platform:
            raise ValueError('发布包格式或平台不匹配')
        if type(manifest.get('schema')) is not int or manifest['schema'] < 1:
            raise ValueError('数据库版本无效')
        if not isinstance(manifest.get('upgrade_from'), list):
            raise ValueError('缺少升级来源版本')
        for value in manifest['upgrade_from']:
            version(value)
        files = manifest.get('files')
        if not isinstance(files, dict) or not {'python/bin/python3.12', 'config/rules.json', 'admin/run.py'} <= files.keys():
            raise ValueError('安装包缺少必要组件')
        actual = {n for n, m in entries.items() if m.isfile() and n != 'release.json'}
        if actual != files.keys():
            raise ValueError('发布清单与实际文件不一致')
        for name, expected in files.items():
            safe_name(name)
            if not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
                raise ValueError('文件校验摘要无效')
        # No file may be another member's parent, even if the tar order conceals it.
        for name in entries:
            for parent in PurePosixPath(name).parents:
                if str(parent) in actual:
                    raise ValueError('归档文件与目录冲突')
        if before_extract:
            before_extract(sum(m.size for m in members))
        target.mkdir(parents=True, mode=0o755)
        for name, member in entries.items():
            dest = target/name
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            with archive.extractfile(member) as source, dest.open('xb') as output:
                for block in iter(lambda: source.read(1024**2), b''):
                    output.write(block); h.update(block)
            if name != 'release.json' and h.hexdigest() != files[name]:
                raise ValueError('安装包文件校验失败：' + name)
            os.chmod(dest, 0o755 if member.mode & 0o111 else 0o644)
    return manifest
