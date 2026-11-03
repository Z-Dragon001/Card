from test_workflows import client_for


def test_manual_clear_is_scoped_to_the_rules_used_by_each_audit(tmp_path):
    with client_for(tmp_path) as client:
        client.app.state.risk_store.upsert('USER',{'subject':'测试经办人','identifier':'P1234567'})
        first=client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False}).json()
        assert first['risk_level']=='HIGH'
        assert client.post('/api/audits/'+first['audit_id']+'/decision',json={'decision':'无异常'}).status_code==200
        same=client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False}).json()
        assert same['risk_level']=='NONE' and same['human_review']['active']
        assert client.patch('/api/rules/N-A01',json={'threshold':{'low':2,'medium':3,'high':4}}).status_code==200
        old=client.get('/api/audits/'+first['audit_id']).json()['result']
        assert old['risk_level']=='NONE' and old['human_review']['active']
        latest=client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False}).json()
        assert latest['risk_level']=='HIGH' and latest['computed_risk_level']=='HIGH'
        assert not latest['human_review'].get('active')
        job=client.post('/api/audits/batch',json={'application_nos':['N1'],'include_llm_summary':False}).json()['job_id']
        rows=client.get('/api/batch-history',params={'job_id':job,'risk_level':'HIGH'}).json()
        assert rows['total']==1
        assert client.post('/api/audits/'+latest['audit_id']+'/decision',json={'decision':'无异常','reviewer':'第二次复核'}).status_code==200
        assert client.get('/api/audits/'+latest['audit_id']).json()['result']['risk_level']=='NONE'
        prior=client.get('/api/audits/'+first['audit_id']).json()['result']
        assert prior['risk_level']=='NONE' and prior['human_review']['basis_audit_id']==first['audit_id']
        assert client.post('/api/audits/'+latest['audit_id']+'/decision',json={'decision':'撤销人工结论'}).status_code==200
        assert client.get('/api/audits/'+latest['audit_id']).json()['result']['risk_level']=='HIGH'
        assert client.get('/api/audits/'+first['audit_id']).json()['result']['risk_level']=='NONE'


def test_manual_clear_survives_new_audits_and_drives_filters_and_analytics(tmp_path):
    with client_for(tmp_path) as client:
        client.app.state.risk_store.upsert('USER',{'subject':'测试经办人','identifier':'P1234567'})
        first=client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False}).json()
        assert first['risk_level']=='HIGH'
        cleared=client.post('/api/audits/'+first['audit_id']+'/decision',json={'decision':'无异常','comment':'已核对资料','reviewer':'测试员'})
        assert cleared.status_code==200
        detail=client.get('/api/audits/'+first['audit_id']).json()['result']
        assert detail['risk_level']=='NONE' and detail['computed_risk_level']=='HIGH'
        assert detail['human_review']['active']
        second=client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False}).json()
        assert second['risk_level']=='NONE' and second['computed_risk_level']=='HIGH'
        job=client.post('/api/audits/batch',json={'application_nos':['N1'],'include_llm_summary':False}).json()['job_id']
        rows=client.get('/api/batch-history',params={'job_id':job,'risk_level':'NONE'}).json()
        assert rows['total']==1
        assert client.get('/api/batch-history',params={'job_id':job,'risk_level':'HIGH'}).json()['total']==0
        assert client.get('/api/analytics').json()['overview'][0]['high_risk']==0
        overview=client.get('/api/analytics').json()['overview'][0]
        assert overview['computed_high_risk']==1 and overview['human_reviewed']==1
        raw=client.app.state.store.get_audit(first['audit_id'],effective=False)
        assert raw.risk_level=='HIGH'
        rerun_raw=client.app.state.store.get_audit(second['audit_id'],effective=False)
        assert rerun_raw.generation_human_review['active']


def test_threshold_settings_validate_persist_and_do_not_mutate_old_results(tmp_path):
    with client_for(tmp_path) as client:
        old=client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False}).json()
        assert client.patch('/api/rules/N-A01',json={'threshold':{'low':3,'medium':2,'high':10}}).status_code==422
        result=client.patch('/api/rules/N-A01',json={'threshold':{'low':2,'medium':3,'high':4}})
        assert result.status_code==200
        assert result.json()['threshold']=={'low':2,'medium':3,'high':4}
        new=client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False}).json()
        assert next(r for r in new['rule_results'] if r['rule_id']=='N-A01')['risk_level']=='MEDIUM_HIGH'
        assert old['rule_set_version']!=new['rule_set_version']


def test_latest_version_selected_before_effective_risk_filters_and_distribution(tmp_path):
    with client_for(tmp_path) as client:
        client.app.state.risk_store.upsert('USER',{'subject':'经办人','identifier':'P1234567'})
        job1=client.post('/api/audits/batch',json={'application_nos':['N1'],'include_llm_summary':False}).json()['job_id']
        client.patch('/api/risk-lists/USER/settings',json={'enabled':False})
        job2=client.post('/api/audits/batch',json={'application_nos':['N1'],'include_llm_summary':False}).json()['job_id']
        assert client.get('/api/batch-history',params={'risk_level':'HIGH'}).json()['total']==0
        assert client.get('/api/batch-history',params={'job_id':job1,'risk_level':'HIGH'}).json()['total']==1
        filtered=client.get('/api/batch-history',params={'risk_level':'HIGH'}).json()
        assert filtered['distribution']['LOW']==1 and sum(filtered['distribution'].values())==1
        assert client.get('/api/batch-history',params={'stage':'COMPANY','finding_risk':'HIGH'}).json()['total']==0
        assert client.get('/api/batch-history',params={'stage':'AGENT','finding_risk':'HIGH','job_id':job1}).json()['total']==1


def test_human_review_new_facts_revocation_and_policy_freeze(tmp_path):
    from card_audit.models import BatchAuditRequest, SingleAuditRequest
    with client_for(tmp_path) as client:
        service=client.app.state.audit_service
        first=service.audit_single(SingleAuditRequest(application_no='N1',include_llm_summary=False))
        client.post('/api/audits/'+first.audit_id+'/decision',json={'decision':'无异常'})
        job=service.create_batch(BatchAuditRequest(application_nos=['N1'],include_llm_summary=False))
        client.patch('/api/rules/N-A01',json={'threshold':{'low':2,'medium':3,'high':4}})
        client.app.state.risk_store.upsert('USER',{'subject':'新增黑名单','identifier':'P1234567'})
        service.run_batch(job.job_id,BatchAuditRequest(application_nos=['N1'],include_llm_summary=False))
        frozen=client.get('/api/audit-jobs/'+job.job_id).json()['audits'][0]
        assert frozen['computed_risk_level']=='LOW' and frozen['risk_level']=='NONE'
        new=service.audit_single(SingleAuditRequest(application_no='N1',include_llm_summary=False))
        assert new.risk_level=='HIGH' and new.computed_risk_level=='HIGH'
        assert not new.human_review.get('active')
        assert client.get('/api/batch-history',params={'manual_status':'ACTIVE'}).json()['total']==1
        client.post('/api/audits/'+new.audit_id+'/decision',json={'decision':'撤销人工结论','comment':'需重新认定'})
        assert client.get('/api/audits/'+new.audit_id).json()['result']['risk_level']=='HIGH'


def test_new_blacklist_fact_is_visible_before_reauditing_and_export_keeps_raw_level(tmp_path):
    from io import BytesIO
    from openpyxl import load_workbook
    with client_for(tmp_path) as client:
        job=client.post('/api/audits/batch',json={'application_nos':['N1'],'include_llm_summary':False}).json()['job_id']
        audit=client.get('/api/audit-jobs/'+job).json()['audits'][0]
        client.post('/api/audits/'+audit['audit_id']+'/decision',json={'decision':'无异常'})
        client.app.state.risk_store.upsert('USER',{'subject':'新增名单','identifier':'P1234567'})
        detail=client.get('/api/audits/'+audit['audit_id']).json()
        assert detail['result']['risk_level']=='NONE' and detail['result']['human_review']['new_facts']
        assert detail['review_state']['needs_reaudit'] is False
        data=client.get('/api/batch-history',params={'manual_status':'NEW_FACTS'}).json()
        assert data['total']==1
        book=load_workbook(BytesIO(client.get('/api/batch-history/export',params={'risk_level':'NONE'}).content))
        headers=list(next(book.active.values));row=list(book.active.values)[1]
        assert row[headers.index('规则初判等级')]=='低风险'
        assert row[headers.index('人工复核状态')]=='已人工复核'
        assert '规则命中明细' in book.sheetnames


def test_bulk_human_clear_is_atomic_and_scoped_to_explicit_applications(tmp_path):
    with client_for(tmp_path) as client:
        job=client.post('/api/audits/batch',json={'include_llm_summary':False}).json()['job_id']
        audits=client.get('/api/audit-jobs/'+job).json()['audits']
        ids=[a['audit_id'] for a in audits[:2]]
        assert client.post('/api/reviews/bulk',json={'audit_ids':ids+['missing'],'decision':'无异常'}).status_code==404
        assert client.get('/api/batch-history',params={'manual_status':'ACTIVE'}).json()['total']==0
        result=client.post('/api/reviews/bulk',json={'audit_ids':ids,'decision':'无异常','comment':'逐单核对通过'})
        assert result.status_code==200 and result.json()['updated']==2
        assert client.get('/api/batch-history',params={'risk_level':'NONE'}).json()['total']==2
        assert client.get('/api/batch-history',params={'risk_level':'LOW'}).json()['total']==1


def test_old_job_does_not_reopen_facts_already_acknowledged_by_new_human_review(tmp_path):
    from card_audit.review_outcomes import flag_current_facts
    from card_audit.models import SingleAuditRequest
    with client_for(tmp_path) as client:
        audit=client.app.state.audit_service.audit_single(SingleAuditRequest(application_no='N1'))
        client.app.state.store.save_decision(audit.audit_id,'无异常','','测试员')
        effective=client.app.state.store.get_audit(audit.audit_id)
        current=client.app.state.data_source.get_application('N1')
        # Viewing an older raw snapshot must not reopen a fact acknowledged on current material.
        effective.human_review['new_facts']=True
        flag_current_facts(effective,current,client.app.state.audit_service.rule_engine.policy_snapshot())
        assert effective.human_review['new_facts'] is False


def test_legacy_unknown_and_sorting_and_multiple_risk_filters(tmp_path):
    from card_audit.review_outcomes import dimensions
    from card_audit.models import RiskLevel
    with client_for(tmp_path) as client:
        job=client.post('/api/audits/batch',json={'include_llm_summary':False}).json()['job_id']
        audits=client.get('/api/audit-jobs/'+job).json()['audits']
        ids={a['application_no']:a['audit_id'] for a in audits}
        client.post('/api/audits/'+ids['N1']+'/decision',json={'decision':'高风险'})
        client.post('/api/audits/'+ids['N2']+'/decision',json={'decision':'无异常'})
        response=client.get('/api/batch-history',params={'risk_levels':'HIGH,NONE','sort':'attention'}).json()
        assert response['total']==2
        assert [r['application_no'] for r in response['items']]==['N1','N2']
        assert client.get('/api/batch-history',params={'conclusion_source':'HUMAN'}).json()['total']==2
        assert client.get('/api/batch-history',params={'blacklist_status':'NOT_HIT'}).json()['total']==3
        old=client.app.state.store.get_audit(ids['N3'],effective=False)
        old.stage_results=[];old.risk_level=RiskLevel.NONE
        data=dimensions(old)
        assert data['verification_status']=='HISTORY_UNKNOWN' and data['query_bucket']=='UNKNOWN'


def test_all_history_routes_resolve_current_facts_after_a_new_material_review(tmp_path):
    from test_spider_source import write_spider
    with client_for(tmp_path,count=1) as client:
        job=client.post('/api/audits/batch',json={'include_llm_summary':False}).json()['job_id']
        write_spider(tmp_path/'spider'/'新办_已处理_20260901.xlsx',[{
            '申请单编号':'N1','统一社会信用代码':'914201000000000001','单位名称':'公司1',
            '申请卡类型':'法人卡','申请时间':'2026-09-01 10:00:00','经办人身份证':'P1234567',
            '经办人电话':'13800000009','法人身份证号码':'E1234567','法人电话':'13900000000',
            '企业地址':'湖北省武汉市洪山区测试路1号','企业地址（含省市区）':'湖北省 武汉市 洪山区 测试路1号'}])
        assert client.post('/api/data-source/refresh').status_code==200
        audit=client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False}).json()
        client.post('/api/audits/'+audit['audit_id']+'/decision',json={'decision':'无异常'})
        versions=client.get('/api/audits/by-application/N1',params={'origin':'BATCH'}).json()['items']
        job_audits=client.get('/api/audit-jobs/'+job).json()['audits']
        recent=client.get('/api/audits').json()['items']
        for row in [*versions,*job_audits,*recent]:
            assert row['risk_level']=='NONE' and not row['human_review']['new_facts']
