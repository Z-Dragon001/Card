from datetime import date, datetime, UTC

from card_audit.data_sync.budget import planned_request_rate
from card_audit.data_sync.engine import SyncEngine
from card_audit.data_sync.models import Component, ListPage, SyncSettings
from card_audit.data_sync.repository import BusinessRepository
from card_audit.data_sync.store import SyncStore


class FakeSource:
    def __init__(self, rows=None):
        self.rows = rows or []

    def list_page(self, business, status, day, page, page_size):
        rows = [r for r in self.rows if r.get('申请单状态') == status]
        return ListPage(rows, len(rows))

    def component(self, kind, record):
        return Component({'申请单编号': record.application_no, '经办人': '测试'})

    def lookup(self, record):
        return Component({'申请单编号': record.application_no, '申请单状态': '已处理'})


def engine_for(tmp_path):
    repo = BusinessRepository(tmp_path / 'business.db')
    store = repo.store
    epoch = store.acquire('test')
    engine = SyncEngine(store, repo, FakeSource(), epoch)
    return engine, store, repo


def application(no='A', status='受理中', card_type='法人卡、操作员卡'):
    return {'申请单编号': no, '申请单类型': '新办', '申请单状态': status,
            '申请时间': '2026-10-27 10:00:00', '单位名称': '甲公司',
            '统一社会信用代码': 'C1', '申请卡类型': card_type}


def test_seed_does_not_revive_completed_partition(tmp_path):
    engine, store, _ = engine_for(tmp_path)
    store.save_settings(SyncSettings(start_date=date(2026, 10, 1), recent_days=1))
    engine.enqueue_partition('HOT', 'NEW', '受理中', '')
    engine.seed_schedule()
    with store.connect() as c:
        c.execute("UPDATE sync_items SET state='COMPLETE', due_at='2999-01-01T00:00:00+00:00' "
                  "WHERE task_key='HOT:NEW:受理中:'")
    engine.seed_schedule()
    with store.connect() as c:
        row = c.execute("SELECT state, due_at FROM sync_items WHERE task_key='HOT:NEW:受理中:'").fetchone()
    assert row['state'] == 'COMPLETE'
    assert row['due_at'].startswith('2999')


def test_terminal_recent_uses_terminal_interval(tmp_path):
    engine, store, _ = engine_for(tmp_path)
    store.save_settings(SyncSettings(start_date=date(2026, 10, 1), terminal_scan_interval_seconds=7200))
    engine.settings = store.settings()
    assert engine.interval('RECENT', '已处理') == 7200
    assert engine.interval('RECENT', '受理中') == engine.settings.recent_interval_seconds


def test_none_operator_state_does_not_enqueue_operators(tmp_path):
    _, _, repo = engine_for(tmp_path)
    epoch = repo.store.runtime()['epoch']
    repo.apply(application('N', card_type='法人卡'), 'NEW', 'LIST', epoch, 1)
    with repo.store.connect() as c:
        count = c.execute("SELECT COUNT(*) FROM sync_items WHERE kind='OPERATORS'").fetchone()[0]
    assert count == 0


def test_requested_operator_state_enqueues_operators(tmp_path):
    _, _, repo = engine_for(tmp_path)
    epoch = repo.store.runtime()['epoch']
    repo.apply(application('Y', card_type='操作员卡'), 'NEW', 'LIST', epoch, 1)
    with repo.store.connect() as c:
        count = c.execute("SELECT COUNT(*) FROM sync_items WHERE kind='OPERATORS'").fetchone()[0]
    assert count == 1


def test_terminal_finish_and_face_complete_once(tmp_path):
    engine, store, repo = engine_for(tmp_path)
    epoch = store.runtime()['epoch']
    repo.apply(application('T', status='已处理'), 'NEW', 'LIST', epoch, 1)
    for _ in range(12):
        engine.step()
    with store.connect() as c:
        rows = {row[0]: row[1] for row in c.execute(
            "SELECT kind, state FROM sync_items WHERE task_key IN ('FINISH:NEW:T','FACE:NEW:T')")}
    assert rows == {'FINISH': 'COMPLETE', 'FACE': 'COMPLETE'}


def test_metric_aggregates_by_minute_and_kind(tmp_path):
    _, store, _ = engine_for(tmp_path)
    store.record_metric('DETAIL', 120)
    store.record_metric('DETAIL', 80, error=True)
    store.record_metric('FACE', 5000)
    data = store.metrics(10)
    totals = {}
    for row in data['buckets']:
        totals[row['kind']] = (row['requests'], row['errors'], row['total_ms'])
    assert totals['DETAIL'] == (2, 1, 200)
    assert totals['FACE'] == (1, 0, 5000)


def test_budget_flags_default_schedule_as_over_capacity(tmp_path):
    _, store, _ = engine_for(tmp_path)
    settings = SyncSettings(start_date=date(2026, 10, 1))
    result = planned_request_rate(settings, total_records=1000, terminal_records=1000)
    assert result['capacity_per_minute'] == 14.12
    assert result['over_budget'] is True
    assert result['total_rate'] > result['capacity_per_minute']
