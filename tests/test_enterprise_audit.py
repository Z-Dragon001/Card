import httpx

from card_audit.providers.qcc import ENDPOINTS
from test_enterprise_risk import fixtures, response
from test_workflows import client_for


def attach_qcc(client, *, hit=False):
    data = fixtures()
    data['2001']['Result']['Data']['Status'] = '注销' if hit else '存续'
    calls = []
    def handler(request):
        code = next(k for k, v in ENDPOINTS.items() if v[0] == request.url.path)
        calls.append(code)
        return httpx.Response(200, json=data[code])
    qcc = client.app.state.qcc_client
    qcc._api_key, qcc._secret_key = 'test-key', 'test-secret'
    qcc.transport = httpx.MockTransport(handler)
    return data, calls


def audit(client, **options):
    r = client.post('/api/audits/single', json={'application_no': 'N1', 'include_llm_summary': False, **options})
    assert r.status_code == 200, r.text
    return r.json()


def enterprise_rule(result):
    return next(r for r in result['rule_results'] if r['rule_id'] == 'N-C08')


def test_audit_high_risk_rule_details_and_local_industry(tmp_path):
    with client_for(tmp_path) as client:
        _, calls = attach_qcc(client, hit=True)
        result = audit(client)
        rule = enterprise_rule(result)
        assert rule['status'] == 'HIT' and rule['risk_level'] == 'HIGH'
        assert rule['source'] == 'QICHACHA'
        assert rule['evidence'][0]['registration']['status'] == '注销'
        assert 'N-C08' in result['stage_results'][1]['hit_rule_ids']
        assert len(calls) == 4
        stats = client.get('/api/analytics', params={'date_from': '2026-09-01', 'date_to': '2026-09-30'}).json()
        assert stats['industries'][0]['applications'] == 1
        assert stats['industry_coverage']['unknown_applications'] == 2
        assert len(calls) == 4, 'Analytics must never fetch QCC'
        client.post('/api/analytics/report', json={'date_from': '2026-09-01', 'date_to': '2026-09-30'})
        assert len(calls) == 4, 'Report generation must never fetch QCC'


def test_skipped_or_disabled_rule_never_queries_and_missing_is_pending(tmp_path):
    with client_for(tmp_path) as client:
        _, calls = attach_qcc(client)
        skipped = audit(client, include_enterprise_check=False)
        assert enterprise_rule(skipped)['status'] == 'NOT_EVALUATED'
        assert skipped['verification_status'] == 'PENDING' and not calls
        assert client.patch('/api/rules/N-C08', json={'enabled': False}).status_code == 200
        result = audit(client)
        assert not any(r['rule_id'] == 'N-C08' for r in result['rule_results']) and not calls


def test_partial_failure_high_risk_remains_unverified(tmp_path):
    with client_for(tmp_path) as client:
        data, _ = attach_qcc(client, hit=True)
        data['740'] = {'Status': '214', 'Message': '核验未完成'}
        result = audit(client)
        assert result['risk_level'] == 'HIGH'
        assert result['verification_status'] == 'PENDING'
        assert 'N-C08' in result['stage_results'][1]['missing_rule_ids']
        from io import BytesIO
        from openpyxl import load_workbook
        from card_audit.exports import export_audits
        book=load_workbook(BytesIO(export_audits([client.app.state.store.get_audit(result['audit_id'])])))
        rows=list(book['规则命中明细'].values)
        row=next(r for r in rows[1:] if r[3]=='N-C08')
        assert row[10]=='是', 'Export must preserve partial QCC verification'


def test_history_evidence_immutable_and_new_risk_flags_human_decision(tmp_path):
    with client_for(tmp_path) as client:
        data, _ = attach_qcc(client)
        first = audit(client)
        r = client.post('/api/audits/' + first['audit_id'] + '/decision', json={
            'decision': '无异常', 'reviewer': '测试审核员'})
        assert r.status_code == 200, r.text
        data['740'] = response([{'Id': 'new-risk', 'Anno': '测试新增案件', 'ActionRemark': '未履行'}],
            paging={'PageIndex': 1, 'PageSize': 20, 'TotalRecords': 1})
        second = audit(client)
        assert second['computed_risk_level'] == 'HIGH'
        assert second['risk_level'] == 'NONE' and second['human_review']['new_facts']
        old = client.app.state.store.get_audit(first['audit_id'])
        assert not next(r for r in old.rule_results if r.rule_id == 'N-C08').evidence[0]['hit']
        # Read-side freshness must not discard the new external facts flag.
        current = client.get('/api/audits/history/search').json()['items'][0]
        assert current['human_review']['new_facts']


def test_batch_and_single_use_same_enterprise_rule(tmp_path):
    with client_for(tmp_path, count=1) as client:
        _, calls = attach_qcc(client, hit=True)
        response_ = client.post('/api/audits/batch', json={'application_nos': ['N1'], 'include_llm_summary': False})
        job = client.get('/api/audit-jobs/' + response_.json()['job_id']).json()
        assert job['job']['failed'] == 0
        assert enterprise_rule(job['audits'][0])['status'] == 'HIT'
        assert len(calls) == 4
