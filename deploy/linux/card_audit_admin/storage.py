import json
import os
import shutil
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

from .bundle import digest, safe_name


def sync_dir(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True)
        stream.flush(); os.fsync(stream.fileno())
    os.replace(temporary, path)
    sync_dir(path.parent)


def tree_files(root):
    root = Path(root)
    if root.is_symlink():
        raise ValueError('持久目录不能是链接')
    if not root.exists():
        return []
    files = []
    for item in root.rglob('*'):
        if item.is_symlink() or (not item.is_dir() and not item.is_file()):
            raise ValueError('持久目录含链接或特殊文件')
        if item.is_file(): files.append(item)
    return files


def sqlite_file(path):
    with Path(path).open('rb') as stream:
        return stream.read(16) == b'SQLite format 3\x00'


def backup(shared, target):
    """Caller must stop all writers: backup all instance DBs and key material together."""
    shared, target = Path(shared), Path(target)
    target.mkdir(parents=True, mode=0o700)
    files = tree_files(shared/'data')
    env = shared/'.env'
    if env.is_symlink(): raise ValueError('配置文件不能是链接')
    if env.exists(): files.append(env)
    for source in files:
        if source.name.endswith(('-wal', '-shm')):
            base = source.with_name(source.name.rsplit('-', 1)[0])
            if base.is_file() and sqlite_file(base): continue
        dest = target/source.relative_to(shared)
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if sqlite_file(source):
            with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True)) as src, closing(sqlite3.connect(dest)) as dst:
                src.backup(dst)
                if dst.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise ValueError('数据库备份完整性检查失败')
        else:
            shutil.copy2(source, dest)
        with dest.open('r+b') as stream: os.fsync(stream.fileno())
    inventory = {str(p.relative_to(target)).replace('\\', '/'): digest(p) for p in tree_files(target)}
    for directory in sorted((p for p in target.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        sync_dir(directory)
    atomic_json(target/'snapshot.json', {'format':1, 'files':inventory})
    sync_dir(target.parent)


def verify_backup(target):
    target = Path(target)
    try:
        snapshot = json.loads((target/'snapshot.json').read_text(encoding='utf-8'))
        if snapshot['format'] != 1 or not isinstance(snapshot['files'], dict): raise ValueError()
        actual = {p.relative_to(target).as_posix() for p in tree_files(target)} - {'snapshot.json'}
        if actual != snapshot['files'].keys(): raise ValueError()
        for name, expected in snapshot['files'].items():
            safe_name(name)
            if name != '.env' and not name.startswith('data/'): raise ValueError()
            if digest(target/name) != expected: raise ValueError()
    except (OSError, KeyError, ValueError, TypeError) as error:
        raise ValueError('备份不完整或校验失败，未恢复数据') from error
    return snapshot


def restore(shared, target):
    shared, target = Path(shared), Path(target)
    verify_backup(target)
    tree_files(shared/'data')
    if (shared/'.env').is_symlink(): raise ValueError('配置文件不能是链接')
    staging = shared/('.restore-'+uuid.uuid4().hex)
    staging.mkdir(mode=0o700)
    if (target/'data').exists(): shutil.copytree(target/'data', staging/'data')
    else: (staging/'data').mkdir()
    if (target/'.env').exists(): shutil.copy2(target/'.env', staging/'.env')
    for file in tree_files(staging):
        with file.open('r+b') as stream: os.fsync(stream.fileno())
    for directory in sorted([staging, *(p for p in staging.rglob('*') if p.is_dir())], key=lambda p:len(p.parts), reverse=True):
        sync_dir(directory)
    old = shared/('.replaced-'+uuid.uuid4().hex)
    if (shared/'data').exists(): os.replace(shared/'data', old)
    os.replace(staging/'data', shared/'data')
    if (staging/'.env').exists(): os.replace(staging/'.env', shared/'.env')
    elif (shared/'.env').exists(): (shared/'.env').unlink()
    sync_dir(shared)
    # Both generated paths are direct children of the validated shared directory.
    if old.exists(): shutil.rmtree(old)
    shutil.rmtree(staging)
