from datetime import date, datetime, timedelta, UTC

import pytest
from pydantic import ValidationError

from card_audit.data_sync.models import SyncSettings
from card_audit.data_sync.store import SyncStore, LeaseLost


def test_settings_defaults_validation_and_persistence(tmp_path):
    store=SyncStore(tmp_path/'business.db')
    settings=store.settings()
    assert settings.start_date is None
    assert (settings.hot_interval_seconds,settings.warm_interval_seconds,settings.recent_interval_seconds)==(60,300,900)
    assert settings.recent_days==3 and settings.history_interval_seconds==86400
    assert settings.business_types==['NEW','REPLACE','CANCEL','CHANGE']
    with pytest.raises(ValidationError):SyncSettings(hot_interval_seconds=0)
    with pytest.raises(ValidationError):SyncSettings(start_date=date.today()+timedelta(days=1))
    store.save_settings(settings.model_copy(update={'hot_interval_seconds':90}))
    assert SyncStore(store.db_path).settings().hot_interval_seconds==90


def test_single_worker_lease_and_old_epoch_is_fenced(tmp_path):
    store=SyncStore(tmp_path/'business.db')
    epoch=store.acquire('first',now=datetime(2026,10,28,tzinfo=UTC))
    with pytest.raises(ValueError,match='运行'):store.acquire('second',now=datetime(2026,10,28,tzinfo=UTC))
    next_epoch=store.acquire('second',now=datetime(2026,10,28,tzinfo=UTC)+timedelta(minutes=2))
    assert next_epoch>epoch
    with pytest.raises(LeaseLost):store.heartbeat(epoch)
    store.request_stop()
    assert not store.runtime()['desired_running']


def test_interrupted_items_replay_from_first_page_and_logs_are_redacted(tmp_path):
    store=SyncStore(tmp_path/'business.db');epoch=store.acquire('first')
    store.enqueue('test','LIST',{'business_type':'NEW','status':'已提交','day':'2026-10-28'},10)
    task=store.claim(epoch)
    store.update_task(task['id'],{'page':9,'seen':['A']},epoch)
    store.recover(epoch)
    replay=store.claim(epoch)
    assert replay['payload'].get('page',1)==1
    assert replay['payload'].get('seen',[])==[]
    store.log('ERROR','证件 110101199001010011 电话 13800000001 cookie=secret',epoch=epoch)
    message=store.logs()['items'][0]['message']
    assert '110101199001010011' not in message and '13800000001' not in message and 'secret' not in message
