#!/usr/bin/env python3
"""Build on Ubuntu 22.04 ARM64; never reuse the development virtualenv."""
import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO/'deploy/linux'))
from card_audit_admin.bundle import PLATFORM, digest, unpack, version
from card_audit_admin.storage import tree_files


def command(args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, text=True, capture_output=True, **kwargs)


def check_build_platform():
    if platform.system() != 'Linux' or platform.machine() not in {'aarch64','arm64'}:
        raise ValueError('请在 Ubuntu 22.04 ARM64 构建，不能使用 Windows 虚拟环境打包')
    system = dict(line.split('=',1) for line in Path('/etc/os-release').read_text().splitlines() if '=' in line)
    if system.get('ID','').strip('"') != 'ubuntu' or system.get('VERSION_ID','').strip('"') != '22.04':
        raise ValueError('构建机必须为 Ubuntu 22.04 ARM64')


def copy_runtime(source, target):
    source, target = Path(source).resolve(), Path(target)
    if (source/'pyvenv.cfg').exists() or not (source/'lib/python3.12/os.py').is_file() or not (source/'bin/python3.12').is_file():
        raise ValueError('需要完整的独立 Python 3.12 发行目录，不能是 .venv')
    def copy(item, dest, ancestors):
        resolved = item.resolve(strict=True)
        if not resolved.is_relative_to(source) or resolved in ancestors:
            raise ValueError('Python 发行目录包含外部链接或循环链接')
        if item.name == '__pycache__' or item.suffix == '.pyc': return
        if resolved.is_dir():
            dest.mkdir(mode=0o755)
            if item.name == 'site-packages': return
            for child in item.iterdir(): copy(child, dest/child.name, ancestors|{resolved})
        elif resolved.is_file():
            shutil.copyfile(resolved, dest)
            dest.chmod(0o755 if resolved.stat().st_mode & 0o111 else 0o644)
        else: raise ValueError('Python 发行目录包含特殊文件')
    copy(source, target, set())
    # Only the disposable copy is ours to populate; keep uv's source untouched.
    (target/'lib/python3.12/EXTERNALLY-MANAGED').unlink(missing_ok=True)


def copy_resources(repo, stage):
    repo, stage = Path(repo), Path(stage)
    for source, target in [('config/rules.json','config/rules.json'),
                           ('spider/spider_core.py','spider/spider_core.py'),
                           ('deploy/linux/run.py','admin/run.py'),
                           ('deploy/linux/install.sh','install.sh'),
                           ('deploy/linux/README.md','README.md'), ('uv.lock','uv.lock')]:
        src, dst = repo/source, stage/target
        if src.is_symlink(): raise ValueError('发布资源不能是链接')
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    extension = repo/'browser_extension'
    for source in tree_files(extension):
        dest = stage/'browser_extension'/source.relative_to(extension)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    admin = repo/'deploy/linux/card_audit_admin'
    for source in tree_files(admin):
        if source.suffix != '.py': continue
        dest = stage/'admin/card_audit_admin'/source.relative_to(admin)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    (stage/'install.sh').chmod(0o755)


def manifest_for(stage, release, upgrade_from, schema):
    version(release)
    for old in upgrade_from:
        if version(old) >= version(release): raise ValueError('升级来源必须早于发布版本')
    if schema < 1: raise ValueError('schema 必须是正整数')
    files = {p.relative_to(stage).as_posix():digest(p) for p in tree_files(stage) if p.name != 'release.json'}
    return {'format':1, 'version':release, 'platform':PLATFORM, 'schema':schema,
            'upgrade_from':upgrade_from, 'files':files}


def build(args):
    check_build_platform()
    version(args.version)
    for executable in ('uv','openssl'):
        if not shutil.which(executable): raise ValueError('构建机缺少 '+executable)
    output = Path(args.output).resolve(); output.mkdir(parents=True, exist_ok=True)
    archive_path = output/f'card-audit-{args.version}-{PLATFORM}.tar.gz'
    if archive_path.exists() or Path(str(archive_path)+'.sig').exists(): raise ValueError('输出版本已存在，拒绝覆盖')
    key = Path(args.signing_key).resolve(strict=True)
    if args.python_home:
        runtime = Path(args.python_home).resolve()
    else:
        command(['uv','python','install','3.12'], cwd=REPO)
        executable = command(['uv','python','find','--managed-python','3.12'], cwd=REPO).stdout.strip()
        runtime = Path(executable).resolve().parent.parent
    with tempfile.TemporaryDirectory(prefix='card-audit-build-') as folder:
        work = Path(folder); stage = work/'release'; stage.mkdir()
        copy_runtime(runtime, stage/'python')
        copy_resources(REPO, stage)
        python = stage/'python/bin/python3.12'
        requirement = work/'requirements.txt'
        command(['uv','export','--locked','--no-dev','--extra','spider','--no-emit-project',
                 '--format','requirements-txt','--output-file',requirement], cwd=REPO)
        command(['uv','pip','install','--python',python,'--require-hashes','--only-binary',':all:',
                 '-r',requirement], cwd=REPO)
        wheel_dir = work/'wheel'
        command(['uv','build','--wheel','--out-dir',wheel_dir], cwd=REPO)
        wheel, = wheel_dir.glob('*.whl')
        command(['uv','pip','install','--python',python,'--no-deps',wheel], cwd=REPO)
        command(['uv','pip','check','--python',python])
        # Smoke the relocated runtime against disposable empty business data.
        probe = work/'probe'; release = probe/'releases'/args.version
        release.parent.mkdir(parents=True); release.symlink_to(stage, target_is_directory=True)
        shared = probe/'shared'; shared.mkdir()
        env = {'PATH':os.environ['PATH'], 'CARD_AUDIT_PROJECT_DIR':str(shared),
               'CARD_AUDIT_SYSTEM_DB_PATH':str(shared/'data/audit.db'),
               'CARD_AUDIT_ENTERPRISE_CACHE_DB_PATH':str(shared/'data/company.db'),
               'CARD_AUDIT_RULE_CONFIG_PATH':str(stage/'config/rules.json'),
               'CARD_AUDIT_CRAWLER_DIR':str(stage/'spider'),
               'CARD_AUDIT_MAINTENANCE_FILE':str(probe/'state/maintenance')}
        (probe/'state').mkdir(); (probe/'state/maintenance').write_text('build-test')
        smoke = '''from card_audit.main import create_app
from fastapi.testclient import TestClient
with TestClient(create_app()) as client:
    status=client.get('/api/operations/status').json()
    assert status['database_ready'] and status['maintenance'], status
    assert client.get('/').status_code==200
    assert client.get('/assets/app.js').status_code==200
    assert client.get('/api/applications').status_code==503
'''
        command([python,'-I','-B','-c',smoke], cwd=shared, env=env)
        provenance = {'python':command([python,'--version']).stdout.strip(),
                      'build_os':platform.platform(), 'architecture':platform.machine(),
                      'execution':os.environ.get('CARD_AUDIT_BUILD_EXECUTION','unspecified'),
                      'lock_sha256':digest(REPO/'uv.lock'),
                      'runtime_smoke_passed':True, 'systemd_install_verified':False}
        (stage/'build-info.json').write_text(json.dumps(provenance, indent=2), encoding='utf-8')
        # Remove bytecode created by dependency installation; ship only managed payload.
        for file in list(stage.rglob('*.pyc')): file.unlink()
        for directory in sorted(stage.rglob('__pycache__'), key=lambda p:len(p.parts), reverse=True):
            if not any(directory.iterdir()): directory.rmdir()
        manifest = manifest_for(stage,args.version,args.upgrade_from,args.schema)
        (stage/'release.json').write_text(json.dumps(manifest,sort_keys=True,indent=2), encoding='utf-8')
        staged_archive = work/archive_path.name
        with tarfile.open(staged_archive,'w:gz',dereference=True) as archive:
            for file in sorted(tree_files(stage)):
                name = file.relative_to(stage).as_posix()
                info = archive.gettarinfo(str(file), arcname=name)
                info.uid=info.gid=0; info.uname=info.gname='root'
                info.mode=0o755 if file.stat().st_mode & 0o111 else 0o644
                with file.open('rb') as content: archive.addfile(info,content)
        signature = work/'package.sig'
        command(['openssl','dgst','-sha256','-sign',key,'-out',signature,staged_archive])
        public = work/'release-public.pem'
        command(['openssl','pkey','-in',key,'-pubout','-out',public])
        unpack(staged_archive,signature,public,work/'verified')
        # Check the final archive after extraction at a different absolute location.
        command([work/'verified/python/bin/python3.12','-I','-B','-c',smoke], cwd=shared, env=env)
        shutil.copyfile(staged_archive,archive_path)
        shutil.copyfile(signature,str(archive_path)+'.sig')
        Path(str(archive_path)+'.sha256').write_text(digest(archive_path)+'  '+archive_path.name+'\n')
        shutil.copyfile(public,output/f'release-public-{args.version}.pem')
    print('构建完成：'+str(archive_path))
    print('已验证运行时、页面与签名解包；发布前仍需在验收机验证 systemd 安装、升级和恢复。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', required=True)
    parser.add_argument('--upgrade-from', action='append', default=[])
    parser.add_argument('--schema', type=int, default=1)
    parser.add_argument('--signing-key', required=True)
    parser.add_argument('--python-home', help='现有独立 Python 3.12 目录；省略则使用 uv 下载')
    parser.add_argument('--output', default=str(REPO/'dist/linux'))
    args = parser.parse_args()
    try: build(args)
    except (OSError,ValueError,subprocess.CalledProcessError) as error:
        print('构建失败：'+str(error), file=sys.stderr)
        if isinstance(error,subprocess.CalledProcessError): print(error.stderr[-6000:], file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__': main()
