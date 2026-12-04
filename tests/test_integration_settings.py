from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from card_audit.config import Settings
from card_audit.main import create_app


@pytest.fixture
def integration_app(tmp_path, workbook_path):
    settings = Settings(_env_file=None, data_source_type='excel', excel_path=workbook_path,
        project_dir=tmp_path,
        new_excel_path=workbook_path, system_db_path=tmp_path/'audit.db',
        enterprise_cache_db_path=tmp_path/'enterprise.db', llm_provider='disabled',
        qcc_api_key='', qcc_secret_key='')
    app = create_app(settings)
    with TestClient(app) as client:
        yield app, client


def external(version=0, **changes):
    values = dict(base_url='https://example.com/v1', model='test-model', api_key='test-secret-xyz',
                  timeout_seconds=60, concurrency=1)
    values.update(changes)
    return dict(version=version, source='external', external=values, activate=False)


def test_only_two_sources_and_unconfigured_state(integration_app):
    _, client = integration_app
    response = client.get('/api/settings/models')
    assert response.status_code == 200
    assert response.json()['sources'] == ['local', 'external']
    assert response.json()['active_source'] is None
    assert client.put('/api/settings/models', json=dict(version=0, source='rules')).status_code == 422


def test_secrets_persist_without_plaintext_and_blank_preserves(integration_app, tmp_path):
    app, client = integration_app
    saved = client.put('/api/settings/models', json=external())
    assert saved.status_code == 200
    assert 'test-secret-xyz' not in saved.text
    assert saved.json()['external']['api_key_set'] is True
    assert saved.json()['active_source'] is None
    version = saved.json()['version']
    result = client.put('/api/settings/models', json=external(version, api_key=''))
    assert result.status_code == 200
    assert result.json()['external']['api_key_set'] is True
    assert client.put('/api/settings/models', json=external(version)).status_code == 409
    for path in (tmp_path/'integrations').rglob('*'):
        if path.is_file() and path.name!='runtime.lock':
            assert b'test-secret-xyz' not in path.read_bytes()
    from card_audit.integrations.store import SettingsStore
    reopened = SettingsStore(app.state.settings)
    assert reopened.models()['external']['api_key_set'] is True


def test_activation_requires_matching_successful_test(integration_app, monkeypatch):
    _, client = integration_app
    payload = external()
    payload['activate'] = True
    assert client.put('/api/settings/models', json=payload).status_code == 422

    def response(*args, **kwargs):
        assert kwargs['json']['response_format'] == {'type':'json_object'}
        return httpx.Response(200, json={'choices':[{'message':{'content':'{"ok":true}'}}]},
                              request=httpx.Request('POST',args[0]))
    monkeypatch.setattr(httpx, 'post', response)
    tested = client.post('/api/settings/models/test', json=external()).json()
    assert tested['success'] is True
    payload['test_id'] = tested['test_id']
    payload['external']['model'] = 'different-model'
    assert client.put('/api/settings/models', json=payload).status_code == 422
    payload['external']['model'] = 'test-model'
    activated = client.put('/api/settings/models', json=payload)
    assert activated.status_code == 200
    assert activated.json()['active_source'] == 'external'


def test_http_success_with_invalid_json_cannot_activate(integration_app, monkeypatch):
    _, client = integration_app
    monkeypatch.setattr(httpx, 'post', lambda *a, **k: httpx.Response(200,
        json={'choices':[{'message':{'content':'hello'}}]},request=httpx.Request('POST',a[0])))
    response = client.post('/api/settings/models/test', json=external())
    assert response.status_code == 200
    assert response.json()['success'] is False
    assert 'test-secret-xyz' not in response.text


def test_qcc_save_and_test_do_not_query_other_interfaces(integration_app, monkeypatch):
    _, client = integration_app
    from card_audit.providers.qcc import QccClient, QccResponse
    calls=[]
    def query(self, value):
        calls.append(value)
        return QccResponse(api_code=value.api_code, search_key=value.search_key,
            queried_at='2026-11-18T00:00:00Z', success=False, status='101', error='permission', message='权限不足')
    monkeypatch.setattr(QccClient, 'query', query)
    payload=dict(version=0,enabled=True,api_key='qcc-test-key',secret_key='qcc-test-secret')
    response=client.put('/api/settings/qcc',json=payload)
    assert response.status_code==200
    assert calls==[]
    assert 'qcc-test-key' not in response.text and 'qcc-test-secret' not in response.text
    payload.update(version=response.json()['version'],api_key='',secret_key='',api_code='739',search_key='测试企业')
    response=client.post('/api/settings/qcc/test',json=payload)
    assert response.status_code==200
    assert response.json()['success'] is False
    assert len(calls)==1 and calls[0].api_code=='739'
    assert calls[0].page_index==1 and calls[0].refresh is True


def test_cross_origin_control_rejected(integration_app):
    _, client=integration_app
    result=client.put('/api/settings/models',json=external(),headers={'Origin':'https://evil.example'})
    assert result.status_code==403


@pytest.mark.parametrize('base_url', ['http://192.168.1.158:8010', 'http://10.10.0.8:8080', 'http://[fd00::10]:8010'])
def test_lan_browser_can_read_model_qcc_and_runtime_settings(integration_app, base_url):
    app, _ = integration_app
    # Real remote peer and numeric Host, matching a browser opened on another PC.
    # Supply the actual Host header; this also avoids TestClient's IPv6 URL parser limitation.
    with TestClient(app, base_url='http://192.168.1.158:8010',
                    headers={'Host':base_url.removeprefix('http://')}, client=('192.168.1.20', 50000)) as client:
        for path in ('/api/settings/models', '/api/settings/qcc', '/api/models/runtime', '/api/models/catalog'):
            result = client.get(path)
            assert result.status_code == 200, (path, result.text)
        assert client.get('/api/settings/models').json()['sources'] == ['local', 'external']


def test_lan_browser_can_save_configuration_without_exposing_secrets(integration_app):
    app, _ = integration_app
    with TestClient(app, base_url='http://192.168.1.158:8010', client=('192.168.1.20', 50000)) as client:
        headers = {'Origin':'http://192.168.1.158:8010', 'Sec-Fetch-Site':'same-origin'}
        saved = client.put('/api/settings/models', json=external(), headers=headers)
        assert saved.status_code == 200
        assert 'test-secret-xyz' not in saved.text
        models = client.get('/api/settings/models').json()
        assert models['external']['api_key_set'] is True
        assert models['external']['model'] == 'test-model'
        assert models['active_source'] is None
        saved = client.put('/api/settings/qcc', headers=headers,
            json={'version':0,'enabled':True,'api_key':'lan-qcc-key','secret_key':'lan-qcc-secret'})
        assert saved.status_code == 200
        assert 'lan-qcc-key' not in saved.text and 'lan-qcc-secret' not in saved.text
        assert client.get('/api/settings/qcc').json()['enabled'] is True


@pytest.mark.parametrize('headers', [
    {'Origin':'http://unrelated.example'},
    {'Origin':'http://192.168.1.158:8011'},
    {'Origin':'null'},
    {'Sec-Fetch-Site':'cross-site'},
])
def test_lan_browser_rejects_cross_origin_writes_without_changing_config(integration_app, headers):
    app, _ = integration_app
    with TestClient(app, base_url='http://192.168.1.158:8010', client=('192.168.1.20', 50000)) as client:
        result = client.put('/api/settings/models', json=external(), headers=headers)
        assert result.status_code == 403
        unchanged = app.state.integrations.store.models()
        assert unchanged['version'] == 0
        assert unchanged['external']['api_key_set'] is False


@pytest.mark.parametrize('name', ['rebind.example', '192.168.1.158.rebind.example'])
def test_remote_settings_reject_dns_rebinding_hosts(integration_app, name):
    app, _ = integration_app
    with TestClient(app, base_url=f'http://{name}:8010', client=('192.168.1.20', 50000)) as client:
        result = client.put('/api/settings/models', json=external(), headers={'Origin':f'http://{name}:8010'})
        assert result.status_code == 403
        assert app.state.integrations.store.models()['version'] == 0


def test_deployment_requires_hardware_check(integration_app):
    _, client=integration_app
    result=client.post('/api/models/deployments',json={'check_id':'missing','model_path':'missing.gguf',
        'runtime_path':'missing.exe','model_name':'local','device':'cpu'})
    assert result.status_code==422


@pytest.mark.parametrize('changes', [{'base_url':'invalid'}, {'concurrency':0}, {'api_key':'secret'*2000}])
def test_invalid_configuration_does_not_echo_credentials(integration_app, changes):
    _, client = integration_app
    payload = external(**changes)
    result = client.put('/api/settings/models', json=payload)
    assert result.status_code == 422
    assert payload['external']['api_key'] not in result.text
    assert 'input' not in result.text and 'ctx' not in result.text


def test_local_provider_never_uses_environment_proxy(integration_app, monkeypatch):
    from card_audit.integrations.runtime import RequestGate
    service = integration_app[0].state.integrations
    deployment = {'id':'local1','port':8765,'model_name':'test'}
    monkeypatch.setattr(service.runtime, 'local_target', lambda: (deployment, RequestGate(1)))
    version, config = service.store.read('models')
    config['active'] = {'source':'local','deployment_id':'local1'}
    service.store.save('models', version, config)
    def post(*args, **kwargs):
        assert kwargs['trust_env'] is False
        return httpx.Response(200, json={'choices':[{'message':{'content':'{}'}}]},request=httpx.Request('POST',args[0]))
    monkeypatch.setattr(httpx, 'post', post)
    assert service.snapshot().llm._request_json('test', {}) == {}


def test_batch_keeps_provider_snapshot_while_new_audits_use_new_config(integration_app, monkeypatch):
    from card_audit.models import BatchAuditRequest, SingleAuditRequest
    service=integration_app[0].state.integrations
    audit=integration_app[0].state.audit_service
    calls=[]
    def post(url, **kwargs):
        calls.append(kwargs['json']['model'])
        # Valid structured values for both rule explanations and the overall summary.
        content='{"explanation":"test","risk_summary":"test","proposed_level":"UNKNOWN"}'
        return httpx.Response(200,json={'choices':[{'message':{'content':content}}]},request=httpx.Request('POST',url))
    monkeypatch.setattr(httpx,'post',post)
    def activate(name):
        v, config=service.store.read('models')
        config['external'].update(base_url='https://example.com/v1',model=name)
        config['active']={'source':'external','external':config['external'].copy()}
        service.store.save('models',v,config)
    activate('first')
    request=BatchAuditRequest(application_nos=['A001','A002'],include_enterprise_check=False)
    batch=audit.create_batch(request)
    activate('second')
    audit.run_batch(batch.job_id,request)
    finished=audit.store.get_batch(batch.job_id)
    assert finished.failed==0 and calls and set(calls)=={'first'}
    assert all(audit.store.get_audit(key).integration_versions['models']==1 for key in finished.audit_ids)
    calls.clear()
    result=audit.audit_single(SingleAuditRequest(application_no='A001',include_enterprise_check=False))
    assert calls and set(calls)=={'second'} and result.integration_versions['models']==2


def test_analytics_report_uses_current_settings(integration_app, monkeypatch):
    from card_audit import management_api
    from card_audit.integrations.service import ProviderSnapshot
    app, client=integration_app
    current=object()
    monkeypatch.setattr(app.state.integrations,'snapshot',lambda *args:ProviderSnapshot(current,None,{'models':3}))
    def report(stats,provider):
        assert provider is current
        return 'test report','test'
    monkeypatch.setattr(management_api,'statistics_report',report)
    result=client.post('/api/analytics/report',json={})
    assert result.status_code==200
    assert result.json()['integration_versions']['models']==3


def test_unavailable_local_model_never_selects_saved_external_config(integration_app):
    from card_audit.providers.llm import DisabledLLMProvider
    service=integration_app[0].state.integrations
    v,config=service.store.read('models')
    config['active']={'source':'local','deployment_id':'stopped-model'}
    config['external'].update(base_url='https://example.com/v1',model='external-model')
    service.store.save('models',v,config)
    assert isinstance(service.snapshot().llm,DisabledLLMProvider)
