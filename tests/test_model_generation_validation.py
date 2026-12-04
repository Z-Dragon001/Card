import httpx
import pytest

from test_integration_settings import integration_app
from test_model_runtime import local_runtime, wait_task


def responses(monkeypatch, values):
    from card_audit.integrations import runtime
    requests=[]
    def post(url, **kwargs):
        requests.append(kwargs['json'])
        return httpx.Response(200,json=values[min(len(requests)-1,len(values)-1)],request=httpx.Request('POST',url))
    monkeypatch.setattr(runtime.httpx,'post',post)
    return requests


def completion(content, finish='stop', reasoning=None):
    return {'choices':[{'message':{'content':content,'reasoning_content':reasoning},'finish_reason':finish}]}


def test_generation_retries_truncated_thinking_response(monkeypatch):
    from card_audit.integrations.runtime import test_generation
    calls=responses(monkeypatch,[completion('','length','private reasoning'),completion('{"ok":true}',reasoning='more reasoning')])
    test_generation('http://localhost/v1','qwen3',trust_env=False)
    assert [r['max_tokens'] for r in calls]==[512,1024]


def test_generation_accepts_final_json_even_with_reasoning(monkeypatch):
    from card_audit.integrations.runtime import test_generation
    calls=responses(monkeypatch,[completion('{"ok":true}',reasoning='private reasoning')])
    test_generation('http://localhost/v1','qwen3',max_tokens=768)
    assert len(calls)==1 and calls[0]['max_tokens']==768


@pytest.mark.parametrize('content,finish,expected',[
    ('','length','输出上限'),
    (None,'stop','最终内容为空'),
    ('not json','stop','合法 JSON'),
    ('{"ok":false}','stop','要求的 JSON'),
])
def test_generation_reports_actionable_error_without_reasoning_leak(monkeypatch,content,finish,expected):
    from card_audit.integrations.runtime import test_generation
    calls=responses(monkeypatch,[completion(content,finish,'DO_NOT_DISCLOSE')])
    with pytest.raises(ValueError,match=expected) as error:
        test_generation('http://localhost/v1','qwen3')
    assert len(calls)<=2 and 'DO_NOT_DISCLOSE' not in str(error.value)


def test_local_thinking_model_deploy_start_stop_and_auto_resume(local_runtime,monkeypatch):
    manager,payload=local_runtime
    monkeypatch.setenv('CARD_AUDIT_TEST_THINKING','1')
    manager.deploy(payload);assert wait_task(manager)['status']=='completed',manager.status()
    manager.start();assert wait_task(manager)['status']=='completed',manager.status()
    process=manager.process
    manager.stop();assert wait_task(manager)['status']=='completed'
    assert process.poll() is not None
    version,config=manager.store.read('models')
    config.update(auto_start=True,active={'source':'local','deployment_id':manager.deployment['id']})
    manager.store.save('models',version,config)
    manager.resume();assert wait_task(manager)['status']=='completed'
    assert manager.state=='running'
