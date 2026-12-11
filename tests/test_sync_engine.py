from datetime import datetime, UTC

from card_audit.data_sync.engine import SyncEngine
from card_audit.data_sync.models import ListPage,Component,SourceError,SyncSettings
from card_audit.data_sync.repository import BusinessRepository
from card_audit.data_sync.store import SyncStore


class FakeSource:
    def __init__(self,rows):self.rows=rows;self.calls=[];self.fail_page=None;self.page_width=None
    def list_page(self,business,status,day,page,page_size):
        self.calls.append((business,status,day,page))
        if self.fail_page==page:raise SourceError('列表暂不可用')
        rows=[r for r in self.rows if r['申请单状态']==status]
        width=self.page_width or page_size
        return ListPage(rows[(page-1)*width:page*width],len(rows))
    def component(self,kind,record):
        return Component({'申请单编号':record.application_no,'操作员_JSON':'[]'} if kind=='OPERATORS' else {'申请单编号':record.application_no,'经办人':'测试经办人'})
    def lookup(self,record):
        return Component({'申请单编号':record.application_no,'申请单状态':'已处理'})


def engine_for(tmp_path,rows):
    repo=BusinessRepository(tmp_path/'business.db');store=repo.store;epoch=store.acquire('test')
    source=FakeSource(rows);engine=SyncEngine(store,repo,source,epoch)
    return engine,store,repo,source


def application(status='受理中'):
    return {'申请单编号':'A','申请单类型':'新办','申请单状态':status,'申请时间':'2026-10-27 10:00:00','单位名称':'甲公司','统一社会信用代码':'C1','申请卡类型':'法人卡'}


def test_new_application_already_accepted_is_discovered_without_waiting_for_details(tmp_path):
    engine,store,repo,source=engine_for(tmp_path,[application()])
    engine.enqueue_partition('HOT','NEW','受理中','')
    assert engine.step()
    records,_=repo.read_snapshot()
    assert records[0].application_status=='受理中' and records[0].agent_name==''
    assert engine.step()  # Recheck first page before acknowledging coverage.
    with store.connect() as c:assert c.execute('SELECT last_success_at FROM sync_partitions').fetchone()[0]
    assert any(task['kind']=='DETAIL' for task in store.list_rows('sync_items',order='id')['items'])


def test_pagination_failure_does_not_advance_partition_and_recovery_replays(tmp_path):
    engine,store,repo,source=engine_for(tmp_path,[application(),{**application(),'申请单编号':'B'}])
    source.page_width=1
    engine.enqueue_partition('BASE','NEW','受理中','2026-10-27',priority=0)
    engine.step();source.fail_page=2;engine.step()
    with store.connect() as c:
        row=c.execute('SELECT * FROM sync_partitions').fetchone()
        assert not row['last_success_at'] and row['state']=='RETRY'
    store.recover(engine.epoch)
    with store.connect() as c:c.execute("UPDATE sync_items SET due_at='2000-01-01' WHERE kind='LIST'")
    source.fail_page=None
    for _ in range(3):
        engine.step()
        if source.calls[-1][-1]==1:break
    assert source.calls[-1][-1]==1


def test_disappeared_old_hot_application_gets_real_status_not_guessed(tmp_path):
    engine,store,repo,source=engine_for(tmp_path,[])
    repo.apply({**application('已提交'),'申请时间':'2026-01-01'},'NEW','LIST',engine.epoch,1)
    engine.enqueue_partition('HOT','NEW','已提交','')
    for _ in range(4):
        engine.step()
        with store.connect() as c:found=c.execute("SELECT COUNT(*) FROM sync_items WHERE kind='CHECK'").fetchone()[0]
        if found:break
    with store.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM sync_items WHERE kind='CHECK'").fetchone()[0]==1
        c.execute("UPDATE sync_items SET priority=-1 WHERE kind='CHECK'")
    for _ in range(3):
        engine.step()
        if repo.get_record('NEW','A').application_status=='已处理':break
    assert repo.read_snapshot()[0][0].application_status=='已处理'


def test_all_business_statuses_and_frontend_intervals_feed_the_schedule(tmp_path):
    engine,store,repo,source=engine_for(tmp_path,[])
    store.save_settings(SyncSettings(start_date=datetime.now(UTC).date(),hot_interval_seconds=120,recent_days=2))
    engine.seed_schedule()
    with store.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM sync_partitions WHERE kind='HOT'").fetchone()[0]==12
        assert c.execute("SELECT COUNT(*) FROM sync_partitions WHERE kind='BASE'").fetchone()[0]==36
    assert engine.interval('HOT')==120


def test_shorter_frequency_reschedules_existing_work_even_after_a_step(tmp_path):
    from datetime import timedelta
    from card_audit.data_sync.store import utcnow,iso
    engine,store,repo,source=engine_for(tmp_path,[])
    store.save_settings(SyncSettings(start_date=datetime.now(UTC).date(),hot_interval_seconds=3600))
    engine.seed_schedule()
    now=utcnow()
    with store.connect() as c:
        c.execute("UPDATE sync_items SET last_success_at=?,due_at=? WHERE task_key LIKE 'HOT:%'",(iso(now),iso(now+timedelta(hours=1))))
    store.save_settings(store.settings().model_copy(update={'hot_interval_seconds':15}))
    engine.step();engine.seed_schedule()
    with store.connect() as c:
        due=c.execute("SELECT due_at FROM sync_items WHERE task_key LIKE 'HOT:%' LIMIT 1").fetchone()[0]
    assert datetime.fromisoformat(due)<=now+timedelta(seconds=16)


def test_recovery_rechecks_old_pending_and_overlapping_days(tmp_path):
    from datetime import timedelta
    from card_audit.data_sync.store import iso,utcnow
    engine,store,repo,source=engine_for(tmp_path,[])
    store.save_settings(SyncSettings(start_date=datetime.now(UTC).date()-timedelta(days=5),resume_overlap_days=2))
    repo.apply({**application('已提交'),'申请时间':'2026-01-01'},'NEW','LIST',engine.epoch,1)
    engine.seed_schedule()
    with store.connect() as c:
        c.execute("UPDATE sync_items SET due_at=? WHERE kind='LIST'",(iso(utcnow()+timedelta(days=1)),))
    engine.recover_schedule()
    with store.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM sync_items WHERE kind='CHECK'").fetchone()[0]==1
        assert c.execute("SELECT COUNT(*) FROM sync_items WHERE kind='LIST' AND due_at<=?",(iso(),)).fetchone()[0]>0


def test_busy_hot_scan_still_allows_details_and_history_to_progress(tmp_path):
    from card_audit.data_sync.store import iso
    engine,store,repo,source=engine_for(tmp_path,[application()])
    repo.apply(application(),'NEW','LIST',engine.epoch,1)
    engine.enqueue_partition('HOT','NEW','受理中','')
    engine.enqueue_partition('BASE','NEW','受理中','2026-10-27')
    for _ in range(27):
        engine.step()
        with store.connect() as c:c.execute("UPDATE sync_items SET due_at=? WHERE task_key LIKE 'HOT:%'",(iso(),))
    with store.connect() as c:
        assert c.execute("SELECT last_success_at FROM sync_items WHERE kind='DETAIL'").fetchone()[0]
        assert c.execute("SELECT last_success_at FROM sync_partitions WHERE kind='BASE'").fetchone()[0]
