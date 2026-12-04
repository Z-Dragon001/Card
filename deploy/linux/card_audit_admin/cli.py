import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .bundle import MAX_BYTES, digest, unpack, version
from .host import LinuxHost, ROOT, UNIT, platform_check, run
from .manager import Manager
from .network import download, origin
from .storage import atomic_json, sync_dir, tree_files


def secure_root():
    for path in [ROOT.parent, ROOT, ROOT/'state', ROOT/'releases', ROOT/'backups', ROOT/'spool', ROOT/'admin', ROOT/'shared']:
        if path.is_symlink(): raise ValueError('安装路径不能是链接：'+str(path))
        if path.exists() and (path.stat().st_uid != 0 or path.stat().st_mode & 0o022):
            raise ValueError('管理目录必须归 root 所有且不允许其他用户写入：'+str(path))
    if ROOT.exists() and any(ROOT.iterdir()) and not (ROOT/'state/instance.json').exists():
        raise ValueError('/opt/card-audit 已存在非受管内容，拒绝覆盖')
    ROOT.mkdir(exist_ok=True, mode=0o755)
    ROOT.chmod(0o755)
    for name in ('state','releases','backups','spool'):
        path = ROOT/name; path.mkdir(exist_ok=True, mode=0o755 if name in {'state','releases'} else 0o700)
        path.chmod(0o755 if name in {'state','releases'} else 0o700)
    if not (ROOT/'state/instance.json').exists(): atomic_json(ROOT/'state/instance.json', {'format':1})


def verify_installed(path):
    manifest = json.loads((path/'release.json').read_text())
    actual = {p.relative_to(path).as_posix() for p in tree_files(path)}-{'release.json'}
    if actual != manifest['files'].keys(): raise ValueError('已安装版本文件清单变化')
    for name, expected in manifest['files'].items():
        if digest(path/name) != expected: raise ValueError('已安装版本文件校验失败')
    return manifest


def acquire(args, temporary):
    package, signature = temporary/'package.tar.gz', temporary/'package.tar.gz.sig'
    if args.url:
        parsed = urlsplit(args.url)
        signature_url = args.signature_url or urlunsplit(parsed._replace(path=parsed.path+'.sig'))
        if origin(args.url) != origin(signature_url): raise ValueError('安装包与签名必须来自同一 HTTPS 来源')
        download(args.url, package)
        download(signature_url, signature, limit=16384)
    else:
        if args.signature_url: raise ValueError('--signature-url 仅适用于 --url')
        source = Path(args.bundle).resolve(strict=True)
        if source.stat().st_size > MAX_BYTES: raise ValueError('安装包超过大小上限')
        # Stage local bytes into a root-only directory before verifying/using them.
        shutil.copyfile(source, package)
        shutil.copyfile(args.signature or str(source)+'.sig', signature)
    return package, signature


def install_package(args, host, manager):
    if manager.journal().get('phase') not in {None,'complete','cancelled','recovered'}:
        raise ValueError('有未完成的更新，请先执行 recover')
    current = host.current_version()
    if args.command == 'update' and current is None: raise ValueError('尚未安装，请先执行 install')
    incoming_size = MAX_BYTES if args.url else Path(args.bundle).stat().st_size
    if incoming_size > MAX_BYTES: raise ValueError('安装包超过大小上限')
    host.check_space(additional=incoming_size+1024**2)
    key = ROOT/'state/release-public.pem'
    with tempfile.TemporaryDirectory(prefix='delivery-', dir=ROOT/'spool') as directory:
        temporary = Path(directory)
        if not key.exists():
            if not args.public_key: raise ValueError('首次安装需要经独立渠道核对的 --public-key')
            staged_key = temporary/'public.pem'
            shutil.copyfile(args.public_key, staged_key)
        else:
            staged_key = key
            if args.public_key and Path(args.public_key).read_bytes() != key.read_bytes():
                raise ValueError('公钥与已固定的发布公钥不一致')
        package, signature = acquire(args, temporary)
        stage = temporary/'release'
        manifest = unpack(package, signature, staged_key, stage,
                          before_extract=lambda size: host.check_space(additional=size))
        from .bundle import check_upgrade
        check_upgrade(manifest, current)
        # Flush the prepared release before any persistent pointer may refer to it.
        for path in tree_files(stage):
            with path.open('r+b') as stream: os.fsync(stream.fileno())
        for path in sorted([stage, *(p for p in stage.rglob('*') if p.is_dir())], key=lambda p:len(p.parts), reverse=True):
            path.chmod(0o755); sync_dir(path)
        target = ROOT/'releases'/manifest['version']
        if target.exists():
            if verify_installed(target) != manifest: raise ValueError('同版本安装内容不同，拒绝替换')
        else:
            os.replace(stage, target); sync_dir(target.parent)
        if not key.exists():
            shutil.copyfile(staged_key, key); key.chmod(0o644)
            with key.open('r+b') as stream: os.fsync(stream.fileno())
            sync_dir(key.parent)
        # Stable bootstrap remains available even if first startup fails and current is removed.
        if not (ROOT/'admin').exists():
            shutil.copytree(target/'admin', ROOT/'admin')
            for path in tree_files(ROOT/'admin'):
                with path.open('r+b') as stream: os.fsync(stream.fileno())
            sync_dir(ROOT)
        return manager.deploy(manifest['version'], timeout=args.wait)


def parser():
    result = argparse.ArgumentParser(description='制卡审核系统安装和更新管理（Ubuntu 22.04 ARM64）')
    commands = result.add_subparsers(dest='command', required=True)
    for name in ('install','update'):
        command = commands.add_parser(name)
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument('--bundle'); source.add_argument('--url')
        command.add_argument('--signature'); command.add_argument('--signature-url')
        command.add_argument('--public-key', help='首次固定发布公钥，后续沿用')
        command.add_argument('--wait', type=int, default=300, help='等待已有任务结束的秒数')
    rollback = commands.add_parser('rollback')
    rollback.add_argument('version')
    rollback.add_argument('--wait', type=int, default=300)
    for name in ('status','recover','uninstall','configure-cann'): commands.add_parser(name)
    logs = commands.add_parser('logs'); logs.add_argument('--lines', type=int, default=100)
    return result


def dispatch_existing(args, host, manager):
    # Recovery must not depend on importing the broken release being recovered.
    if args.command == 'recover': return manager.recover()
    if args.command == 'status':
        try: status = host.status()
        except (OSError,ValueError): status = {'running':False}
        return {'current':host.current_version(),'transaction':manager.journal(), 'service':status}
    if args.command == 'rollback':
        version(args.version); verify_installed(ROOT/'releases'/args.version)
        return manager.deploy(args.version, rollback=True, timeout=args.wait)
    if manager.journal().get('phase') not in {None,'complete','recovered','cancelled'}:
        raise ValueError('请先 recover 处理未完成更新，再卸载')
    if args.command=='configure-cann':return host.configure_cann()
    host.uninstall()
    return {'message':'服务和程序已卸载；配置、模型、数据、备份及恢复工具保留在 /opt/card-audit'}


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        platform_check()
        os.umask(0o077)
        secure_root()
        import fcntl
        with (ROOT/'state/admin.lock').open('a') as lock:
            try: fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise ValueError('已有安装或更新任务在执行')
            host = LinuxHost()
            manager = Manager(ROOT, host)
            if getattr(args,'wait',300) < 1: raise ValueError('--wait 必须大于 0')
            if args.command in {'install','update'}:
                value = install_package(args, host, manager)
            elif args.command == 'logs':
                subprocess.run(['journalctl','-u',UNIT,'-n',str(max(1,min(args.lines,10000))),'--no-pager'], check=True)
                return 0
            else:
                value = dispatch_existing(args, host, manager)
            print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as error:
        print('操作失败：'+str(error), file=sys.stderr)
        print('若升级已开始，请运行 card-audit-admin status / logs / recover。', file=sys.stderr)
        return 1
