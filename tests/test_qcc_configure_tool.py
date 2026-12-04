import importlib.util
from pathlib import Path

import pytest

from test_integration_settings import integration_app


@pytest.fixture
def config_tool(integration_app,monkeypatch):
    path=Path(__file__).resolve().parents[1]/'tools/qcc_configure.py'
    spec=importlib.util.spec_from_file_location('qcc_configure',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    app,client=integration_app
    def api(base,method='GET',payload=None):
        reply=client.request(method,'/api/settings/qcc',json=payload)
        reply.raise_for_status()
        return reply.json()
    monkeypatch.setattr(module,'api',api)
    return module,app,client


def test_configure_tool_activates_saved_credentials_for_new_audits(config_tool,monkeypatch,capsys):
    tool,app,_=config_tool
    values=iter(['tool-test-key','tool-test-secret'])
    monkeypatch.setattr(tool.getpass,'getpass',lambda _:next(values))
    assert tool.main(['--configure'])==0
    client=app.state.integrations.snapshot().enterprise.client
    assert client._api_key=='tool-test-key' and client._secret_key=='tool-test-secret'
    output=capsys.readouterr().out
    assert 'tool-test-key' not in output and 'tool-test-secret' not in output
    assert '已启用' in output


def test_configure_tool_retains_secrets_and_other_options(config_tool,monkeypatch):
    tool,app,client=config_tool
    client.put('/api/settings/qcc',json=dict(version=0,enabled=False,api_key='saved-key',secret_key='saved-secret',timeout_seconds=40,max_pages=12,cache_ttl_days=5))
    monkeypatch.setattr(tool.getpass,'getpass',lambda _:'')
    assert tool.main(['--configure'])==0
    version,data=app.state.integrations.store.read('qcc')
    assert version==2 and data['enabled'] is True
    assert data['timeout_seconds']==40 and data['max_pages']==12 and data['cache_ttl_days']==5
    assert app.state.integrations.qcc_client()._api_key=='saved-key'


def test_saved_but_disabled_keys_explain_not_configured_message(config_tool,capsys):
    from card_audit.providers.qcc import QccQuery
    tool,app,client=config_tool
    client.put('/api/settings/qcc',json=dict(version=0,enabled=False,api_key='saved-key',secret_key='saved-secret'))
    assert tool.main([])==0
    output=capsys.readouterr().out
    assert '已停用' in output and 'api_key_set: true' in output and 'secret_key_set: true' in output
    result=app.state.integrations.snapshot().enterprise.client.query(QccQuery(api_code='2001',search_key='测试公司'))
    assert result.error=='not_configured'


def test_configure_tool_will_not_save_missing_credentials(config_tool,monkeypatch):
    tool,app,_=config_tool
    monkeypatch.setattr(tool.getpass,'getpass',lambda _:'')
    assert tool.main(['--configure'])==1
    assert app.state.integrations.store.read('qcc')[0]==0
