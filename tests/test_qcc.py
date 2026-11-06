"""Contract fixtures below are synthetic; live responses live only under data/."""
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from card_audit.config import Settings
from card_audit.enterprise_cache import EnterpriseCacheStore
from card_audit.main import create_app
from card_audit.providers.qcc import QccClient, QccQuery


@pytest.mark.parametrize(('code', 'path', 'parameter'), [
    ('2001', '/EnterpriseInfo/Verify', 'searchKey'),
    ('410', '/ECIV4/GetBasicDetailsByName', 'keyword'),
    ('739', '/ExceptionCheck/GetList', 'searchKey'),
    ('740', '/ShixinCheck/GetList', 'searchKey'),
    ('741', '/ZhixingCheck/GetList', 'searchKey'),
])
def test_signed_requests_use_documented_endpoint_and_never_send_secret(monkeypatch, code, path, parameter):
    monkeypatch.setattr('card_audit.providers.qcc.time.time', lambda: 1700000000)
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={'Status': '214', 'Message': '未购买', 'Result': None})

    client = QccClient('test-key', 'test-secret', transport=httpx.MockTransport(handler))
    result = client.query(QccQuery(api_code=code, search_key=' 示例企业 '))
    request = seen[0]
    assert request.url.host == 'api.qichacha.com'
    assert request.url.path == path
    assert request.url.params[parameter] == '示例企业'
    assert request.url.params['key'] == 'test-key'
    assert request.headers['Timespan'] == '1700000000'
    assert request.headers['Token'] == '93280882B6DA66849A81DD48835F967A'
    assert 'test-secret' not in str(request.url) + str(request.headers) + request.content.decode()
    assert ('pageSize' in request.url.params) == (code in ('740', '741'))
    assert result.success is False
    assert result.has_data is None
    assert result.status == '214'


@pytest.mark.parametrize(('code', 'payload', 'expected'), [
    ('410', {'Status': '200', 'Result': {'Name': '测试公司', 'Status': '存续'}}, True),
    ('2001', {'Status': '200', 'Result': {'VerifyResult': 1, 'Data': {'Name': '测试公司', 'Industry': {'Industry': '制造业'}}}}, True),
    ('739', {'Status': '200', 'Result': {'VerifyResult': 0, 'Data': []}}, False),
    ('740', {'Status': '200', 'Result': {'VerifyResult': 1, 'Data': [{'Id': 'synthetic', 'Amount': '10'}]}, 'Paging': {'PageIndex': 1, 'PageSize': 10, 'TotalRecords': 21}}, True),
    ('741', {'Status': '201', 'Result': None}, False),
])
def test_success_preserves_provider_fields_and_distinguishes_no_data(code, payload, expected):
    client = QccClient('test-key', 'test-secret', transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))
    result = client.query(QccQuery(api_code=code, search_key='测试公司'))
    assert result.success is True
    assert result.has_data is expected
    assert result.payload == payload
    if code == '740':
        assert result.has_more is True
        assert result.data[0]['Amount'] == '10'
    if code == '2001':
        assert result.data['Industry']['Industry'] == '制造业'


@pytest.mark.parametrize('payload', [
    [], {'Message': 'bad'}, {'Status': '200', 'Result': None},
    {'Status': '200', 'Result': {'VerifyResult': 1, 'Data': []}},
    {'Status': '200', 'Result': {'VerifyResult': 0, 'Data': [{'Id': 'unexpected'}]}},
])
def test_malformed_success_is_not_reported_as_no_risk(payload):
    client = QccClient('test-key', 'test-secret', transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))
    result = client.query(QccQuery(api_code='739', search_key='测试公司'))
    assert result.success is False
    assert result.has_data is None
    assert result.error == 'invalid_response'


@pytest.mark.parametrize('failure', ['timeout', 'html', 'http', 'redirect'])
def test_failures_do_not_expose_credentials_or_claim_no_data(failure):
    def handler(request):
        if failure == 'timeout':
            raise httpx.ReadTimeout('request containing test-secret and test-key', request=request)
        if failure == 'html':
            return httpx.Response(200, text='<html>error</html>')
        if failure == 'redirect':
            return httpx.Response(302, headers={'location': 'https://example.com'})
        return httpx.Response(503, json={'Status': '200', 'Result': {'VerifyResult': 0, 'Data': []}})

    result = QccClient('test-key', 'test-secret', transport=httpx.MockTransport(handler)).query(QccQuery(api_code='739', search_key='测试公司'))
    assert result.success is False
    assert result.has_data is None
    assert 'test-secret' not in result.model_dump_json()
    assert 'test-key' not in result.model_dump_json()


def test_cache_is_separate_by_interface_and_page_and_does_not_cache_rejections(tmp_path):
    cache = EnterpriseCacheStore(tmp_path / 'cache.db')
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path.endswith('GetBasicDetailsByName'):
            return httpx.Response(200, json={'Status': '214', 'Message': '未购买', 'Result': None})
        return httpx.Response(200, json={'Status': '200', 'Result': {'VerifyResult': 0, 'Data': []}})

    client = QccClient('test-key', 'test-secret', cache=cache, transport=httpx.MockTransport(handler))
    query = QccQuery(api_code='740', search_key='测试公司')
    assert client.query(query).from_cache is False
    assert client.query(query).from_cache is True
    assert client.query(query.model_copy(update={'page_index': 2})).from_cache is False
    assert client.query(query.model_copy(update={'page_size': 10})).from_cache is False
    assert client.query(query.model_copy(update={'refresh': True})).from_cache is False
    for _ in range(2):
        assert client.query(QccQuery(api_code='410', search_key='测试公司')).success is False
    assert len(seen) == 6
    with sqlite3.connect(cache.path) as conn:
        assert conn.execute('select count(*) from enterprise_api_call_log').fetchone()[0] == 6
        assert conn.execute('select count(*) from enterprise_api_snapshots').fetchone()[0] == 4


@pytest.mark.parametrize('params', [
    {'api_code': '999', 'search_key': '测试'},
    {'api_code': '410', 'search_key': '  '},
    {'api_code': '740', 'search_key': '测试', 'page_size': 21},
    {'api_code': '741', 'search_key': '测试', 'page_index': 0},
    {'api_code': '410', 'search_key': '测试', 'page_index': 2},
])
def test_invalid_requests_are_rejected_before_network(params):
    with pytest.raises(ValidationError):
        QccQuery(**params)


def test_api_uses_service_and_preserves_realistic_214_failure(workbook_path, tmp_path):
    settings = Settings(_env_file=None, data_source_type='excel', excel_path=workbook_path,
                        system_db_path=tmp_path / 'audit.db', enterprise_cache_db_path=tmp_path / 'cache.db',
                        qcc_api_key='test-key', qcc_secret_key='test-secret')
    app = create_app(settings)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={'Status': '214', 'Message': '【无效请求】您还未购买过该接口，请先购买', 'OrderNumber': 'SYNTHETIC-214', 'Result': None})

    app.state.qcc_client = QccClient('test-key', 'test-secret', transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        assert len(calls) == 0
        response = client.post('/api/enterprise/query', json={'api_code': '2001', 'search_key': '测试公司'})
        assert response.status_code == 200
        assert response.json()['success'] is False
        assert response.json()['status'] == '214'
        assert response.json()['order_number'] == 'SYNTHETIC-214'
        assert response.json()['has_data'] is None
        assert client.post('/api/enterprise/query', json={'api_code': '999', 'search_key': '测试公司'}).status_code == 422
        assert len(calls) == 1
        assert 'test-key' not in response.text
        assert 'test-secret' not in response.text


def test_missing_credentials_does_not_make_request():
    def handler(request):
        pytest.fail('missing credentials must not contact QCC')

    result = QccClient('', '', transport=httpx.MockTransport(handler)).query(QccQuery(api_code='410', search_key='测试公司'))
    assert result.success is False
    assert result.error == 'not_configured'
