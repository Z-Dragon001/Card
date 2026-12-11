"""The risk analytics through the real application: crawler files -> business database -> facts -> HTTP.
Qichacha is always a local mock; no test can make a paid call."""
import io
import time
from datetime import date, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from card_audit.config import Settings
from card_audit.main import create_app
from card_audit.providers.qcc import ENDPOINTS
from test_enterprise_risk import response
from test_spider_source import write_spider
from test_workflows import ROOT, client_for

TODAY = date(2026, 12, 7)
BASE = '/api/risk-analytics'


def login(client):
    assert client.post('/api/auth/login', json={'username': 'root', 'password': '123456'}).status_code == 200


def row(no, code, when, **extra):
    return {'申请单编号': no, '统一社会信用代码': code, '单位名称': '公司' + code, '申请卡类型': '法人卡', '申请时间': datetime.fromisoformat(when), **extra}


def risk_client(tmp_path):
    d = tmp_path / 'spider'
    d.mkdir()
    write_spider(d / '新办_已处理_20261001.xlsx', [
        row('N-A', 'COMPA', '2026-03-01 10:00'), row('N-B0', 'COMPB', '2026-01-15 10:00'), row('N-B', 'COMPB', '2026-03-01 10:00'),
        row('N-C', 'COMPC', '2026-03-01 10:00'), row('N-D', 'COMPD', '2026-03-01 10:00'), row('N-E', 'COMPE', '2026-03-01 10:00'),
        row('N-F', 'COMPF', '2026-11-01 10:00'), row('N-G', 'COMPG', '2026-03-01 10:00'), row('N-H', 'COMPH', '2026-03-01 10:00'),
        row('N-I', 'COMPI', '2026-03-01 10:00'), row('N-J', 'COMPJ', '2025-06-01 10:00'),
        row('N-M', 'COMPM', '2026-03-01 10:00', 法人卡号='NEWCARD1')], extra_headers=('法人卡号',))
    write_spider(d / '新办_制卡中_20261001.xlsx', [row('N-K', 'COMPK', '2026-03-01 10:00')])
    write_spider(d / '新办_受理中_20261001.xlsx', [row('N-L', 'COMPL', '2026-03-01 10:00')])
    write_spider(d / '注销_已处理_20261001.xlsx', [
        row('K-A', 'COMPA', '2026-04-22 10:00', 注销卡时间=datetime(2026, 4, 20)), row('K-C', 'COMPC', '2026-04-22 10:00', 注销卡时间=datetime(2026, 4, 20)),
        row('K-D', 'COMPD', '2026-10-02 10:00', 注销卡时间=datetime(2026, 9, 30)),
        row('K-M', 'COMPM', '2026-04-02 10:00', 注销卡时间=datetime(2026, 4, 1), 法人卡号='OLDCARD9')], extra_headers=('注销卡时间', '法人卡号'))
    write_spider(d / '注销_受理中_20261001.xlsx', [row('K-X', 'COMPE', '2026-04-02 10:00', 注销卡时间=datetime(2026, 4, 1))], extra_headers=('注销卡时间',))
    client = TestClient(create_app(Settings(_env_file=None, data_source_type='spider', spider_data_dir=d, spider_db_path=tmp_path / 'business.db',
        system_db_path=tmp_path / 'audit.db', enterprise_cache_db_path=tmp_path / 'enterprise.db', rule_config_path=ROOT / 'config/rules.json',
        llm_provider='disabled', enterprise_provider='disabled')))
    return client


def put_profile(client, code, status, cancel_at=None, fetched='2026-12-01T03:00:00+00:00'):
    check = dict(check_id='c-' + code, credit_code=code, started_at=fetched, finished_at=fetched, complete=True)
    profile = dict(Name='公司' + code, CreditCode=code, Status=status, RevokeInfo={'CancelDate': cancel_at} if cancel_at else {})
    client.app.state.enterprise_profiles.save(check, profile)


def profiles(client):
    put_profile(client, 'COMPB', '注销', '2026-05-02')
    put_profile(client, 'COMPC', '注销', '2026-05-02 00:00:00')
    put_profile(client, 'COMPE', '存续（在营、开业、在册）')
    put_profile(client, 'COMPH', '注销')
    put_profile(client, 'COMPI', '注销', '2026-02-10')
    put_profile(client, 'COMPM', '存续（在营、开业、在册）')


class Env:
    def __init__(self, client):
        self.client = client

    def get(self, path, **params):
        r = self.client.get(BASE + path, params=params)
        assert r.status_code == 200, r.text
        return r.json()


def ready(tmp_path):
    client = risk_client(tmp_path)
    client.__enter__()
    login(client)
    profiles(client)
    client.app.state.risk_analytics.today = lambda: TODAY
    return client


@pytest.fixture
def env(tmp_path):
    client = ready(tmp_path)
    yield Env(client)
    client.__exit__(None, None, None)


def states(env, **params):
    items = env.get('/flash/companies', since='2026-01-01', page_size=200, **params)['items']
    return {i['credit_code']: i for i in items}


# ---------------------------------------------------------------- flash
def test_every_company_lands_in_the_expected_state(env):
    got = states(env)
    expect = dict(COMPA='FLASH', COMPB='FLASH', COMPC='FLASH', COMPD='LATE', COMPE='NORMAL', COMPF='OBSERVING', COMPG='UNVERIFIED',
                  COMPH='UNVERIFIED', COMPI='ANOMALY', COMPK='UNVERIFIED', COMPM='NORMAL')
    assert {k: v['state'] for k, v in got.items()} == expect, 'COMPJ is before the start date, COMPL was never processed'
    assert got['COMPA']['gap_days'] == 50 and got['COMPA']['sources'] == ['CANCEL_ORDER']
    assert got['COMPB']['gap_days'] == 62 and got['COMPB']['sources'] == ['QCC'], 'the latest of the two applications starts the clock'
    assert got['COMPC']['sources'] == ['CANCEL_ORDER', 'QCC'] and got['COMPC']['gap_days'] == 50
    assert got['COMPD']['gap_days'] == 213
    assert got['COMPG']['unverified_reason'] == 'NOT_CHECKED' and got['COMPH']['unverified_reason'] == 'CANCEL_DATE_MISSING'
    assert got['COMPK']['state'] == 'UNVERIFIED', '制卡中 counts as a card application for the start time'
    assert got['COMPM']['cancel_order'] is None, 'its only cancel order is for another card'


def test_summary_trend_and_distribution(env):
    s = env.get('/flash/summary', since='2026-01-01')
    assert s['scope_companies'] == 11 and s['counts'] == dict(flash=3, late=1, normal=2, observing=1, unverified=3, anomaly=1)
    assert s['decidable'] == 6 and s['flash_rate'] == 0.5
    assert s['flash_sources'] == dict(cancel_order_only=1, qcc_only=1, both=1)
    assert s['coverage']['qcc_checked'] == 6 and s['coverage']['with_cancel_order'] == 3 and s['coverage']['rate_reliable'] is False
    by_cancel = {r['month']: r['flash'] for r in env.get('/flash/trend', basis='cancel', since='2026-01-01')['items']}
    assert by_cancel['2026-04'] == 2 and by_cancel['2026-05'] == 1 and sum(by_cancel.values()) == 3
    by_start = {r['month']: r for r in env.get('/flash/trend', basis='start', since='2026-01-01')['items']}
    assert by_start['2026-03']['flash'] == 3 and by_start['2026-11']['observing'] == 1
    d = env.get('/flash/distribution', since='2026-01-01')
    assert d['bin_width'] == 30 and d['bins'][1]['count'] == 2 and d['bins'][2]['count'] == 1 and d['bins'][7]['count'] == 1
    assert [b['is_flash'] for b in d['bins'][:7]] == [True] * 6 + [False]


def test_threshold_and_start_date_are_parameters(env):
    assert env.get('/flash/summary', since='2026-01-01', threshold_days=30)['counts']['flash'] == 0
    assert env.get('/flash/summary', since='2026-01-01', threshold_days=55)['counts']['flash'] == 2
    assert env.get('/flash/summary', since='2026-06-01')['scope_companies'] == 1, 'only COMPF started after June'
    assert env.get('/flash/summary')['params']['since'] == '2025-12-07', 'default: the last twelve months'


def test_settings_change_the_judgement_and_persist(env):
    r = env.client.put(BASE + '/settings', json={'flash_threshold_days': 55, 'flash_since': '2026-01-01', 'cancel_match_mode': 'COMPANY'})
    assert r.status_code == 200 and r.json()['flash_threshold_days'] == 55
    assert env.get('/settings')['cancel_match_mode'] == 'COMPANY'
    s = env.get('/flash/summary')
    assert s['params'] == dict(since='2026-01-01', threshold_days=55, today='2026-12-07')
    assert s['counts']['flash'] == 3, 'COMPM now counts because its cancel order matches at company level'
    env.client.put(BASE + '/settings', json={'cancel_match_mode': 'AUTO', 'cancel_statuses': ['已处理', '受理中']})
    assert states(env, threshold_days=55)['COMPE']['state'] == 'FLASH', '受理中 cancel orders count once the setting allows them'
    for bad in ({'flash_threshold_days': 0}, {'flash_since': 'x'}, {'nope': 1}, {'cancel_match_mode': 'Z'}):
        assert env.client.put(BASE + '/settings', json=bad).status_code == 422


def test_filters_sorting_and_paging(env):
    flash_only = env.get('/flash/companies', since='2026-01-01', state='FLASH')
    assert flash_only['total'] == 3 and [i['gap_days'] for i in flash_only['items']] == [50, 50, 62]
    assert env.get('/flash/companies', since='2026-01-01', source='BOTH')['total'] == 1
    assert env.get('/flash/companies', since='2026-01-01', source='QCC')['total'] == 1
    assert env.get('/flash/companies', since='2026-01-01', q='compd')['total'] == 1
    assert env.get('/flash/companies', since='2026-01-01', q='公司COMPB')['total'] == 1
    first, second = (env.get('/flash/companies', since='2026-01-01', page=p, page_size=6) for p in (1, 2))
    assert first['total'] == 11 and len(first['items']) == 6 and len(second['items']) == 5
    assert {i['credit_code'] for i in first['items']}.isdisjoint({i['credit_code'] for i in second['items']})
    for bad in ({'state': 'X'}, {'source': 'X'}, {'threshold_days': 0}, {'threshold_days': 721}, {'since': 'nope'}, {'page_size': 500}, {'sort': 'x'}):
        assert env.client.get(BASE + '/flash/companies', params=bad).status_code == 422, bad


def test_company_detail_shows_how_the_decision_was_made(env):
    c = env.get('/flash/companies/compc', since='2026-01-01')
    assert c['company']['state'] == 'FLASH' and c['threshold_days'] == 180 and c['first_apply_at'] == '2026-03-01'
    lines = {x['source']: x for x in c['calculation']}
    assert lines['CANCEL_ORDER']['gap_days'] == 50 and lines['CANCEL_ORDER']['within_threshold'] and lines['CANCEL_ORDER']['used']
    assert lines['QCC']['gap_days'] == 62 and lines['QCC']['within_threshold']
    m = env.get('/flash/companies/COMPM', since='2026-01-01')
    ignored = next(x for x in m['calculation'] if x['source'] == 'CANCEL_ORDER')
    assert not ignored['used'] and '卡号' in ignored['ignored_reason']
    i = env.get('/flash/companies/COMPI', since='2026-01-01')
    assert i['company']['state'] == 'ANOMALY' and any('早于' in (x['ignored_reason'] or '') for x in i['calculation'])
    assert env.get('/flash/companies/COMPG', since='2026-01-01')['reason_text'] == '无注销单，企查查未核验，无法判定'
    assert env.client.get(BASE + '/flash/companies/COMPJ', params={'since': '2026-01-01'}).status_code == 404
    assert env.client.get(BASE + '/flash/companies/NOPE').status_code == 404


def test_export_has_the_same_rows_and_readable_headers(env):
    r = env.client.get(BASE + '/flash/companies/export', params={'since': '2026-01-01', 'state': 'FLASH'})
    assert r.status_code == 200 and r.headers['content-type'].startswith('application/vnd.openxmlformats')
    sheet = load_workbook(io.BytesIO(r.content)).active
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0][:3] == ('企业名称', '统一社会信用代码', '最新新办申请日期') and len(rows) == 4
    assert {r[1] for r in rows[1:]} == {'COMPA', 'COMPB', 'COMPC'}
    assert [r[10] for r in rows[1:]] == [50, 50, 62] and '注销单、企查查' in {r[11] for r in rows[1:]}


def test_login_is_required_everywhere(env):
    env.client.cookies.clear()
    for path in ('/overview', '/status', '/settings', '/flash/summary', '/three-anomaly/summary', '/enrichment/jobs'):
        assert env.client.get(BASE + path).status_code == 401, path
    assert env.client.post(BASE + '/refresh').status_code == 401
    assert env.client.post(BASE + '/enrichment/jobs', json={'max_calls': 1}).status_code == 401


# ---------------------------------------------------------------- freshness
def test_tables_follow_the_source_but_not_on_every_single_change(env):
    svc = env.client.app.state.risk_analytics
    assert env.get('/flash/summary', since='2026-01-01')['scope_companies'] == 11
    write_spider(env.client.app.state.settings.spider_data_dir / '新办_已处理_20261101.xlsx', [row('N-Z', 'COMPZ', '2026-04-01 10:00')])
    env.client.app.state.data_source.refresh(force=True)
    svc.min_rebuild_seconds = 3600
    assert env.get('/flash/summary', since='2026-01-01')['scope_companies'] == 11, 'throttled: a burst of source changes does not rebuild each time'
    svc.min_rebuild_seconds = 0
    assert env.get('/flash/summary', since='2026-01-01')['scope_companies'] == 12
    stale = [t for t in env.get('/status')['tables'] if t['stale']]
    assert stale == []


def test_new_company_facts_appear_without_a_source_change(env):
    assert states(env)['COMPG']['state'] == 'UNVERIFIED'
    put_profile(env.client, 'COMPG', '存续（在营、开业、在册）')
    assert states(env)['COMPG']['state'] == 'NORMAL'


def test_status_and_manual_rebuild(env):
    st = env.get('/status')
    assert {t['name'] for t in st['tables']} == {'company_card_timeline', 'company_cancellations', 'application_daily_counts', 'enterprise_status_facts'}
    assert st['counts'] == dict(companies=12, cancel_orders=5, qcc_known=6, qcc_cancelled=4, qcc_cancel_date_missing=1, three_anomaly_applications=0)
    done = env.client.post(BASE + '/refresh').json()
    assert done['rebuilt']['company_card_timeline'] == 12 and done['rebuilt']['company_cancellations'] == 5


def test_overview_has_one_row_per_business_and_both_new_indicators(env):
    o = env.get('/overview')
    assert [b['business_type'] for b in o['by_business']] == ['NEW', 'REPLACE', 'CANCEL', 'CHANGE']
    assert {'high_risk', 'computed_high_risk', 'human_reviewed', 'redetermine', 'human_downgraded_from_high', 'reaudit_breakdown'} <= set(o['by_business'][0])
    assert o['flash']['flash'] >= 0 and 'rate_reliable' in o['flash'] and o['three']['companies'] == 0 and o['totals']['applications'] > 0


# ---------------------------------------------------------------- three anomaly
def attach_qcc(client, plan):
    """plan: {credit code: {'739': [...], '740': [...], '741': [...]}}. Every other company is clean."""
    calls = []

    def handler(request):
        code = next(k for k, v in ENDPOINTS.items() if v[0] == request.url.path)
        key = request.url.params.get('searchKey')
        calls.append((code, key))
        if code == '2001':
            return httpx.Response(200, json=response({'Name': '测试', 'CreditCode': key, 'Status': '存续'}))
        records = plan.get(key, {}).get(code) or []
        paging = {'PageIndex': 1, 'PageSize': 20, 'TotalRecords': len(records)} if code != '739' else None
        return httpx.Response(200, json=response(records, paging=paging))
    qcc = client.app.state.qcc_client
    qcc._api_key, qcc._secret_key = 'test-key', 'test-secret'
    qcc.transport = httpx.MockTransport(handler)
    return calls


def audit(client, no, **opts):
    r = client.post('/api/audits/single', json={'application_no': no, 'include_llm_summary': False, **opts})
    assert r.status_code == 200, r.text
    return r.json()


ABN = {'AddReason': '未按规定公示年度报告', 'AddDate': '2026-01-10', 'DecisionOffice': '市监局'}
SHI = {'Id': 'S1', 'Anno': '(2026)执1号', 'Liandate': '2026-02-01', 'ActionRemark': '违反财产报告制度'}
ZHI = [{'Id': 'Z1', 'Anno': '(2026)执2号', 'Liandate': '2026-03-01', 'Biaodi': '100.00'}, {'Id': 'Z2', 'Anno': '(2026)执3号', 'Liandate': '2026-03-02', 'Biaodi': '200.00'}]


@pytest.fixture
def three(tmp_path):
    with client_for(tmp_path, count=5) as client:
        login(client)
        codes = {i: f'91420100000000000{i}' for i in range(1, 6)}
        plan = {codes[1]: {'739': [ABN], '741': ZHI}, codes[2]: {'740': [SHI]}}
        calls = attach_qcc(client, plan)
        audit(client, 'N1'); audit(client, 'N2'); audit(client, 'N3'); audit(client, 'N4', include_enterprise_check=False)
        yield Env(client), codes, plan, calls


def test_three_anomaly_summary_counts_types_overlap_and_coverage(three):
    env, codes, *_ = three
    s = env.get('/three-anomaly/summary', date_from='2026-09-01', date_to='2026-09-30')
    assert s['total_applications'] == 5 and s['verified'] == 3 and s['unverified'] == 2 and s['coverage_rate'] == 0.6
    assert s['three_anomaly_applications'] == 2 and s['three_anomaly_companies'] == 2
    assert s['by_type'] == dict(abnormal=1, dishonest=1, enforcement=1) and s['multi_type'] == 1
    assert s['overlap'] == dict(only_abnormal=0, only_dishonest=1, only_enforcement=0, two=1, three=0)
    assert env.get('/three-anomaly/summary', date_from='2026-10-01', date_to='2026-10-31')['verified'] == 0
    assert env.client.get(BASE + '/three-anomaly/summary', params={'date_from': '2026-10-01', 'date_to': '2026-09-01'}).status_code == 422


def test_listing_by_type_search_and_mode(three):
    env, codes, *_ = three
    q = dict(date_from='2026-09-01', date_to='2026-09-30')
    assert env.get('/three-anomaly/applications', **q)['total'] == 2
    only = env.get('/three-anomaly/applications', types='enforcement', **q)
    assert [i['application_no'] for i in only['items']] == ['N1'] and only['items'][0]['counts'] == dict(abnormal=1, dishonest=0, enforcement=2)
    assert only['items'][0]['types'] == ['abnormal', 'enforcement'], 'the row still shows every type it hit'
    assert env.get('/three-anomaly/applications', types='abnormal,dishonest', **q)['total'] == 2
    assert env.get('/three-anomaly/applications', q='N2', **q)['total'] == 1
    assert env.client.get(BASE + '/three-anomaly/applications', params={'types': 'bogus'}).status_code == 422
    with env.client.app.state.risk_analytics.connect() as c:            # a second application of the same company
        c.execute("INSERT INTO three_anomaly_facts SELECT business_type,'N1-LATER',credit_code,company_name,'2026-09-20T10:00:00',audit_id,check_id,checked_at,"
                  'abnormal_hit,abnormal_count,abnormal_complete,dishonest_hit,dishonest_count,dishonest_complete,enforcement_hit,enforcement_count,'
                  'enforcement_complete,is_three_anomaly,verified,updated_at FROM three_anomaly_facts WHERE application_no=\'N1\'')
    assert env.get('/three-anomaly/applications', mode='app', **q)['total'] == 3
    by_company = env.get('/three-anomaly/applications', mode='company', **q)
    assert by_company['total'] == 2 and by_company['items'][0]['application_no'] == 'N1-LATER' and by_company['items'][0]['app_count'] == 2


def test_trend_by_month_and_type(three):
    env, *_ = three
    items = {r['month']: r for r in env.get('/three-anomaly/trend', date_from='2026-08-01', date_to='2026-10-31')['items']}
    assert list(items) == ['2026-08', '2026-09', '2026-10']
    assert items['2026-09'] == dict(month='2026-09', applications=2, abnormal=1, dishonest=1, enforcement=1) and items['2026-08']['applications'] == 0


def test_detail_returns_the_records_found_at_audit_time(three):
    env, codes, *_ = three
    d = env.get('/three-anomaly/applications/N1')
    assert d['sections']['abnormal']['records'][0]['AddReason'] == '未按规定公示年度报告' and d['sections']['abnormal']['count'] == 1
    assert [r['Anno'] for r in d['sections']['enforcement']['records']] == ['(2026)执2号', '(2026)执3号']
    assert d['sections']['dishonest']['hit'] is False and d['audit_id'] and d['credit_code'] == codes[1]
    assert env.client.get(BASE + '/three-anomaly/applications/N4').status_code == 404, 'no usable check, no fact'
    assert env.client.get(BASE + '/three-anomaly/applications/NOPE').status_code == 404


def test_a_later_audit_without_a_check_never_erases_a_real_check(three):
    env, codes, plan, calls = three
    before = env.get('/three-anomaly/applications/N1')
    audit(env.client, 'N1', include_enterprise_check=False)
    again = env.get('/three-anomaly/applications/N1')
    assert again['audit_id'] == before['audit_id'] and again['checked_at'] == before['checked_at']
    assert env.get('/three-anomaly/summary', date_from='2026-09-01', date_to='2026-09-30')['three_anomaly_applications'] == 2


def test_a_newer_real_check_replaces_the_older_one(three):
    env, codes, plan, calls = three
    plan[codes[1]].clear()                                   # the company has since cleaned up its records
    audit(env.client, 'N1')
    s = env.get('/three-anomaly/summary', date_from='2026-09-01', date_to='2026-09-30')
    assert s['three_anomaly_applications'] == 1 and s['verified'] == 3
    plan[codes[1]]['740'] = [SHI]
    audit(env.client, 'N1')
    assert env.get('/three-anomaly/summary', date_from='2026-09-01', date_to='2026-09-30')['by_type']['dishonest'] == 2


def test_registration_cancellation_alone_is_not_a_three_anomaly(tmp_path):
    with client_for(tmp_path, count=1) as client:
        login(client)
        plan = {}
        attach_qcc(client, plan)
        calls = client.app.state.qcc_client.transport

        def cancelled(request):
            code = next(k for k, v in ENDPOINTS.items() if v[0] == request.url.path)
            key = request.url.params.get('searchKey')
            data = response({'Name': '测试', 'CreditCode': key, 'Status': '注销'}) if code == '2001' else response()
            return httpx.Response(200, json=data)
        client.app.state.qcc_client.transport = httpx.MockTransport(cancelled)
        result = audit(client, 'N1')
        assert next(r for r in result['rule_results'] if r['rule_id'] == 'N-C08')['status'] == 'HIT', 'the audit rule does flag it'
        s = Env(client).get('/three-anomaly/summary', date_from='2026-09-01', date_to='2026-09-30')
        assert s['verified'] == 1 and s['three_anomaly_applications'] == 0


def test_three_anomaly_export(three):
    env, *_ = three
    r = env.client.get(BASE + '/three-anomaly/applications/export', params={'date_from': '2026-09-01', 'date_to': '2026-09-30'})
    rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
    assert rows[0][0] == '申请单号' and {r[0] for r in rows[1:]} == {'N1', 'N2'}
    assert next(r for r in rows[1:] if r[0] == 'N1')[4] == '经营异常、被执行核查'


# ---------------------------------------------------------------- paid look-ups
def qcc_status_mock(client, plan, configured=True):
    calls = []

    def handler(request):
        key = request.url.params.get('searchKey')
        calls.append((next(k for k, v in ENDPOINTS.items() if v[0] == request.url.path), key))
        status, cancel = plan.get(key, ('存续（在营、开业、在册）', None))
        return httpx.Response(200, json=response({'Name': '测试', 'CreditCode': key, 'Status': status, 'RevokeInfo': {'CancelDate': cancel} if cancel else {}}))
    qcc = client.app.state.qcc_client
    if configured:
        qcc._api_key, qcc._secret_key = 'test-key', 'test-secret'
    qcc.transport = httpx.MockTransport(handler)
    return calls


def wait_for(env, job_id, done=('COMPLETED', 'FAILED', 'CANCELLED', 'INTERRUPTED')):
    for _ in range(100):
        job = env.get(f'/enrichment/jobs/{job_id}')
        if job['status'] in done:
            return job
        time.sleep(0.05)
    raise AssertionError('job did not finish')


def test_estimate_lists_only_companies_that_cannot_be_judged_yet(env):
    qcc_status_mock(env.client, {})
    e = env.client.post(BASE + '/enrichment/estimate', json={'since': '2026-01-01'}).json()
    assert e['companies'] == 2 and e['estimated_calls'] == 2 and e['calls_per_company'] == 1 and e['configured'] is True


def test_nothing_is_called_when_qichacha_is_not_configured(env):
    calls = qcc_status_mock(env.client, {}, configured=False)
    assert env.client.post(BASE + '/enrichment/estimate', json={}).json()['configured'] is False
    r = env.client.post(BASE + '/enrichment/jobs', json={'since': '2026-01-01', 'max_calls': 10})
    assert r.status_code == 409 and '未配置' in r.json()['detail'] and calls == []


def test_a_job_checks_each_company_once_and_changes_the_verdict(env):
    manager = env.client.app.state.enrichment
    manager.now = lambda: '2026-12-07T03:00:00+00:00'
    calls = qcc_status_mock(env.client, {'COMPG': ('注销', '2026-04-10'), 'COMPK': ('存续（在营、开业、在册）', None)})
    r = env.client.post(BASE + '/enrichment/jobs', json={'since': '2026-01-01', 'max_calls': 10})
    assert r.status_code == 200, r.text
    job = wait_for(env, r.json()['job_id'])
    assert job['status'] == 'COMPLETED' and job['used_calls'] == 2 and job['completed'] == 2 and job['failed'] == 0
    assert sorted(calls) == [('2001', 'COMPG'), ('2001', 'COMPK')], 'registration status only; never 739/740/741'
    got = states(env)
    assert got['COMPG']['state'] == 'FLASH' and got['COMPG']['sources'] == ['QCC'] and got['COMPG']['gap_days'] == 40
    assert got['COMPK']['state'] == 'NORMAL'
    assert env.client.post(BASE + '/enrichment/estimate', json={'since': '2026-01-01'}).json()['companies'] == 0


def test_the_call_cap_is_a_hard_limit_and_the_rest_waits(env):
    manager = env.client.app.state.enrichment
    manager.now = lambda: '2026-12-07T03:00:00+00:00'
    calls = qcc_status_mock(env.client, {})
    job = manager.create(manager.service.params('2026-01-01'), max_calls=1, start=False)
    assert job['total'] == 1
    manager.run(job['job_id'])
    done = manager.get(job['job_id'])
    assert done['status'] == 'COMPLETED' and done['used_calls'] == 1 and len(calls) == 1
    assert manager.estimate(manager.service.params('2026-01-01'))['companies'] == 1


def test_cancelling_stops_before_the_next_call_and_failures_are_not_retried(env):
    manager = env.client.app.state.enrichment
    manager.now = lambda: '2026-12-07T03:00:00+00:00'
    calls = []

    def failing(request):
        calls.append(request.url.params.get('searchKey'))
        return httpx.Response(500, json={})
    qcc = env.client.app.state.qcc_client
    qcc._api_key, qcc._secret_key, qcc.transport = 'k', 's', httpx.MockTransport(failing)
    job = manager.create(manager.service.params('2026-01-01'), max_calls=5, start=False)
    manager.run(job['job_id'])
    done = manager.get(job['job_id'])
    assert done['failed'] == 2 and done['used_calls'] == 2 and len(calls) == 2, 'one attempt per company, no retries'
    assert done['errors'] and all(e['error'] for e in done['errors'])
    job2 = manager.create(manager.service.params('2026-01-01'), max_calls=5, start=False)
    manager.cancel(job2['job_id'])
    manager.run(job2['job_id'])
    assert manager.get(job2['job_id'])['status'] == 'CANCELLED' and len(calls) == 2


def test_only_one_job_at_a_time_and_bad_caps_are_rejected(env):
    manager = env.client.app.state.enrichment
    qcc_status_mock(env.client, {})
    manager.create(manager.service.params('2026-01-01'), max_calls=5, start=False)
    r = env.client.post(BASE + '/enrichment/jobs', json={'since': '2026-01-01', 'max_calls': 5})
    assert r.status_code == 422 and '已有补查任务' in r.json()['detail']
    for cap in (0, -1, 5001, None):
        r = env.client.post(BASE + '/enrichment/jobs', json={'since': '2026-01-01', 'max_calls': cap})
        assert r.status_code == 422, cap
    assert env.client.get(BASE + '/enrichment/jobs/none').status_code == 404


def test_a_job_left_running_by_a_restart_is_marked_interrupted_not_resumed(env):
    manager = env.client.app.state.enrichment
    qcc_status_mock(env.client, {})
    job = manager.create(manager.service.params('2026-01-01'), max_calls=5, start=False)
    assert manager.interrupt_unfinished() == 1
    assert manager.get(job['job_id'])['status'] == 'INTERRUPTED'


# ---------------------------------------------------------------- real responses as front-end fixtures
SAMPLES = ROOT / 'tests' / 'fixtures' / 'risk_api_samples.json'
THREE_CODES = {'N-T1': '91420000000000TA01', 'N-T2': '91420000000000TB02', 'N-T3': '91420000000000TC03'}


def full_env(tmp_path):
    """The flash dataset plus three audited 新办 applications (18-character codes, as the audit rule requires)."""
    client = ready(tmp_path)
    write_spider(client.app.state.settings.spider_data_dir / '新办_已处理_20261201.xlsx',
                 [row(no, code, '2026-09-10 10:00') for no, code in THREE_CODES.items()])
    client.app.state.data_source.refresh(force=True)
    attach_qcc(client, {THREE_CODES['N-T1']: {'739': [ABN]}, THREE_CODES['N-T2']: {'740': [SHI], '741': ZHI}})
    for no in THREE_CODES:
        audit(client, no)
    qcc = client.app.state.qcc_client
    qcc._api_key = qcc._secret_key = ''
    return client


def collect_samples(client):
    env = Env(client)
    s, t = dict(since='2026-01-01'), dict(date_from='2026-01-01', date_to='2026-12-07')
    return {
        'settings': env.get('/settings'), 'overview': env.get('/overview'),
        'flash_summary': env.get('/flash/summary', **s), 'flash_trend_cancel': env.get('/flash/trend', basis='cancel', **s),
        'flash_trend_start': env.get('/flash/trend', basis='start', **s), 'flash_distribution': env.get('/flash/distribution', **s),
        'flash_companies': env.get('/flash/companies', state='ALL', page_size=50, **s),
        'flash_detail_both': env.get('/flash/companies/COMPC', **s), 'flash_detail_ignored': env.get('/flash/companies/COMPM', **s),
        'three_summary': env.get('/three-anomaly/summary', **t), 'three_trend': env.get('/three-anomaly/trend', **t),
        'three_applications': env.get('/three-anomaly/applications', **t), 'three_detail': env.get('/three-anomaly/applications/N-T2'),
        'enrichment_estimate': client.post(BASE + '/enrichment/estimate', json=s).json(),
    }


def shape(value):
    if isinstance(value, dict):
        return {k: shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [shape(value[0])] if value else []
    return 'null' if value is None else type(value).__name__


def compatible(a, b):
    """Same keys and types. A field that is sometimes null (a rate with nothing to divide by) may be a number in another run."""
    if a == 'null' or b == 'null':
        return True
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(compatible(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return not a or not b or compatible(a[0], b[0])
    return a == b


def test_front_end_fixtures_still_match_the_live_api(tmp_path):
    import json
    import os
    client = full_env(tmp_path)
    try:
        live = collect_samples(client)
    finally:
        client.__exit__(None, None, None)
    if os.environ.get('UPDATE_RISK_SAMPLES') == '1':
        SAMPLES.write_text(json.dumps(live, ensure_ascii=False, indent=1), encoding='utf-8')
    saved = json.loads(SAMPLES.read_text(encoding='utf-8'))
    assert set(saved) == set(live)
    for name in live:
        assert compatible(shape(saved[name]), shape(live[name])), f'{name}: the live response no longer has the shape the front-end fixtures were taken from'


# ---------------------------------------------------------------- paid look-ups: account problems
def qcc_balance_mock(client, broke_after=None, failure=None):
    """Registration lookups that succeed for ``broke_after`` calls, then answer with an out-of-balance error."""
    calls = []
    failure = failure or {'Status': '215', 'Message': '账户余额不足，请充值'}
    state = {'broke_after': broke_after}

    def handler(request):
        key = request.url.params.get('searchKey')
        calls.append(key)
        if state['broke_after'] is not None and len(calls) > state['broke_after']:
            return httpx.Response(200, json=failure)
        return httpx.Response(200, json=response({'Name': '测试', 'CreditCode': key, 'Status': '存续（在营、开业、在册）'}))
    qcc = client.app.state.qcc_client
    qcc._api_key, qcc._secret_key, qcc.transport = 'test-key', 'test-secret', httpx.MockTransport(handler)
    return calls, state


def test_a_job_that_runs_out_of_balance_pauses_and_keeps_the_rest_waiting(env):
    manager = env.client.app.state.enrichment
    manager.now = lambda: '2026-12-07T03:00:00+00:00'
    calls, _ = qcc_balance_mock(env.client, broke_after=1)
    job = manager.create(manager.service.params('2026-01-01'), max_calls=10, start=False)
    assert job['total'] == 2
    manager.run(job['job_id'])
    done = manager.get(job['job_id'])
    assert done['status'] == 'PAUSED_ACCOUNT' and '余额' in done['message']
    assert done['completed'] == 1 and done['failed'] == 0, 'the company the balance ran out on is not blamed for it'
    assert len(calls) == 2, 'the second company was tried once; nothing was called after the balance ran out'
    with manager.service.connect() as c:
        items = {r['credit_code']: r['status'] for r in c.execute('SELECT credit_code,status FROM enterprise_check_job_items WHERE job_id=?', (job['job_id'],))}
    assert sorted(items.values()) == ['DONE', 'PENDING']


def test_resume_calls_only_the_company_that_is_left(env):
    manager = env.client.app.state.enrichment
    manager.now = lambda: '2026-12-07T03:00:00+00:00'
    calls, state = qcc_balance_mock(env.client, broke_after=1)
    job = manager.create(manager.service.params('2026-01-01'), max_calls=10, start=False)
    manager.run(job['job_id'])
    first_done = calls[0]
    state['broke_after'] = None
    n = len(calls)
    resumed = manager.resume(job['job_id'], start=False)
    assert resumed['status'] == 'PENDING'
    manager.run(job['job_id'])
    done = manager.get(job['job_id'])
    assert done['status'] == 'COMPLETED' and done['completed'] == 2 and done['failed'] == 0
    assert len(calls) - n == 1 and calls[-1] != first_done, 'only the company that had not been checked is called'
    assert manager.estimate(manager.service.params('2026-01-01'))['companies'] == 0


def test_resume_while_still_out_of_balance_stops_after_one_probe_call(env):
    manager = env.client.app.state.enrichment
    calls, state = qcc_balance_mock(env.client, broke_after=0)
    job = manager.create(manager.service.params('2026-01-01'), max_calls=10, start=False)
    manager.run(job['job_id'])
    assert manager.get(job['job_id'])['status'] == 'PAUSED_ACCOUNT' and len(calls) == 1
    manager.resume(job['job_id'], start=False)
    manager.run(job['job_id'])
    again = manager.get(job['job_id'])
    assert again['status'] == 'PAUSED_ACCOUNT' and len(calls) == 2 and again['used_calls'] == 2


def test_resume_is_refused_in_the_wrong_state_or_without_a_key_and_a_paused_job_blocks_new_ones(env):
    manager = env.client.app.state.enrichment
    calls, state = qcc_balance_mock(env.client, broke_after=0)
    job = manager.create(manager.service.params('2026-01-01'), max_calls=10, start=False)
    with pytest.raises(ValueError):
        manager.resume(job['job_id'], start=False)                  # still PENDING, not paused
    manager.run(job['job_id'])
    r = env.client.post(BASE + '/enrichment/jobs', json={'since': '2026-01-01', 'max_calls': 5})
    assert r.status_code == 422 and '暂停' in r.json()['detail']
    qcc = env.client.app.state.qcc_client
    qcc._api_key = ''
    assert env.client.post(BASE + f"/enrichment/jobs/{job['job_id']}/resume").status_code == 409
    qcc._api_key = 'test-key'
    assert env.client.post(BASE + '/enrichment/jobs/none/resume').status_code == 404
    assert env.client.post(BASE + f"/enrichment/jobs/{job['job_id']}/cancel").json()['status'] == 'CANCELLED'
    assert env.client.post(BASE + '/enrichment/jobs', json={'since': '2026-01-01', 'max_calls': 5}).status_code == 200


def test_a_restart_in_the_middle_of_a_job_leaves_it_resumable(env):
    manager = env.client.app.state.enrichment
    manager.now = lambda: '2026-12-07T03:00:00+00:00'
    calls, _ = qcc_balance_mock(env.client)
    job = manager.create(manager.service.params('2026-01-01'), max_calls=10, start=False)
    assert manager.interrupt_unfinished() == 1
    assert manager.get(job['job_id'])['status'] == 'INTERRUPTED'
    manager.resume(job['job_id'], start=False)
    manager.run(job['job_id'])
    assert manager.get(job['job_id'])['status'] == 'COMPLETED' and len(calls) == 2


def test_an_ordinary_failure_still_fails_only_that_company_and_the_job_carries_on(env):
    manager = env.client.app.state.enrichment
    calls, _ = qcc_balance_mock(env.client, broke_after=0, failure={'Status': '202', 'Message': '无效的参数'})
    job = manager.create(manager.service.params('2026-01-01'), max_calls=10, start=False)
    manager.run(job['job_id'])
    done = manager.get(job['job_id'])
    assert done['status'] == 'COMPLETED' and done['failed'] == 2 and len(calls) == 2
