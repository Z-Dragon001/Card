import sqlite3
from contextlib import closing

import pytest


def test_backup_restore_preserves_wal_data_and_encryption_key(tmp_path):
    from deploy.linux.card_audit_admin.storage import backup, restore
    shared = tmp_path/'shared'; data = shared/'data'; data.mkdir(parents=True)
    (shared/'.env').write_text('KEEP=original')
    keys = data/'integrations/keys'; keys.mkdir(parents=True)
    (keys/'master.key').write_bytes(b'secret-test-key')
    db = sqlite3.connect(data/'audit.db')
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('CREATE TABLE records(value TEXT)')
    db.execute("INSERT INTO records VALUES ('original')"); db.commit()
    target = tmp_path/'backup'
    backup(shared, target)
    db.close()
    with closing(sqlite3.connect(data/'audit.db')) as c:
        c.execute("UPDATE records SET value='modified'")
        c.commit()
    (keys/'master.key').write_bytes(b'changed')
    models = shared/'models'; models.mkdir(); (models/'model.gguf').write_bytes(b'model')
    restore(shared, target)
    with closing(sqlite3.connect(data/'audit.db')) as c:
        assert c.execute('SELECT value FROM records').fetchone()[0] == 'original'
    assert (keys/'master.key').read_bytes() == b'secret-test-key'
    assert (shared/'.env').read_text() == 'KEEP=original'
    assert (models/'model.gguf').read_bytes() == b'model'


def test_incomplete_backup_is_never_restored(tmp_path):
    from deploy.linux.card_audit_admin.storage import restore
    shared = tmp_path/'shared'; shared.mkdir(); (shared/'.env').write_text('keep')
    target = tmp_path/'backup'; target.mkdir()
    with pytest.raises(ValueError, match='备份'):
        restore(shared, target)
    assert (shared/'.env').read_text() == 'keep'


def test_tampered_backup_refuses_to_replace_existing_data(tmp_path):
    from deploy.linux.card_audit_admin.storage import backup, restore
    shared = tmp_path/'shared'; shared.mkdir(); (shared/'.env').write_text('keep')
    target = tmp_path/'backup'; backup(shared, target)
    (target/'.env').write_text('tampered')
    with pytest.raises(ValueError, match='备份'):
        restore(shared, target)
    assert (shared/'.env').read_text() == 'keep'
