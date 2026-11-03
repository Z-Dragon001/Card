import pytest
from card_audit.models import OperatorApplicant
from test_new_rules import rec,run


@pytest.mark.parametrize('count,level',[(2,'NONE'),(3,'LOW'),(4,'LOW'),(5,'MEDIUM_HIGH'),(9,'MEDIUM_HIGH'),(10,'HIGH')])
def test_cross_role_phone_thresholds(count,level):
    current=rec(agent_id='PERSON',agent_phone='13800000000')
    history=[rec(f'H{i}',agent_id=f'OTHER{i}',legal_person_id='PERSON',legal_person_phone=f'138000000{i:02}',
                 agent_phone='13900000000') for i in range(1,count)]
    rule=run(current,history)['N-A01']
    assert rule.risk_level==level
    assert rule.evidence[0]['count']==count
    rows=rule.evidence[0]['related_applications']
    assert len(rows)==count and rows[0]['is_current'] is True


def test_current_snapshot_overrides_old_and_all_operators_participate():
    current=rec(agent_id='PERSON',agent_phone='13800000001')
    old=rec(agent_id='PERSON',agent_phone='13800000009')
    historical=rec('H',agent_id='OTHER',legal_person_id='PERSON',legal_person_phone='13800000002',
        operators=[OperatorApplicant(sequence=1,person_id='OTHER',phone='13900000001'),
                   OperatorApplicant(sequence=2,person_id='PERSON',phone='13800000003')])
    rule=run(current,[old,historical,historical])['N-A01']
    assert rule.evidence[0]['count']==3
    assert len(rule.evidence[0]['related_applications'])==2
    assert '13800000009' not in rule.evidence[0]['values']


def test_company_cross_roles_and_retired_rules():
    current=rec(agent_id='A',legal_person_id='B')
    swapped=rec('H',agent_id='B',legal_person_id='A')
    rules=run(current,[swapped])
    assert not {'N-C03','N-O02','N-O03'}&rules.keys()
    assert rules['N-C07'].risk_level=='LOW'
    assert rules['N-C07'].evidence[0]['company_count']==2


def test_same_phone_counts_only_corresponding_people_and_person_companies_cross_roles():
    current=rec(agent_id='A',agent_phone='13800000001')
    history=[rec('H1',agent_id='OTHER',agent_phone='13900000003',legal_person_id='A',legal_person_phone='13900000001'),
             rec('H2',agent_id='OTHER2',agent_phone='13900000004',legal_person_id='B',legal_person_phone='13800000001',
                 operators=[OperatorApplicant(sequence=1,person_id='C',phone='13800000001'),
                            OperatorApplicant(sequence=2,person_id='A',phone='13900000002')])]
    rules=run(current,history)
    assert rules['N-A02'].evidence[0]['values']==['A','B','C']
    assert rules['N-A03'].risk_level=='LOW'
