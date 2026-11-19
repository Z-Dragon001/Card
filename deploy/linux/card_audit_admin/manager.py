"""Durable upgrade transaction. All callers must hold the instance lock."""
import json
import uuid
from pathlib import Path

from .bundle import check_upgrade, version
from .storage import atomic_json, backup, restore, sync_dir


class Manager:
    def __init__(self, root, host):
        self.root, self.host = Path(root), host
        self.marker = self.root/'state/maintenance'
        self.record = self.root/'state/transaction.json'

    def journal(self):
        return json.loads(self.record.read_text()) if self.record.exists() else {}

    def save(self, value):
        atomic_json(self.record, value)

    def maintain(self, enabled):
        if enabled:
            atomic_json(self.marker, {'maintenance': True})
            self.marker.chmod(0o644)
        elif self.marker.exists():
            self.marker.unlink(); sync_dir(self.marker.parent)

    def manifest(self, value):
        version(value)
        return json.loads((self.root/'releases'/value/'release.json').read_text())

    def deploy(self, target, rollback=False, timeout=300):
        if self.journal().get('phase') not in {None, 'complete', 'recovered', 'cancelled'}:
            raise ValueError('有未完成的更新，请先执行 recover')
        manifest = self.manifest(target)
        old = self.host.current_version()
        if old == target: return {'version': target, 'unchanged': True}
        if rollback:
            if old is None or version(target) >= version(old):
                raise ValueError('rollback 只允许选择已安装的旧版本')
            if manifest['schema'] != self.manifest(old)['schema']:
                raise ValueError('数据库 schema 不兼容，不能仅回退程序')
        else: check_upgrade(manifest, old)
        self.host.prepare()
        self.host.preflight(self.root/'releases'/target)
        self.host.check_space()
        job = {'phase':'prepared', 'old':old, 'new':target,
               'backup':uuid.uuid4().hex, 'backup_ready':False, 'opened':False}
        self.save(job)
        try:
            self.maintain(True)
            if old: self.host.drain(timeout)
        except Exception:
            self.maintain(False)
            job['phase']='cancelled'; self.save(job)
            raise
        try:
            job['phase']='stopping'; self.save(job)
            self.host.stop()
            job['phase']='backing_up'; self.save(job)
            backup(self.root/'shared', self.root/'backups'/job['backup'])
            job.update(phase='backed_up', backup_ready=True); self.save(job)
            self.host.switch(target)
            job['phase']='switched'; self.save(job)
            self.host.repair_permissions()
            self.host.start()
            self.host.wait_ready(target, maintenance=True)
            self.open_business(job)
        except Exception:
            if not job['opened']:
                self.recover()
            else:
                # Business may already have written: never restore its predecessor's DB.
                self.maintain(True)
            raise
        return {'version':target, 'backup':job['backup']}

    def open_business(self, job):
        # Persist the irreversible data boundary BEFORE removing admission control.
        # Stop while gated, then normal startup resumes sync/model desired state.
        self.host.stop()
        job.update(phase='opened', opened=True); self.save(job)
        try:
            self.maintain(False)
            self.host.start()
            self.host.wait_ready(job['new'], maintenance=False)
        except Exception:
            self.maintain(True)
            raise
        job['phase']='complete'; self.save(job)

    def recover(self):
        job = self.journal()
        if job.get('phase') in {None, 'complete', 'recovered', 'cancelled'}:
            return {'message':'没有待恢复的更新'}
        if job.get('phase') == 'prepared':
            # Draining was interrupted before any stop/backup/switch was requested.
            # Cancel admission control without interrupting existing business work.
            self.maintain(False)
            job['phase']='cancelled'; self.save(job)
            return {'message':'已取消尚未停服的更新，现有任务继续运行'}
        self.maintain(True)
        self.host.stop()
        if job.get('opened'):
            # Retry the current version, preserving all writes since opening.
            self.host.switch(job['new'])
            self.host.repair_permissions()
            self.host.start()
            self.host.wait_ready(job['new'], maintenance=True)
            self.open_business(job)
        else:
            if job.get('backup_ready'):
                backup_id = job['backup']
                if not backup_id.isalnum(): raise ValueError('备份标识无效')
                restore(self.root/'shared', self.root/'backups'/backup_id)
            self.host.switch(job['old'])
            self.host.repair_permissions()
            if job['old']:
                self.host.start()
                self.host.wait_ready(job['old'], maintenance=True)
                job.update(recovered_from=job['new'], new=job['old'])
                self.open_business(job)
            else:
                self.maintain(False)
            job['phase']='recovered'; self.save(job)
        return {'message':'恢复完成', 'version':self.host.current_version()}
