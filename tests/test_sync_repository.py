import json

import pytest

from card_audit.data_sync.repository import BusinessRepository
from card_audit.data_sync.store import SyncStore, LeaseLost
from card_audit.data_sources.spider import SpiderApplicationDataSource
from card_audit.models import BusinessType


def setup_repo(tmp_path):
    path=tmp_path/'business.db';directory=tmp_path/'excel';directory.mkdir()
    source=SpiderApplicationDataSource(directory,path)
    store=SyncStore(path);epoch=store.acquire('test')
    return BusinessRepository(path),store,epoch,source


def fields(status='已提交'):
    return {'申请单编号':'A','申请单类型':'新办','申请单状态':status,'申请时间':'2026-10-27 12:00:00',
            '统一社会信用代码':'C1','单位名称':'甲公司','申请卡类型':'法人卡、操作员卡'}


def test_list_upsert_status_rollback_and_readers_observe_changes(tmp_path):
    repo,store,epoch,source=setup_repo(tmp_path)
    repo.apply(fields(),'NEW','LIST',epoch,1)
    assert source.get_application('A').application_status=='已提交'
    repo.apply(fields('受理中'),'NEW','LIST',epoch,2)
    repo.apply(fields('已提交'),'NEW','LIST',epoch,3)
    repo.apply(fields('受理中'),'NEW','LIST',epoch,2)
    assert source.get_application('A').application_status=='已提交'
    with store.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM applications').fetchone()[0]==1
        assert c.execute('SELECT COUNT(*) FROM application_status_history').fetchone()[0]==3
        assert c.execute("SELECT COUNT(*) FROM sync_items WHERE kind='DETAIL'").fetchone()[0]==1


def test_failed_components_do_not_clear_success_and_explicit_empty_does(tmp_path):
    repo,store,epoch,source=setup_repo(tmp_path)
    repo.apply(fields(),'NEW','LIST',epoch,1)
    repo.apply({'申请单编号':'A','经办人':'甲','经办人身份证':'P123','企业地址':'甲路'},'NEW','DETAIL',epoch,2)
    operators=[{'姓名':'乙','证件号码':'P456','电话':'13800000000'}]
    repo.apply({'申请单编号':'A','操作员_JSON':json.dumps(operators),'操作员数量':1},'NEW','OPERATORS',epoch,3)
    repo.apply({'申请单编号':'A','经办人':'','企业地址':''},'NEW','DETAIL',epoch,4,quality='ERROR')
    assert source.get_application('A').agent_name=='甲'
    assert source.get_application('A').operators[0].name=='乙'
    repo.apply({'申请单编号':'A','操作员_JSON':'[]','操作员数量':0},'NEW','OPERATORS',epoch,5)
    assert source.get_application('A').operators==[]
    with pytest.raises(LeaseLost):repo.apply(fields(),'NEW','LIST',epoch-1,6)


def test_excel_refresh_cannot_remove_or_replace_live_records(tmp_path):
    from test_spider_source import write_spider
    repo,store,epoch,source=setup_repo(tmp_path)
    repo.apply(fields('受理中'),'NEW','LIST',epoch,1)
    write_spider(source.directory/'新办_已处理_20261027.xlsx',[fields('已处理')])
    source.refresh(force=True)
    assert source.get_application('A').application_status=='受理中'
    assert source.info().record_count==1


def test_new_values_and_queue_are_atomic(tmp_path):
    repo,store,epoch,source=setup_repo(tmp_path)
    with pytest.raises(RuntimeError):
        with store.connect() as c:
            repo.apply(fields(),'NEW','LIST',epoch,1,connection=c)
            raise RuntimeError('power loss')
    with store.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM applications').fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM sync_items').fetchone()[0]==0


def test_import_refresh_preserves_existing_rows_and_unchanged_revision(tmp_path):
    from test_spider_source import write_spider
    directory=tmp_path/'excel';directory.mkdir();path=directory/'新办_已处理_20261027.xlsx'
    write_spider(path,[fields('已处理')])
    source=SpiderApplicationDataSource(directory,tmp_path/'business.db');source.refresh()
    before=source.repository.read_snapshot()[1]['reference_revision']
    with source.repository.store.connect() as c:original=c.execute('SELECT record_json FROM applications').fetchone()[0]
    source.refresh(force=True)
    with source.repository.store.connect() as c:assert c.execute('SELECT record_json FROM applications').fetchone()[0]==original
    assert source.repository.read_snapshot()[1]['reference_revision']==before
    path.unlink();source.refresh(force=True)
    assert source.get_application('A').company_name=='甲公司'
