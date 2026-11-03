from card_audit.models import SingleAuditRequest
from test_workflows import client_for


def test_live_partial_data_and_history_cannot_be_described_as_clear(tmp_path):
    with client_for(tmp_path,count=1) as client:
        source=client.app.state.data_source;store=client.app.state.sync_manager.store
        epoch=store.acquire('test')
        source.repository.apply({'申请单编号':'LIVE','申请单类型':'新办','申请单状态':'已提交','申请时间':'2026-10-28',
            '单位名称':'新申请','统一社会信用代码':'C9','申请卡类型':'法人卡'},'NEW','LIST',epoch,1)
        result=client.post('/api/audits/single',json={'application_no':'LIVE','include_llm_summary':False})
        assert result.status_code==200
        audit=result.json()
        assert audit['risk_level']=='UNKNOWN'
        assert {'SYNC-DETAIL','SYNC-HISTORY'}<={r['rule_id'] for r in audit['rule_results']}
        assert audit['reference_version']
        assert audit['sync_context']['live_enabled']


def test_metadata_poll_does_not_change_fingerprint_and_reference_changes_are_visible(tmp_path):
    from card_audit.review_state import application_fingerprint
    with client_for(tmp_path,count=1) as client:
        source=client.app.state.data_source
        old=source.get_application('N1').model_dump(mode='json')
        new={**old,'sync_metadata':{'last_seen_at':'later','quality':{'DETAIL':'COMPLETE'}}}
        assert application_fingerprint(old)==application_fingerprint(new)
        first=client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False}).json()
        store=client.app.state.sync_manager.store;epoch=store.acquire('test')
        source.repository.apply({'申请单编号':'OTHER','申请单类型':'新办','申请单状态':'制卡中',
            '单位名称':'关联资料新增公司','统一社会信用代码':'C2'},'NEW','LIST',epoch,1)
        detail=client.get('/api/audits/'+first['audit_id']).json()
        assert detail['review_state']['status']=='REFERENCE_CHANGED'
