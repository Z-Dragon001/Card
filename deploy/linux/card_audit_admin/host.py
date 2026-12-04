"""Ubuntu/systemd adapter. Administrative operations never run via a shell."""
import json
import os
import platform
import re
import shutil
import shlex
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from .bundle import version
from .storage import atomic_json, sync_dir, tree_files

UNIT = 'card-audit.service'
ROOT = Path('/opt/card-audit')
UNIT_PATH = Path('/etc/systemd/system')/UNIT
WRAPPER = Path('/usr/local/bin/card-audit-admin')


def accelerator_groups():
    """Reuse installed device groups; do not alter drivers or device permissions."""
    import grp
    groups=set()
    try:
        group=grp.getgrnam('HwHiAiUser')
        if group.gr_gid:groups.add(group.gr_name)
    except KeyError:pass
    for path in [*Path('/dev').glob('davinci*'),Path('/dev/devmm_svm'),Path('/dev/hisi_hdc')]:
        if not path.exists() or not path.is_char_device():continue
        try:
            group=grp.getgrgid(path.stat().st_gid)
            if group.gr_gid and re.fullmatch(r'[a-zA-Z_][\w-]*',group.gr_name):groups.add(group.gr_name)
        except (KeyError,OSError):continue
    return sorted(groups)


def read_port(env):
    value = '8010'
    if Path(env).exists():
        for line in Path(env).read_text(encoding='utf-8').splitlines():
            key, sep, candidate = line.partition('=')
            if sep and key.strip().upper() == 'CARD_AUDIT_PORT':
                words = shlex.split(candidate, comments=True)
                value = words[0] if len(words) == 1 else ''
    if not value.isdecimal() or not 1 <= int(value) <= 65535:
        raise ValueError('CARD_AUDIT_PORT 必须直接填写 1–65535 的端口数字')
    return int(value)


def run(args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=180, **kwargs)


def platform_check():
    if platform.system() != 'Linux' or platform.machine() not in {'aarch64', 'arm64'}:
        raise ValueError('安装器仅支持 Linux ARM64 / aarch64')
    release = dict(line.split('=',1) for line in Path('/etc/os-release').read_text().splitlines() if '=' in line)
    if release.get('ID','').strip('"') != 'ubuntu' or release.get('VERSION_ID','').strip('"') != '22.04':
        raise ValueError('此安装包仅支持 Ubuntu 22.04')
    if os.geteuid() != 0: raise ValueError('请使用 sudo 由服务器管理员执行')
    for executable in ('openssl','systemctl','runuser','useradd'):
        if not shutil.which(executable): raise ValueError('服务器缺少基础组件：'+executable)
    if not Path('/run/systemd/system').exists(): raise ValueError('需要以 systemd 运行的服务器')


class LinuxHost:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        if self.root != ROOT: raise ValueError('生产安装目录固定为 /opt/card-audit')
        self.port = 8010

    def current_version(self):
        current = self.root/'current'
        if not current.is_symlink():
            if current.exists(): raise ValueError('current 不是受管版本链接')
            return None
        target = current.resolve(strict=True)
        if target.parent != self.root/'releases': raise ValueError('current 指向受管目录之外')
        version(target.name)
        return target.name

    def switch(self, value):
        current = self.root/'current'
        if value is None:
            if current.is_symlink(): current.unlink()
        else:
            version(value)
            temporary = self.root/'current.next'
            if temporary.is_symlink(): temporary.unlink()
            temporary.symlink_to('releases/'+value, target_is_directory=True)
            os.replace(temporary, current)
        sync_dir(self.root)

    def prepare(self):
        import pwd
        try: account = pwd.getpwnam('card-audit')
        except KeyError:
            run(['useradd','--system','--user-group','--home-dir',str(self.root/'shared'),
                 '--shell','/usr/sbin/nologin','card-audit'])
            account = pwd.getpwnam('card-audit')
        if account.pw_uid == 0 or account.pw_shell not in {'/usr/sbin/nologin','/sbin/nologin','/bin/false'}:
            raise ValueError('现有 card-audit 账号不符合专用服务账号要求')
        shared = self.root/'shared'
        shared.mkdir(exist_ok=True, mode=0o755); shared.chmod(0o755)
        for name in ('data','models','runtime','spider_data','logs'):
            path = shared/name
            if path.is_symlink(): raise ValueError('受管数据目录不能是链接')
            path.mkdir(exist_ok=True, mode=0o750)
            os.chown(path, account.pw_uid, account.pw_gid)
            path.chmod(0o750)
        env = shared/'.env'
        if env.is_symlink(): raise ValueError('.env 不能是链接')
        if not env.exists():
            env.write_text('CARD_AUDIT_HOST=127.0.0.1\nCARD_AUDIT_PORT=8010\nCARD_AUDIT_DATA_SOURCE_TYPE=spider\n', encoding='utf-8')
        os.chown(env, 0, account.pw_gid); env.chmod(0o640)
        content = '''# Managed by card-audit installer
[Unit]
Description=Card Audit Application
After=network.target
StartLimitIntervalSec=120
StartLimitBurst=5
[Service]
Type=simple
User=card-audit
Group=card-audit
WorkingDirectory=/opt/card-audit/shared
Environment=CARD_AUDIT_PROJECT_DIR=/opt/card-audit/shared
Environment=CARD_AUDIT_CRAWLER_DIR=/opt/card-audit/current/spider
Environment=CARD_AUDIT_RULE_CONFIG_PATH=/opt/card-audit/current/config/rules.json
Environment=CARD_AUDIT_MAINTENANCE_FILE=/opt/card-audit/state/maintenance
Environment=CARD_AUDIT_RELEASE_MANIFEST=/opt/card-audit/current/release.json
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=/opt/card-audit/current/python/bin/python3.12 -I -B -m card_audit.deployment
Restart=on-failure
RestartSec=5
TimeoutStopSec=180
KillMode=control-group
UMask=0077
NoNewPrivileges=true
ProtectSystem=strict
PrivateTmp=true
ReadWritePaths=/opt/card-audit/shared/data /opt/card-audit/shared/models /opt/card-audit/shared/runtime /opt/card-audit/shared/spider_data /opt/card-audit/shared/logs
[Install]
WantedBy=multi-user.target
'''
        groups=accelerator_groups()
        if groups:content=content.replace('Group=card-audit\n','Group=card-audit\nSupplementaryGroups='+' '.join(groups)+'\n')
        if UNIT_PATH.exists() and not UNIT_PATH.read_text().startswith('# Managed by card-audit installer'):
            raise ValueError('已有同名系统服务，拒绝覆盖')
        UNIT_PATH.write_text(content); UNIT_PATH.chmod(0o644)
        wrapper = '#!/bin/sh\n# Managed by card-audit installer\nexec /usr/bin/python3 -I -B /opt/card-audit/admin/run.py "$@"\n'
        if WRAPPER.exists() and 'Managed by card-audit installer' not in WRAPPER.read_text():
            raise ValueError('已有同名管理命令，拒绝覆盖')
        WRAPPER.write_text(wrapper); WRAPPER.chmod(0o755)
        run(['systemctl','daemon-reload']); run(['systemctl','enable',UNIT])

    def repair_permissions(self):
        import pwd
        account = pwd.getpwnam('card-audit')
        # Only databases/keys are copied during recovery; never walk large model files.
        data = self.root/'shared/data'
        tree_files(data)
        for path in [data, *data.rglob('*')]:
            os.chown(path, account.pw_uid, account.pw_gid)
            path.chmod(0o750 if path.is_dir() else 0o600)
        env = self.root/'shared/.env'
        if env.is_symlink(): raise ValueError('.env 不能是链接')
        if env.exists():
            os.chown(env, 0, account.pw_gid); env.chmod(0o640)

    def preflight(self, release):
        env = {'PATH':'/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
               'CARD_AUDIT_PROJECT_DIR':str(self.root/'shared'),
               'CARD_AUDIT_CRAWLER_DIR':str(release/'spider'),
               'CARD_AUDIT_RULE_CONFIG_PATH':str(release/'config/rules.json'),
               'CARD_AUDIT_MAINTENANCE_FILE':str(self.root/'state/maintenance'),
               'CARD_AUDIT_RELEASE_MANIFEST':str(release/'release.json')}
        result = run(['runuser','-u','card-audit','--',str(release/'python/bin/python3.12'),
                      '-I','-B','-m','card_audit.deployment','--check'], cwd=self.root/'shared', env=env)
        settings = json.loads(result.stdout)
        self.port = read_port(self.root/'shared/.env')
        if self.port != settings['port']: raise ValueError('应用端口与管理端口不一致')
        if self.current_version() is None:
            with socket.socket() as listener:
                listener.bind((settings['host'], self.port))
        info = {'architecture':platform.machine(), 'os':platform.platform(),
                'cpu_count':os.cpu_count(), 'memory_bytes':os.sysconf('SC_PHYS_PAGES')*os.sysconf('SC_PAGE_SIZE'),
                'ascend_detected':Path('/usr/local/Ascend').exists(),
                'npu_smi_available':bool(shutil.which('npu-smi')),
                'note':'仅记录环境；CANN 后端在模型设置中单独检测、准备组件和验证；不更改驱动或 Toolkit'}
        if info['npu_smi_available']:
            try:
                result = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10)
                info['npu_info'] = result.stdout[:20000]
                info['npu_info_ok'] = result.returncode == 0
            except (OSError, subprocess.TimeoutExpired): info['npu_info_ok'] = False
        atomic_json(self.root/'state/hardware.json', info)

    def configure_cann(self):
        current=self.current_version()
        if not current:raise ValueError('请先安装审核系统')
        marker=self.root/'state/maintenance'
        if marker.exists():raise ValueError('系统处于维护状态，请先完成更新或恢复')
        # Gate new business before draining, then refresh the service's device groups.
        atomic_json(marker,{'maintenance':True});marker.chmod(0o644)
        stopped=False
        try:
            self.drain(300)
            self.prepare()
            self.stop();stopped=True
        finally:
            marker.unlink(missing_ok=True);sync_dir(marker.parent)
            if stopped:self.start()
        self.wait_ready(current,maintenance=False)
        return {'configured':True,'device_groups':accelerator_groups(),
                'message':'已刷新服务的昇腾设备组权限并重启审核系统；请在模型配置中检测硬件'}

    def status(self):
        self.port = read_port(self.root/'shared/.env')
        # Bypass proxy environment variables for local operational checks.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{self.port}/api/operations/status', timeout=10) as response:
            return json.loads(response.read(1024*1024))

    def drain(self, timeout):
        state = run(['systemctl','show',UNIT,'--property=ActiveState','--value']).stdout.strip()
        if state in {'inactive','failed'}: return
        deadline = time.monotonic()+timeout
        while True:
            status = self.status()
            if status['maintenance'] and not any(status[k] for k in ('active_requests','active_batches','active_model_tasks')):
                return
            if time.monotonic() >= deadline: raise TimeoutError('现有任务尚未结束，取消更新；请稍后重试')
            time.sleep(1)

    def stop(self):
        run(['systemctl','stop',UNIT])
        state = run(['systemctl','show',UNIT,'--property=ActiveState','--value']).stdout.strip()
        if state not in {'inactive','failed'}: raise RuntimeError('服务尚未完全停止，不能备份')
        cgroup = run(['systemctl','show',UNIT,'--property=ControlGroup','--value']).stdout.strip()
        if cgroup:
            base = Path('/sys/fs/cgroup')/cgroup.lstrip('/')
            if not base.resolve().is_relative_to(Path('/sys/fs/cgroup')): raise ValueError('异常 cgroup')
            for file in [base/'cgroup.procs', *base.glob('**/cgroup.procs')]:
                if file.exists() and file.read_text().strip(): raise RuntimeError('服务仍有子进程，未执行备份')

    def start(self):
        run(['systemctl','reset-failed',UNIT]); run(['systemctl','start',UNIT])

    def wait_ready(self, expected, maintenance):
        deadline = time.monotonic()+90
        while time.monotonic() < deadline:
            try:
                value = self.status()
                if value['version'] == expected and value['maintenance'] == maintenance and value['database_ready']:
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    with opener.open(f'http://127.0.0.1:{self.port}/', timeout=10) as response:
                        if response.status == 200 and b'<html' in response.read(1024*1024).lower(): return
            except (OSError, ValueError, KeyError): pass
            time.sleep(1)
        raise RuntimeError('服务未通过就绪检查，请用 logs 查看原因；维护标记将保留')

    def check_space(self, additional=0):
        size = sum(p.stat().st_size for p in tree_files(self.root/'shared/data'))
        if shutil.disk_usage(self.root).free < additional + size*3 + 1024**3:
            raise ValueError('磁盘空间不足：除包及解压空间外，需保留三份数据空间及至少 1 GiB 余量')

    def uninstall(self):
        # Remove only the fixed, root-owned application releases; retain instance data.
        self.stop()
        run(['systemctl','disable',UNIT])
        if UNIT_PATH.exists() and UNIT_PATH.read_text().startswith('# Managed by card-audit installer'):
            UNIT_PATH.unlink()
        if WRAPPER.exists() and 'Managed by card-audit installer' in WRAPPER.read_text(): WRAPPER.unlink()
        run(['systemctl','daemon-reload'])
        self.switch(None)
        releases = self.root/'releases'
        if releases != ROOT/'releases' or releases.is_symlink(): raise ValueError('程序目录异常')
        shutil.rmtree(releases)
        releases.mkdir(mode=0o755)
