"""Option B: a human conclusion survives a rule update only while the rules still hit exactly what the reviewer saw."""
import json

from test_workflows import client_for


def login(client):
    assert client.post('/api/auth/login', json={'username': 'root', 'password': '123456'}).status_code == 200


def audit(client, no='N1'):
    return client.post('/api/audits/single', json={'application_no': no, 'include_llm_summary': False}).json()


def decide(client, audit_id, decision, **extra):
    r = client.post(f'/api/audits/{audit_id}/decision', json={'decision': decision, **extra})
    assert r.status_code == 200, r.text


def overview(client):
    return client.get('/api/analytics').json()['overview'][0]


def blacklisted(client):
    client.app.state.risk_store.upsert('USER', {'subject': '测试经办人', 'identifier': 'P1234567'})


def test_harmless_rule_update_keeps_the_human_conclusion():
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as d, client_for(pathlib.Path(d)) as client:
        login(client); blacklisted(client)
        first = audit(client)
        assert first['risk_level'] == 'HIGH'
        decide(client, first['audit_id'], '低风险', comment='已核对资料', reviewer='张三')
        # Same hits (N-A01 stays LOW, the blacklist still hits) – only the unused thresholds move.
        assert client.patch('/api/rules/N-A01', json={'threshold': {'low': 3, 'medium': 6, 'high': 12}}).status_code == 200
        later = audit(client)
        assert later['rule_set_version'] != first['rule_set_version']
        assert later['computed_risk_level'] == 'HIGH'
        assert later['risk_level'] == 'LOW', 'the human conclusion must still apply'
        human = later['human_review']
        assert human['active'] and human['carried'] and not human['stale'] and not human['new_facts']
        assert human['reviewer'] == '张三'
        assert overview(client)['human_reviewed'] == 1 and overview(client)['high_risk'] == 0
        assert overview(client)['redetermine'] == 0


def test_rule_update_that_changes_what_is_hit_asks_for_redetermination():
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as d, client_for(pathlib.Path(d)) as client:
        login(client); blacklisted(client)
        first = audit(client)
        decide(client, first['audit_id'], '低风险', comment='已核对资料')
        # N-A01 now escalates from LOW to a higher tier: a different hit than the reviewer saw.
        assert client.patch('/api/rules/N-A01', json={'threshold': {'low': 2, 'medium': 3, 'high': 4}}).status_code == 200
        later = audit(client)
        human = later['human_review']
        assert later['risk_level'] == 'HIGH', 'the old conclusion must not hide a changed risk'
        assert human['stale'] and not human['active'] and not human['carried']
        assert human['previous_decision'] == '低风险' and '重新认定' in human['message']
        o = overview(client)
        assert o['human_reviewed'] == 0 and o['high_risk'] == 1 and o['redetermine'] == 1
        # Filters see it.
        rows = client.get('/api/audits/history/search', params={'manual_status': 'REDETERMINE'}).json()
        assert rows['total'] == 1
        assert client.get('/api/audits/history/search', params={'manual_status': 'REVOKED'}).json()['total'] == 0
        # The audit made under the old rules is frozen and still shows the old conclusion.
        old = client.get('/api/audits/' + first['audit_id']).json()['result']
        assert old['risk_level'] == 'LOW' and old['human_review']['active']
        # Re-determining on the new audit applies again and clears the flag.
        decide(client, later['audit_id'], '低风险', comment='复核通过')
        again = client.get('/api/audits/' + later['audit_id']).json()['result']
        assert again['risk_level'] == 'LOW' and again['human_review']['active'] and not again['human_review']['stale']
        assert overview(client)['redetermine'] == 0
        assert client.get('/api/audits/history/search', params={'manual_status': 'REDETERMINE'}).json()['total'] == 0


def test_revocation_is_not_carried_and_does_not_look_stale():
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as d, client_for(pathlib.Path(d)) as client:
        login(client); blacklisted(client)
        first = audit(client)
        decide(client, first['audit_id'], '低风险')
        decide(client, first['audit_id'], '撤销人工结论')
        client.patch('/api/rules/N-A01', json={'threshold': {'low': 3, 'medium': 6, 'high': 12}})
        later = audit(client)
        assert later['risk_level'] == 'HIGH' and not later['human_review'].get('active') and not later['human_review'].get('stale')
        assert overview(client)['redetermine'] == 0


def test_conclusion_made_before_signatures_existed_is_judged_from_its_basis_audit():
    import tempfile, pathlib
    from card_audit import review_outcomes
    with tempfile.TemporaryDirectory() as d, client_for(pathlib.Path(d)) as client:
        login(client); blacklisted(client)
        first = audit(client)
        decide(client, first['audit_id'], '低风险')
        store = client.app.state.store
        with store._connect() as c:        # simulate an event written by the previous version of the app
            row = c.execute('SELECT event_id,decision_json FROM application_review_events').fetchone()
            body = json.loads(row['decision_json']); body.pop('hit_signature'); assert 'hit_signature' not in body
            c.execute('UPDATE application_review_events SET decision_json=? WHERE event_id=?', (json.dumps(body, ensure_ascii=False), row['event_id']))
        review_outcomes._LEGACY_SIGNATURES.clear()
        client.patch('/api/rules/N-A01', json={'threshold': {'low': 3, 'medium': 6, 'high': 12}})
        assert audit(client)['risk_level'] == 'LOW'
        client.patch('/api/rules/N-A01', json={'threshold': {'low': 2, 'medium': 3, 'high': 4}})
        assert audit(client)['risk_level'] == 'HIGH'


def test_new_facts_are_still_flagged_on_a_carried_conclusion():
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as d, client_for(pathlib.Path(d)) as client:
        login(client); blacklisted(client)
        first = audit(client)
        decide(client, first['audit_id'], '低风险')
        client.patch('/api/rules/N-A01', json={'threshold': {'low': 3, 'medium': 6, 'high': 12}})
        # An extra blacklisted legal person is a new fact even though the rule set is "the same shape".
        client.app.state.risk_store.upsert('USER', {'subject': '新增法人', 'identifier': 'E1234567'})
        later = audit(client)
        human = later['human_review']
        assert later['computed_risk_level'] == 'HIGH'
        # The new blacklist hit changes the hit set, so it is not silently carried.
        assert human['stale'] or human['new_facts']
        assert later['risk_level'] == 'HIGH' if human['stale'] else later['risk_level'] == 'LOW'


def test_hit_signature_ignores_thresholds_and_counts_but_not_levels():
    from types import SimpleNamespace as NS
    from card_audit.models import RiskLevel, RuleStatus
    from card_audit.review_outcomes import hit_signature
    hit = lambda rid, level, stage=None: NS(rule_id=rid, status=RuleStatus.HIT, risk_level=level, stage_findings=[], stage=stage)
    miss = NS(rule_id='N-A02', status=RuleStatus.NOT_HIT, risk_level=RiskLevel.NONE, stage_findings=[], stage=None)
    a = NS(rule_results=[hit('N-A01', RiskLevel.LOW), miss])
    b = NS(rule_results=[hit('N-A01', RiskLevel.LOW)])
    c = NS(rule_results=[hit('N-A01', RiskLevel.HIGH)])
    assert hit_signature(a) == hit_signature(b) == ['N-A01::LOW']
    assert hit_signature(c) != hit_signature(a)
    assert hit_signature(NS(rule_results=[])) == []
