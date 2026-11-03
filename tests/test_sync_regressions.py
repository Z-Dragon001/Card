from datetime import datetime, UTC, timedelta, date
import json
import sqlite3

import pytest

from card_audit.data_sync.models import SyncSettings, ListPage, SourceError
from card_audit.data_sync.repository import BusinessRepository
from card_audit.data_sync.manager import SyncManager
from card_audit.data_sync.quality import quality_rules
from card_audit.data_sync.store import iso, utcnow
from test_sync_engine import engine_for, application


def test_fence_acquires_write_lock_before_checking_epoch(tmp_path):
    repo=BusinessRepository(tmp_path/'business.db');store=repo.store;epoch=store.acquire('old')
    with store.connect() as c:
        store.fence(c,epoch)
        assert c.in_transaction
        competing=sqlite3.connect(store.db_path,timeout=.01)
        try:
            with pytest.raises(sqlite3.OperationalError,match='locked'):
                competing.execute('BEGIN IMMEDIATE')
        finally:competing.close()


def test_resume_supervises_old_worker_until_it_relinquishes_lease(tmp_path,monkeypatch):
    manager=SyncManager(tmp_path/'business.db',tmp_path)
    manager.store.save_settings(SyncSettings(start_date=date(2026,10,1)))
    epoch=manager.store.acquire('old-parent',parent_pid=999999)
    monkeypatch.setattr(manager,'_preflight',lambda:None)
    monkeypatch.setattr(manager,'_ensure_monitor',lambda:None)
    spawned=[];monkeypatch.setattr(manager,'_spawn',spawned.append)
    manager.resume()
    assert spawned==[]
    manager.store.finish(epoch,preserve_desired=True)
    manager._supervise_once()
    assert spawned==[epoch+1]
    manager.stop()
    manager._supervise_once()
    assert spawned==[epoch+1]


def test_recent_partitions_leave_rolling_window(tmp_path,monkeypatch):
    engine,store,repo,source=engine_for(tmp_path,[])
    store.save_settings(SyncSettings(start_date=date(2026,10,1),recent_days=1))
    monkeypatch.setattr('card_audit.data_sync.engine.today_cn',lambda:date(2026,10,27))
    engine.seed_schedule()
    monkeypatch.setattr('card_audit.data_sync.engine.today_cn',lambda:date(2026,10,28))
    engine.seed_schedule()
    with store.connect() as c:
        old=c.execute("SELECT state FROM sync_items WHERE task_key='RECENT:NEW:已提交:2026-10-27'").fetchone()
    assert old[0]=='COMPLETE'


def test_service_restart_recovers_worker_that_was_stopping_for_old_parent(tmp_path,monkeypatch):
    manager=SyncManager(tmp_path/'business.db',tmp_path)
    manager.store.save_settings(SyncSettings(start_date=date(2026,10,1)))
    epoch=manager.store.acquire('dead-parent',parent_pid=999999)
    manager.store.heartbeat(epoch,'RUNNING',pid=999997)
    manager.store.request_stop(preserve_desired=True)
    monkeypatch.setattr(manager,'_preflight',lambda:None)
    monkeypatch.setattr(manager,'_ensure_monitor',lambda:None)
    spawned=[];monkeypatch.setattr(manager,'_spawn',spawned.append)
    manager.resume()
    manager.store.finish(epoch,preserve_desired=True)
    manager._supervise_once()
    assert spawned==[epoch+1]


def test_later_page_shift_requires_complete_stable_pass(tmp_path):
    engine,store,repo,source=engine_for(tmp_path,[])
    passes=0
    def pages(business,status,day,page,page_size):
        nonlocal passes
        if page==1:passes+=1
        keys=([['A','B'],['C','D'],['D','F']] if passes==1 else [['A','B'],['C','D'],['E','F']])[page-1]
        return ListPage([{**application(),'申请单编号':key} for key in keys],6)
    source.list_page=pages
    engine.enqueue_partition('BASE','NEW','受理中','2026-10-27',priority=-1)
    for _ in range(15):engine.step()
    with store.connect() as c:
        row=c.execute('SELECT * FROM sync_partitions').fetchone()
    assert row['state']=='RETRY' and row['last_success_at'] is None
    assert '变化' in row['error']


def test_identical_source_duplicate_rows_are_allowed_when_full_pass_is_stable(tmp_path):
    engine,store,repo,source=engine_for(tmp_path,[application(),application(),{**application(),'申请单编号':'B'}])
    source.page_width=2
    engine.enqueue_partition('BASE','NEW','受理中','2026-10-27',priority=-1)
    for _ in range(9):engine.step()
    with store.connect() as c:row=c.execute('SELECT * FROM sync_partitions').fetchone()
    assert row['last_success_at'] and row['row_count']==2


def test_reference_details_and_expiry_gate_clear_audit(tmp_path):
    repo=BusinessRepository(tmp_path/'business.db');store=repo.store;epoch=store.acquire('test')
    today=date.today().isoformat();store.save_settings(SyncSettings(start_date=date.today()))
    repo.apply({**application('已处理'),'申请单编号':'H','申请时间':today},'NEW','LIST',epoch,1)
    repo.apply(application(),'NEW','DETAIL',epoch,2)
    with store.connect() as c:
        for status in ('制卡中','已处理'):
            c.execute('INSERT INTO sync_partitions(id,kind,business_type,status,day,state,last_success_at) VALUES(?,?,?,?,?,?,?)',
                      (status,'BASE','NEW',status,today,'COMPLETE',iso()))
    records,state=repo.read_snapshot();target=next(r for r in records if r.application_no=='A')
    assert not state['sync_context']['reference_coverage_complete']
    assert 'SYNC-HISTORY' in {r.rule_id for r in quality_rules(target,state['sync_context'])}
    repo.apply({'申请单编号':'H'},'NEW','DETAIL',epoch,3)
    records,state=repo.read_snapshot()
    assert state['sync_context']['reference_coverage_complete']
    with store.connect() as c:
        c.execute('UPDATE application_sync SET detail_checked_at=? WHERE application_no=?',(iso(utcnow()-timedelta(days=30)),'A'))
    records,state=repo.read_snapshot();target=next(r for r in records if r.application_no=='A')
    assert 'SYNC-DETAIL' in {r.rule_id for r in quality_rules(target,state['sync_context'])}


def test_quality_downgrade_and_expiry_mark_existing_audit_for_recheck(tmp_path):
    from card_audit.review_state import review_freshness,application_fingerprint
    from types import SimpleNamespace
    repo=BusinessRepository(tmp_path/'business.db');epoch=repo.store.acquire('test')
    repo.apply(application(),'NEW','DETAIL',epoch,1)
    before=repo.read_snapshot()[0][0]
    audit=SimpleNamespace(application_snapshot=before.model_dump(mode='json'),
        application_fingerprint=application_fingerprint(before.model_dump(mode='json')),reference_version=before.sync_metadata['reference_version'])
    with repo.store.connect() as c:c.execute('UPDATE application_sync SET detail_checked_at=?',(iso(utcnow()-timedelta(days=30)),))
    expired=repo.read_snapshot()[0][0]
    assert review_freshness(expired,audit)['needs_reaudit']
    repo.apply({'申请单编号':'A'},'NEW','DETAIL',epoch,2,quality='ERROR')
    after=repo.read_snapshot()[0][0]
    assert review_freshness(after,audit)['needs_reaudit']
