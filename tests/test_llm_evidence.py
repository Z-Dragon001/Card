from card_audit.providers.llm import OpenAICompatibleLLMProvider
from card_audit.models import RuleResult,RuleStatus,RiskLevel,OperatorApplicant
from test_new_rules import rec
import json
import httpx


def test_llm_masks_nested_operator_json_and_evidence_values():
    provider=OpenAICompatibleLLMProvider('', '', 'test', 1,False)
    record=rec(operators=[OperatorApplicant(sequence=1,person_id='P1234567',phone='13800000001',
        raw_data={'证件号码':'P1234567','电话':'13800000001'})])
    payload=provider._application_payload(record)
    assert 'P1234567' not in json.dumps(payload)
    assert '13800000001' not in json.dumps(payload)
    result=RuleResult(rule_id='N-A01',rule_name='test',status=RuleStatus.HIT,risk_level=RiskLevel.HIGH,
        summary='数量3',evidence=[{'values':['13800000001','P1234567'],
            'related_count':100,'related_applications':[{'agent_id':'P1234567','agent_phone':'13800000001'} for _ in range(100)]}])
    safe=provider._safe_rule_payload(result)
    assert 'P1234567' not in json.dumps(safe)
    assert '13800000001' not in json.dumps(safe)
    assert safe['evidence'][0]['related_count']==100
    assert len(safe['evidence'][0]['related_applications'])<=25


def test_blacklist_internal_match_key_never_reaches_model():
    provider=OpenAICompatibleLLMProvider('', '', 'test', 1,False)
    result=RuleResult(rule_id='B-A01',rule_name='名单',status=RuleStatus.HIT,risk_level=RiskLevel.HIGH,
        summary='命中1条',evidence=[{'blacklist_matches':[{'identifier':'P1234567','match_key':'P1234567'}]}])
    assert 'P1234567' not in json.dumps(provider._safe_rule_payload(result))


def test_malformed_model_envelope_falls_back_without_aborting_audit(monkeypatch):
    provider=OpenAICompatibleLLMProvider('http://model/v1', '', 'test', 1,False)
    monkeypatch.setattr('card_audit.providers.llm.httpx.post',lambda *a,**k:
        httpx.Response(200,json={'choices':[]},request=httpx.Request('POST','http://model/v1/chat/completions')))
    result=RuleResult(rule_id='N-A01',rule_name='test',status=RuleStatus.HIT,risk_level=RiskLevel.HIGH,summary='命中3个号码')
    assert provider.analyze_rule(rec(),result).generated_by=='rules:model_fallback'
    from card_audit.models import EnterpriseCheck
    summary=provider.summarize(rec(),[result],EnterpriseCheck(),RiskLevel.HIGH)
    assert summary.generated_by=='rules:model_fallback'
    assert summary.proposed_level==RiskLevel.HIGH
