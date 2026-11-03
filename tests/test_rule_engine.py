"""Current rulebook contracts; historical R001–R017 rules have been retired."""
from card_audit.models import BusinessType,EnterpriseCheck
from card_audit.rules import RuleEngine
from card_audit.risk_lists import RiskListStore
from test_new_rules import ROOT,rec,run
from card_audit.associations import AssociationIndex


def test_disabled_rule_is_not_executed_and_risk_configuration_persists(tmp_path):
    path=tmp_path/'audit.db'
    engine=RuleEngine(ROOT/'config/rules.json',RiskListStore(path))
    current=rec();history=[rec('1'),rec('2')]
    engine.update_rule('N-A03',{'enabled':False,'threshold':{'low':3,'medium':6,'high':12}})
    restarted=RuleEngine(ROOT/'config/rules.json',RiskListStore(path))
    results=restarted.run(current,AssociationIndex.build(history),EnterpriseCheck())
    assert 'N-A03' not in [r.rule_id for r in results]
    restarted.update_rule('N-A03',{'enabled':True})
    results=restarted.run(current,AssociationIndex.build(history),EnterpriseCheck())
    assert next(r for r in results if r.rule_id=='N-A03').risk_level=='LOW'


def test_non_new_businesses_do_not_execute_new_or_blacklist_rules(tmp_path):
    store=RiskListStore(tmp_path/'audit.db')
    store.upsert('USER',{'subject':'测试','identifier':'P1234567'})
    engine=RuleEngine(ROOT/'config/rules.json',store)
    for kind in (BusinessType.CANCEL,BusinessType.REPLACE,BusinessType.CHANGE):
        result=engine.run(rec(business_type=kind),AssociationIndex.build([]),EnterpriseCheck())
        assert len(result)==1
        assert result[0].status=='NOT_EVALUATED'


def test_different_companies_with_same_full_address_and_legal_id_hit():
    results=run(rec(),[rec('OTHER')])
    assert results['N-C01'].status=='NOT_HIT'
    assert results['N-C04'].status=='HIT'
    assert results['N-C04'].evidence[0]['count']==2
    assert results['N-C04'].evidence[0]['related_count']==2
