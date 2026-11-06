"""Synthetic cases exercise decision logic; no paid network calls."""
import json
from copy import deepcopy

import httpx
import pytest

from card_audit.enterprise_profiles import EnterpriseProfileStore
from card_audit.enterprise_risk import EnterpriseRiskService
from card_audit.providers.qcc import QccClient, ENDPOINTS
from test_new_rules import rec

CODE = '914201000000000001'


def response(data=None, *, paging=None):
    return {'Status': '200', 'Message': 'OK', 'Result': {
        'VerifyResult': int(bool(data)), 'Data': data}, 'Paging': paging}


def fixtures():
    return {'2001': response({'Name': '测试公司', 'CreditCode': CODE, 'Status': '存续',
        'Industry': {'IndustryCode': 'M', 'Industry': '科学研究和技术服务业',
                     'SubIndustryCode': '75', 'SubIndustry': '科技推广和应用服务业'}}),
        '739': response(), '740': response(), '741': response()}


def service(tmp_path, data=None, max_pages=100):
    data = data or fixtures()
    calls = []
    def handle(request):
        code = next(k for k, v in ENDPOINTS.items() if v[0] == request.url.path)
        page = int(request.url.params.get('pageIndex', '1'))
        calls.append((code, page))
        value = data[code]
        if isinstance(value, list): value = value[page - 1]
        return httpx.Response(200, json=value)
    client = QccClient('test-key', 'test-secret', transport=httpx.MockTransport(handle))
    store = EnterpriseProfileStore(tmp_path / 'enterprise.db')
    return EnterpriseRiskService(client, store, max_pages=max_pages), store, calls, data


def record():
    return rec(unified_social_credit_code=CODE)


def test_four_risks_and_only_unremoved_exceptions(tmp_path):
    data = fixtures()
    data['2001']['Result']['Data']['Status'] = '注销'
    active = {'AddReason': '未按规定公示年报', 'AddDate': '2025-01-01', 'DecisionOffice': '测试机关',
              'RomoveReason': '  ', 'RemoveDate': None, 'RemoveDecisionOffice': ''}
    data['739'] = response([active, {'AddReason': '已移出记录', 'RemoveDate': '2026-01-01'},
                            {'AddDate': '2025-01-01', 'RomoveReason': '履行义务'},
                            {'AddReason': '已移出记录', 'RemoveDecisionOffice': '机关'}])
    page = {'PageIndex': 1, 'PageSize': 20, 'TotalRecords': 1}
    data['740'] = response([{'Id': 'S1', 'Anno': '失信案号', 'ActionRemark': '拒不履行'}], paging=page)
    data['741'] = response([{'Id': 'Z1', 'Anno': '执行案号', 'Biaodi': '100.00'}], paging=page)
    svc, store, calls, _ = service(tmp_path, data)
    check = svc.check(record())
    evidence = check.raw
    assert evidence['hit'] and not evidence['incomplete']
    assert evidence['registration']['status'] == '注销'
    assert evidence['abnormal']['records'] == [active]
    assert evidence['dishonest']['records'][0]['Anno'] == '失信案号'
    assert evidence['enforcement']['records'][0]['Biaodi'] == '100.00'
    assert len(calls) == 4
    assert store.profiles()[CODE]['industry_name'] == '科学研究和技术服务业'
    assert '已移出记录' not in json.dumps(evidence, ensure_ascii=False)


@pytest.mark.parametrize('status,hit', [('注销', True), (' 注销（简易注销） ', True),
    ('注销(简易注销)', True), ('吊销，未注销', False), ('存续', False), ('注销申请中', False)])
def test_registration_status_match(tmp_path, status, hit):
    svc, _, _, data = service(tmp_path)
    data['2001']['Result']['Data']['Status'] = status
    result = svc.check(record()).raw
    assert result['hit'] is hit
    assert result['incomplete'] is False


def test_empty_risks_and_removed_only_are_not_hits(tmp_path):
    svc, _, _, data = service(tmp_path)
    data['739'] = response([{'AddReason': '已移出', 'RemoveDate': '2026-01-01'}])
    result = svc.check(record()).raw
    assert not result['hit'] and not result['incomplete']
    assert result['abnormal']['records'] == []


def test_full_pagination_and_refresh_updates_one_profile_preserves_snapshot(tmp_path):
    svc, store, calls, data = service(tmp_path)
    data['740'] = [response([{'Id': str(i), 'Anno': '测试案号'} for i in range(20)],
                           paging={'PageIndex': 1, 'PageSize': 20, 'TotalRecords': 21}),
                   response([{'Id': '20', 'Anno': '第二页'}],
                           paging={'PageIndex': 2, 'PageSize': 20, 'TotalRecords': 21})]
    first = svc.check(record()).raw
    assert len(first['dishonest']['records']) == 21 and not first['incomplete']
    data['2001']['Result']['Data']['Industry'] = {'IndustryCode': 'C', 'Industry': '制造业'}
    second = svc.check(record()).raw
    assert len(calls) == 10
    assert len(store.profiles()) == 1 and store.profiles()[CODE]['industry_name'] == '制造业'
    assert first['check_id'] != second['check_id']
    with store._connect() as c:
        saved = json.loads(c.execute('SELECT check_json FROM enterprise_check_runs WHERE check_id=?',
                                    (first['check_id'],)).fetchone()[0])
    assert saved['responses']['2001'][0]['data']['Industry']['Industry'] == '科学研究和技术服务业'


@pytest.mark.parametrize('mode', ['failure', 'missing_paging', 'bad_page', 'duplicate', 'limit'])
def test_partial_pages_preserve_hit_but_never_claim_complete(tmp_path, mode):
    svc, _, _, data = service(tmp_path, max_pages=1 if mode == 'limit' else 100)
    first = response([{'Id': str(i), 'Anno': '测试案件'} for i in range(20)],
                     paging={'PageIndex': 1, 'PageSize': 20, 'TotalRecords': 21})
    second = response([{'Id': '20', 'Anno': '尾页'}],
                      paging={'PageIndex': 2, 'PageSize': 20, 'TotalRecords': 21})
    if mode == 'failure': second = {'Status': '214', 'Message': '余额不足'}
    if mode == 'missing_paging': first['Paging'] = None
    if mode == 'bad_page': second['Paging']['PageIndex'] = 3
    if mode == 'duplicate': second['Result']['Data'] = deepcopy(first['Result']['Data'])
    data['740'] = [first, second]
    result = svc.check(record()).raw
    assert result['hit'] and result['incomplete']
    assert result['dishonest']['complete'] is False


@pytest.mark.parametrize('mode', ['failure', 'empty', 'identity', 'status', 'malformed_record'])
def test_missing_or_invalid_information_is_unverified(tmp_path, mode):
    svc, store, _, data = service(tmp_path)
    if mode == 'failure': data['2001'] = {'Status': '214', 'Message': '失败'}
    if mode == 'empty': data['2001'] = response()
    if mode == 'identity': data['2001']['Result']['Data']['CreditCode'] = 'OTHER'
    if mode == 'status': data['2001']['Result']['Data']['Status'] = ''
    if mode == 'malformed_record': data['739'] = response([{'unexpected': '内容'}])
    result = svc.check(record()).raw
    assert result['incomplete'] and not result['hit']
    if mode in {'failure', 'empty', 'identity'}: assert not store.profiles()[CODE]['industry_name']


def test_failure_does_not_erase_last_success_and_old_write_cannot_overwrite_new(tmp_path):
    svc, store, _, data = service(tmp_path)
    first = svc.check(record()).raw
    with store._connect() as c:
        old_run = json.loads(c.execute('SELECT check_json FROM enterprise_check_runs WHERE check_id=?',
                                      (first['check_id'],)).fetchone()[0])
    data['2001']['Result']['Data']['Industry'] = {'IndustryCode': 'C', 'Industry': '制造业'}
    svc.check(record())
    old_run['check_id'] = 'older-write-test'
    store.save(old_run, old_run['responses']['2001'][0]['data'])
    data['2001'] = {'Status': '214', 'Message': '失败'}
    svc.check(record())
    assert store.profiles()[CODE]['industry_name'] == '制造业'
    assert not store.profiles()[CODE]['last_attempt_complete']


def test_invalid_credit_code_never_calls_external_service(tmp_path):
    svc, _, calls, _ = service(tmp_path)
    for code in ['', 'ABC', '不合法代码']:
        result = svc.check(rec(unified_social_credit_code=code)).raw
        assert result['incomplete'] and not result['hit']
    assert not calls


def test_concurrent_same_company_audits_keep_one_profile_and_two_runs(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    svc, store, calls, _ = service(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:svc.check(record()),range(2)))
    assert len({r.raw['check_id'] for r in results})==2
    assert len(store.profiles())==1 and len(calls)==8
    with store._connect() as c:
        assert c.execute('SELECT COUNT(*) FROM enterprise_check_runs').fetchone()[0]==2


def test_successful_empty_industry_replaces_previous_category_and_keeps_full_raw(tmp_path):
    svc, store, _, data=service(tmp_path)
    svc.check(record())
    data['2001']['Result']['Data']['Industry']=None
    data['2001']['Result']['Data']['QccIndustry']={'NewUnknownField':'原样保留'}
    svc.check(record())
    assert store.profiles()[CODE]['industry_name']==''
    with store._connect() as c:
        profile=json.loads(c.execute('SELECT profile_json FROM enterprise_profiles WHERE credit_code=?',(CODE,)).fetchone()[0])
    assert profile['QccIndustry']['NewUnknownField']=='原样保留'
