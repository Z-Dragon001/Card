import json
from pathlib import Path

import pytest

from deploy.linux.card_audit_admin.storage import atomic_json


class Host:
    def __init__(self, root):
        self.root = root
        self.running = True
        self.current = '1.0.0'
        self.fail_version = None
        self.busy = False
        self.starts = []

    def prepare(self): pass
    def preflight(self, release): pass
    def current_version(self): return self.current
    def switch(self, value): self.current = value
    def repair_permissions(self): pass
    def stop(self): self.running = False
    def start(self):
        self.running = True
        self.starts.append(self.current)
        if self.current == self.fail_version:
            (self.root/'shared/data/value').write_text('migrated')
    def wait_ready(self, expected, maintenance):
        if self.current == self.fail_version: raise RuntimeError('startup failure')
    def drain(self, timeout):
        if self.busy: raise TimeoutError('busy')
    def check_space(self): pass


@pytest.fixture
def instance(tmp_path):
    from deploy.linux.card_audit_admin.manager import Manager
    (tmp_path/'shared/data').mkdir(parents=True)
    (tmp_path/'shared/data/value').write_text('original')
    (tmp_path/'shared/.env').write_text('KEY=unchanged')
    (tmp_path/'shared/models').mkdir()
    (tmp_path/'shared/models/model.gguf').write_bytes(b'unchanged-model')
    for v in ('1.0.0', '1.1.0', '2.0.0'):
        atomic_json(tmp_path/f'releases/{v}/release.json', {
            'version':v, 'schema':2 if v=='2.0.0' else 1,
            'upgrade_from':['1.0.0','1.1.0'], 'files':{}})
    host = Host(tmp_path)
    return Manager(tmp_path, host), host


def test_upgrade_preserves_data_and_opens_only_after_validation(instance):
    manager, host = instance
    manager.deploy('1.1.0')
    assert host.current == '1.1.0'
    assert (host.root/'shared/data/value').read_text() == 'original'
    assert (host.root/'shared/models/model.gguf').read_bytes() == b'unchanged-model'
    assert not manager.marker.exists()
    assert manager.journal()['phase'] == 'complete'


def test_failed_migration_restores_data_and_old_release(instance):
    manager, host = instance
    host.fail_version = '1.1.0'
    with pytest.raises(RuntimeError, match='startup failure'):
        manager.deploy('1.1.0')
    assert host.current == '1.0.0' and host.running
    assert (host.root/'shared/data/value').read_text() == 'original'
    assert (host.root/'shared/.env').read_text() == 'KEY=unchanged'
    assert not manager.marker.exists()


def test_busy_timeout_keeps_existing_work_running(instance):
    manager, host = instance
    host.busy = True
    with pytest.raises(TimeoutError): manager.deploy('1.1.0')
    assert host.current == '1.0.0' and host.running
    assert host.starts == []
    assert not manager.marker.exists()


def test_recover_interrupted_switch_restores_complete_snapshot(instance):
    from deploy.linux.card_audit_admin.storage import backup
    manager, host = instance
    backup(host.root/'shared', host.root/'backups/crash')
    manager.save({'phase':'switched','old':'1.0.0','new':'1.1.0',
                  'backup':'crash','backup_ready':True,'opened':False})
    (host.root/'shared/data/value').write_text('partial-migration')
    host.current = '1.1.0'
    manager.recover()
    assert host.current == '1.0.0'
    assert (host.root/'shared/data/value').read_text() == 'original'


def test_recovery_after_open_never_restores_old_data(instance):
    manager, host = instance
    manager.deploy('1.1.0')
    job = manager.journal(); job['phase'] = 'opened'; manager.save(job)
    (host.root/'shared/data/value').write_text('new-business-write')
    manager.recover()
    assert host.current == '1.1.0'
    assert (host.root/'shared/data/value').read_text() == 'new-business-write'


def test_rollback_rejects_incompatible_schema_and_keeps_new_data(instance):
    manager, host = instance
    host.current = '2.0.0'
    with pytest.raises(ValueError, match='兼容'): manager.deploy('1.0.0', rollback=True)
    assert host.current == '2.0.0'
    host.current = '1.1.0'
    (host.root/'shared/data/value').write_text('new-business-write')
    manager.deploy('1.0.0', rollback=True)
    assert host.current == '1.0.0'
    assert (host.root/'shared/data/value').read_text() == 'new-business-write'


def test_unfinished_upgrade_requires_recovery(instance):
    manager, host = instance
    manager.save({'phase':'backing_up','old':'1.0.0','new':'1.1.0'})
    with pytest.raises(ValueError, match='recover'): manager.deploy('1.1.0')
    assert host.current == '1.0.0'


def test_recovery_reopening_old_version_also_commits_data_boundary(instance):
    from deploy.linux.card_audit_admin.storage import backup
    manager, host = instance
    backup(host.root/'shared', host.root/'backups/crash')
    manager.save({'phase':'switched','old':'1.0.0','new':'1.1.0',
                  'backup':'crash','backup_ready':True,'opened':False})
    original = host.wait_ready
    def disconnect(expected, maintenance):
        if not maintenance:
            (host.root/'shared/data/value').write_text('write-after-recovery')
            raise RuntimeError('lost health response after reopening')
        return original(expected, maintenance)
    host.wait_ready = disconnect
    with pytest.raises(RuntimeError): manager.recover()
    host.wait_ready = original
    manager.recover()
    assert (host.root/'shared/data/value').read_text() == 'write-after-recovery'


def test_first_install_failure_can_be_retried_without_existing_current(instance):
    manager, host = instance
    host.current = None; host.fail_version = '1.0.0'
    with pytest.raises(RuntimeError): manager.deploy('1.0.0')
    assert host.current is None and not host.running
    assert (host.root/'shared/data/value').read_text() == 'original'
    host.fail_version = None
    manager.deploy('1.0.0')
    assert host.current == '1.0.0' and host.running


def test_interrupted_drain_recovery_never_stops_inflight_requests(instance):
    manager, host = instance
    manager.save({'phase':'prepared','old':'1.0.0','new':'1.1.0',
                  'backup':'not-created','backup_ready':False,'opened':False})
    manager.maintain(True)
    def forbidden_stop(): raise AssertionError('must preserve active requests')
    host.stop = forbidden_stop
    manager.recover()
    assert not manager.marker.exists() and host.current == '1.0.0'
    assert host.starts == []

