import json
import sqlite3
from datetime import UTC,datetime,timedelta
from uuid import uuid4

import pytest

from card_audit.models import AuditResult, BusinessType
from card_audit.store import AuditStore
from test_workflows import client_for


def test_origin_sequences_versions_and_latest_completed_are_independent(tmp_path):
    with client_for(tmp_path,count=1) as client:
        first=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        job=client.post('/api/audits/batch',json={'application_nos':['N1']}).json()
        batch=client.get(f"/api/audit-jobs/{job['job_id']}").json()['audits'][0]
        last=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        assert first['origin_sequence']==1
        assert batch['origin_sequence']==1
        assert last['origin_sequence']==2
        store=client.app.state.store
        singles,total=store.search_audits(origin='SINGLE')
        assert total==1 and singles[0]['audit_id']==last['audit_id']
        assert singles[0]['audit_count']==2 and singles[0]['audit_number']==2
        assert len(store.list_audit_versions('N1',origin='SINGLE'))==2
        assert len(store.list_audit_versions('N1',origin='BATCH'))==1
        assert store.current_audits()[0].audit_id==last['audit_id']
        failed=AuditResult.model_validate(last).model_copy(update={
            'audit_id':str(uuid4()),'created_at':AuditResult.model_validate(last).created_at+timedelta(seconds=1),
            'execution_status':'FAILED'})
        store.save_audit(failed)
        assert store.current_audits()[0].audit_id==last['audit_id']
        with pytest.raises((sqlite3.IntegrityError,ValueError)):
            store.save_audit(AuditResult.model_validate(first))
        assert store.get_audit(first['audit_id']).origin_sequence==1


def test_legacy_migration_recovers_origin_without_changing_snapshots_or_decisions(tmp_path):
    with client_for(tmp_path,count=1) as client:
        first=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        job=client.post('/api/audits/batch',json={'application_nos':['N1']}).json()
        data=client.get(f"/api/audit-jobs/{job['job_id']}").json()
        second=data['audits'][0]
    second.pop('origin',None);second.pop('job_id',None)
    path=tmp_path/'legacy.db'
    originals={r['audit_id']:json.dumps(r,ensure_ascii=False) for r in [first,second]}
    with sqlite3.connect(path) as c:
        c.executescript('''
            CREATE TABLE audit_results(audit_id TEXT PRIMARY KEY,application_no TEXT NOT NULL,
                business_type TEXT DEFAULT 'NEW',company_name TEXT DEFAULT '',application_status TEXT DEFAULT '',
                application_time TEXT,source_version TEXT NOT NULL,risk_level TEXT NOT NULL,
                created_at TEXT NOT NULL,result_json TEXT NOT NULL);
            CREATE TABLE batch_jobs(job_id TEXT PRIMARY KEY,status TEXT NOT NULL,created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,job_json TEXT NOT NULL);
            CREATE TABLE human_decisions(id INTEGER PRIMARY KEY AUTOINCREMENT,audit_id TEXT NOT NULL,
                decision TEXT NOT NULL,comment TEXT NOT NULL,reviewer TEXT NOT NULL,created_at TEXT NOT NULL,
                FOREIGN KEY(audit_id) REFERENCES audit_results(audit_id));
        ''')
        for r in [first,second]:
            c.execute('INSERT INTO audit_results VALUES(?,?,?,?,?,?,?,?,?,?)',(
                r['audit_id'],r['application_no'],r['business_type'],r['company_name'],r['application_status'],
                r['application_time'],r['source_version'],r['risk_level'],r['created_at'],originals[r['audit_id']]))
        j=data['job']
        c.execute('INSERT INTO batch_jobs VALUES(?,?,?,?,?)',(
            j['job_id'],j['status'],j['created_at'],j['updated_at'],json.dumps(j)))
        c.execute('INSERT INTO human_decisions(audit_id,decision,comment,reviewer,created_at) VALUES(?,?,?,?,?)',
            (first['audit_id'],'进一步核查','保留意见','审核人员',first['created_at']))
    for _ in range(2):
        store=AuditStore(path)
        migrated=store.get_audit(second['audit_id'])
        assert migrated.origin=='BATCH' and migrated.job_id==j['job_id']
        assert migrated.origin_sequence==1
        assert store.get_audit(first['audit_id']).origin=='SINGLE'
        assert len(store.get_decisions(first['audit_id']))==1
        with sqlite3.connect(path) as c:
            assert dict(c.execute('SELECT audit_id,result_json FROM audit_results'))==originals
            assert c.execute('SELECT count(*) FROM application_current_audits').fetchone()[0]==1


def test_source_and_batch_relationship_is_required(tmp_path):
    with client_for(tmp_path,count=1) as client:
        result=AuditResult.model_validate(client.post('/api/audits/single',json={'application_no':'N1'}).json())
        invalid=result.model_copy(update={'audit_id':str(uuid4()),'origin':'BATCH','job_id':''})
        with pytest.raises(ValueError,match='批量'):
            client.app.state.store.save_audit(invalid)


def test_review_dates_use_china_calendar_day(tmp_path):
    with client_for(tmp_path,count=1) as client:
        result=AuditResult.model_validate(client.post('/api/audits/single',json={'application_no':'N1'}).json())
        store=client.app.state.store
        for number,hour in [('BEFORE',15),('AFTER',16)]:
            store.save_audit(result.model_copy(update={'audit_id':str(uuid4()),'application_no':number,
                'created_at':datetime(2026,9,1,hour,30,tzinfo=UTC)}))
        items,total=store.search_audits(origin='SINGLE',date_from='2026-09-02',date_to='2026-09-02')
        assert total==1 and items[0]['application_no']=='AFTER'
        items,total=store.search_audits(origin='SINGLE',reviewed_from='2026-09-02',reviewed_to='2026-09-02')
        assert total==1 and items[0]['application_no']=='AFTER'


def test_legacy_missing_search_columns_are_backfilled_from_immutable_result(tmp_path):
    with client_for(tmp_path,count=1) as client:
        original=client.post('/api/audits/single',json={'application_no':'N1'}).json()
    original.update(business_type='CANCEL',application_no='C1',company_name='旧库注销公司')
    raw=json.dumps(original,ensure_ascii=False)
    path=tmp_path/'minimal-legacy.db'
    with sqlite3.connect(path) as c:
        c.execute('''CREATE TABLE audit_results(audit_id TEXT PRIMARY KEY,application_no TEXT NOT NULL,
            source_version TEXT NOT NULL,risk_level TEXT NOT NULL,created_at TEXT NOT NULL,result_json TEXT NOT NULL)''')
        c.execute('INSERT INTO audit_results VALUES(?,?,?,?,?,?)',(original['audit_id'],'C1',original['source_version'],
            original['risk_level'],original['created_at'],raw))
    store=AuditStore(path)
    assert store.search_audits(business_type=BusinessType.CANCEL,origin='SINGLE')[1]==1
    assert store.search_audits(business_type=BusinessType.NEW,origin='SINGLE')[1]==0
    assert store.search_audits(query='旧库注销公司',origin='SINGLE')[1]==1
    assert len(store.list_audit_versions('C1',BusinessType.CANCEL,'SINGLE'))==1
    with sqlite3.connect(path) as c:
        assert c.execute('SELECT result_json FROM audit_results').fetchone()[0]==raw
