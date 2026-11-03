import os
from pathlib import Path
import subprocess
import time

from card_audit.data_sync.manager import SyncManager
from card_audit.data_sync.models import SyncSettings,today_cn
from card_audit.data_sync.processes import process_birth
from card_audit.data_sync.repository import BusinessRepository


def test_real_worker_waits_for_login_and_stops_without_advancing_checkpoint(tmp_path):
    # Exercise actual OS worker lifecycle without opening a browser or contacting B.
    core=tmp_path/'spider';core.mkdir()
    (core/'spider_core.py').write_text('''
from pathlib import Path
class Driver:
    current_url='https://example.test/cas/login'
class SpiderContext:
    def __init__(self,**kwargs):self.driver=Driver()
    def start_browser(self):return True
    def open_login_page(self):pass
    def quit(self):Path(__file__).with_name('closed.txt').write_text('closed')
''',encoding='utf-8')
    repo=BusinessRepository(tmp_path/'business.db')
    manager=SyncManager(repo.store.db_path,core)
    manager.store.save_settings(SyncSettings(start_date=today_cn()))
    assert process_birth(os.getpid())
    child=None
    try:
        manager.start();child=manager.process
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            row=manager.store.runtime()
            if row['state']=='WAITING_LOGIN':break
            assert child.poll() is None
            time.sleep(.1)
        assert row['state']=='WAITING_LOGIN'
        # Windows venv python.exe can launch the actual worker as a child.
        assert row['parent_pid']==os.getpid()
        assert row['worker_birth']==process_birth(row['pid'])
        with repo.store.connect() as c:
            assert c.execute('SELECT COUNT(*) FROM sync_items').fetchone()[0]==0
            assert c.execute('SELECT COUNT(*) FROM sync_partitions').fetchone()[0]==0
        manager.stop();child.wait(timeout=10)
        assert manager.store.runtime()['state']=='STOPPED'
        assert not manager.store.runtime()['desired_running']
        assert (core/'closed.txt').exists()
    finally:
        manager.shutdown()
        if child and child.poll() is None:child.terminate();child.wait(timeout=5)
