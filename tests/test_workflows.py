from pathlib import Path
from fastapi.testclient import TestClient
from card_audit.config import Settings
from card_audit.main import create_app
from test_spider_source import write_spider

ROOT=Path(__file__).resolve().parents[1]


def client_for(tmp_path,count=3):
    directory=tmp_path/'spider';directory.mkdir()
    write_spider(directory/'新办_已处理_20260901.xlsx',[
        {'申请单编号':f'N{i}','统一社会信用代码':f'91420100000000000{i}','单位名称':f'公司{i}',
         '申请卡类型':'法人卡','申请时间':'2026-09-01 10:00:00','经办人身份证':'P1234567',
         '经办人电话':f'1380000000{i}','法人身份证号码':'E1234567','法人电话':'13900000000',
         '企业地址':'湖北省武汉市洪山区测试路1号','企业地址（含省市区）':'湖北省 武汉市 洪山区 测试路1号'} for i in range(1,count+1)])
    return TestClient(create_app(Settings(_env_file=None,data_source_type='spider',spider_data_dir=directory,
        spider_db_path=tmp_path/'business.db',system_db_path=tmp_path/'audit.db',
        enterprise_cache_db_path=tmp_path/'enterprise.db',rule_config_path=ROOT/'config/rules.json',
        llm_provider='disabled',enterprise_provider='disabled')))


def test_rules_changes_and_repeated_audits_persist_with_count(tmp_path):
    with client_for(tmp_path) as client:
        first=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        assert first['audit_count']==1
        assert first['risk_level']=='LOW'
        assert [s['stage'] for s in first['stage_results']]==['AGENT','COMPANY','OPERATOR']
        assert first['stage_results'][2]['applicable'] is False
        assert all(r['rule_id'].startswith(('N-A','B-A')) for r in first['stage_results'][0]['rule_results'])
        changed=client.patch('/api/rules/N-A01',json={'threshold':{'low':3,'medium':6,'high':12}})
        assert changed.status_code==200
        again=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        assert again['audit_count']==2
        assert next(r for r in again['rule_results'] if r['rule_id']=='N-A01')['risk_level']=='LOW'
        history=client.get('/api/audits/history/search').json()
        assert history['total']==1
        assert history['items'][0]['audit_count']==2
        assert client.get('/api/audits/by-application/N1').json()['total']==2


def test_filtered_batch_shared_audits_and_risk_export(tmp_path):
    with client_for(tmp_path) as client:
        response=client.post('/api/audits/batch',json={'business_type':'NEW','application_status':'已处理',
            'date_from':'2026-09-01','date_to':'2026-09-01','include_llm_summary':False})
        assert response.status_code==202
        job_id=response.json()['job_id']
        job=client.get(f'/api/audit-jobs/{job_id}').json()
        assert job['job']['completed']==3
        assert all(a['origin']=='BATCH' and a['job_id']==job_id for a in job['audits'])
        risks=client.get('/api/batch-risks',params={'date_from':'2026-09-01','date_to':'2026-09-01'}).json()
        assert risks['total']==3
        assert client.get('/api/batch-risks',params={'date_from':'2026-10-01'}).json()['total']==0
        exported=client.get('/api/batch-risks/export',params={'job_id':job_id})
        assert exported.status_code==200
        from io import BytesIO
        from openpyxl import load_workbook
        book=load_workbook(BytesIO(exported.content))
        assert book.active.max_row==4
        assert any('意见' in str(v) for v in next(book.active.values))


def test_batch_job_history_paginates_without_losing_older_batches(tmp_path):
    from datetime import UTC, datetime, timedelta
    from card_audit.models import BatchJob
    with client_for(tmp_path) as client:
        store=client.app.state.store
        for i in range(5):
            timestamp=datetime(2026,9,1,tzinfo=UTC)+timedelta(minutes=i)
            store.save_batch(BatchJob(job_id=f'job-{i}',status='COMPLETED',total=1,
                created_at=timestamp,updated_at=timestamp))
        first=client.get('/api/audit-jobs',params={'limit':2,'page':1}).json()
        third=client.get('/api/audit-jobs',params={'limit':2,'page':3}).json()
        assert first['total']==5 and first['page']==1
        assert [job['job_id'] for job in first['items']]==['job-4','job-3']
        assert third['total']==5 and [job['job_id'] for job in third['items']]==['job-0']


def test_batch_history_includes_clear_results_and_keeps_each_job_snapshot(tmp_path):
    with client_for(tmp_path,count=2) as client:
        for rule_id in ['N-C01','N-C02','N-C04','N-C07','N-C08']:
            assert client.patch('/api/rules/'+rule_id,json={'enabled':False}).status_code==200
        payload={'business_type':'NEW','include_llm_summary':False}
        first_job=client.post('/api/audits/batch',json=payload).json()['job_id']
        response=client.get('/api/batch-history',params={'job_id':first_job})
        assert response.status_code==200
        first=response.json()
        assert first['total']==2
        assert {row['risk_level'] for row in first['items']}=={'NONE'}
        first_ids={row['audit_id'] for row in first['items']}
        assert client.get('/api/batch-history',params={'job_id':first_job,'risk_only':True}).json()['total']==0

        client.patch('/api/rules/N-C04',json={'enabled':True})
        second_job=client.post('/api/audits/batch',json=payload).json()['job_id']
        client.post('/api/audits/single',json={'application_no':'N1','include_llm_summary':False})
        latest=client.get('/api/batch-history').json()
        assert latest['total']==2
        assert {row['job_id'] for row in latest['items']}=={second_job}
        assert {row['risk_level'] for row in latest['items']}=={'LOW'}
        assert {row['audit_number'] for row in latest['items']}=={2}
        old=client.get('/api/batch-history',params={'job_id':first_job}).json()
        assert {row['audit_id'] for row in old['items']}==first_ids
        assert {row['risk_level'] for row in old['items']}=={'NONE'}
        assert {row['audit_number'] for row in old['items']}=={1}
        assert client.get('/api/batch-history',params={'risk_level':'NONE'}).json()['total']==0
        assert client.get('/api/batch-history',params={'job_id':first_job,'risk_level':'NONE'}).json()['total']==2
        assert client.get('/api/batch-history',params={'query':'N1'}).json()['total']==1
        page=client.get('/api/batch-history',params={'page_size':1,'page':2}).json()
        assert page['total']==2 and len(page['items'])==1
        assert client.get('/api/batch-history',params={'date_from':'2026-10-01'}).json()['total']==0
        assert client.get('/api/batch-history',params={'date_from':'2026-10-01','date_to':'2026-09-01'}).status_code==422

        from io import BytesIO
        from openpyxl import load_workbook
        exported=client.get('/api/batch-history/export',params={'job_id':first_job,'risk_level':'NONE'})
        assert exported.status_code==200
        book=load_workbook(BytesIO(exported.content))
        assert book.active.max_row==3
        assert book.active.title=='历史批量审核'
        headers=list(next(book.active.values))
        values=list(book.active.values)[1:]
        assert all(row[headers.index('审核方式')]=='历史批量审核' for row in values)
        assert all(str(row[headers.index('审核时间')]).endswith('+08:00') for row in values)
        risks=client.get('/api/batch-risks',params={'job_id':first_job}).json()
        assert risks['total']==0


def test_history_and_versions_are_separated_by_execution_origin(tmp_path):
    with client_for(tmp_path,count=2) as client:
        single=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        job=client.post('/api/audits/batch',json={'application_nos':['N1','N2']}).json()
        singles=client.get('/api/audits/history/search').json()
        assert singles['total']==1
        assert singles['items'][0]['audit_id']==single['audit_id']
        batches=client.get('/api/batch-history').json()
        assert batches['total']==2
        assert all(r['origin']=='BATCH' for r in batches['items'])
        assert client.get('/api/audits/by-application/N1').json()['total']==1
        assert client.get('/api/audits/by-application/N1',params={'origin':'BATCH'}).json()['total']==1
        assert client.get('/api/audits/history/search',params={'origin':'BATCH'}).json()['total']==2
        assert client.get('/api/audits/history/search',params={'origin':'OTHER'}).status_code==422


def test_blacklist_gate_rule_and_overall_disabled(tmp_path):
    with client_for(tmp_path) as client:
        add=client.post('/api/risk-lists/USER',json={'subject':'测试经办','identifier':'P1234567','reason':'核查'})
        assert add.status_code==200
        audit=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        assert audit['stage_results'][0]['rule_results'][0]['rule_id']=='B-A01'
        assert audit['stage_results'][0]['rule_results'][0]['status']=='HIT'
        assert client.patch('/api/rules/B-A01',json={'threshold':{'low':3,'medium':6,'high':12}}).status_code==422
        client.patch('/api/risk-lists/USER/settings',json={'enabled':False})
        audit=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        assert audit['stage_results'][0]['rule_results'][0]['status']=='NOT_HIT'


def test_disabled_entire_stage_is_overall_unverified(tmp_path):
    with client_for(tmp_path,count=1) as client:
        for rule_id in ['B-A01','N-A01','N-A02','N-A03']:
            assert client.patch('/api/rules/'+rule_id,json={'enabled':False}).status_code==200
        result=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        assert result['stage_results'][0]['risk_level']=='UNKNOWN'
        assert result['risk_level']=='UNKNOWN'
        assert result['summary']['missing_checks']


def test_editing_duplicate_blacklist_key_returns_validation_error(tmp_path):
    with client_for(tmp_path) as client:
        first=client.post('/api/risk-lists/USER',json={'subject':'甲','identifier':'P1234567'}).json()
        client.post('/api/risk-lists/USER',json={'subject':'乙','identifier':'P7654321'})
        response=client.patch(f"/api/risk-lists/USER/entries/{first['id']}",json={'identifier':'P7654321'})
        assert response.status_code==422


def test_blacklist_csv_upload_validates_whole_file_and_merges_duplicates(tmp_path):
    with client_for(tmp_path) as client:
        content='主体,识别号,纳入原因,启用\n甲,P1234567,第一次,\n甲,P1234567,第二次,启用\n'.encode('utf-8-sig')
        response=client.post('/api/risk-lists/USER/import',files={'file':('名单.csv',content,'text/csv')})
        assert response.status_code==200
        assert response.json()['total']==1
        assert client.get('/api/risk-lists/USER').json()['items'][0]['reason']=='第二次'
        invalid='主体,识别号\n乙,P7654321\n丙,\n'.encode('utf-8-sig')
        response=client.post('/api/risk-lists/USER/import',files={'file':('名单.csv',invalid,'text/csv')})
        assert response.status_code==422
        assert client.get('/api/risk-lists/USER').json()['total']==1
