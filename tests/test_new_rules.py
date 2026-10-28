from datetime import datetime, timedelta
from pathlib import Path

from card_audit.associations import AssociationIndex
from card_audit.models import ApplicationRecord, BusinessType, EnterpriseCheck, OperatorApplicant, OperatorRequestState
from card_audit.rules import RuleEngine
from card_audit.rules import address_region
import pytest

ROOT = Path(__file__).resolve().parents[1]


def rec(no='NOW', **values):
    defaults = dict(record_id=no, application_no=no, unified_social_credit_code=no,
                    company_name=no, application_status='已处理', application_time=datetime(2026,9,10),
                    agent_id='P1234567', agent_phone='13800000001',
                    legal_person_id='E1234567', legal_person_phone='13800000002',
                    company_address='湖北省武汉市洪山区测试路1号',
                    company_address_region='湖北省 武汉市 洪山区 测试路1号',
                    operator_request_state=OperatorRequestState.NONE, source_row=2,source_version='test')
    defaults.update(values)
    return ApplicationRecord(**defaults)


def run(current, history):
    return {r.rule_id:r for r in RuleEngine(ROOT/'config/rules.json').run(
        current, AssociationIndex.build([*history,current]), EnterpriseCheck())}


def test_agent_threshold_three_phones_passports_and_history_status_scope():
    now=rec()
    history=[rec('H1', agent_phone='13800000003', application_time=datetime(2024,1,1)),
             rec('H2', agent_phone='13800000004'),
             rec('PENDING', agent_phone='13800000005', application_status='已提交'),
             rec('CANCEL', agent_phone='13800000006', business_type=BusinessType.CANCEL)]
    result=run(now,history)['N-A01']
    assert result.status == 'HIT'
    assert result.evidence[0]['count'] == 3
    assert {r['application_no'] for r in result.evidence[0]['related_applications']} == {'H1','H2'}
    assert run(now,history[:1])['N-A01'].status == 'NOT_HIT'
    assert run(now,history)['N-A03'].status == 'HIT'


def test_region_more_than_ten_companies_with_seven_day_boundary():
    now=rec()
    nine=[rec(f'H{i}',application_time=now.application_time-timedelta(days=7)) for i in range(9)]
    assert run(now,nine)['N-C03'].status == 'NOT_HIT'
    assert run(now,[*nine,rec('TENTH', application_time=now.application_time-timedelta(days=6))])['N-C03'].status == 'HIT'
    assert run(now,[*nine,rec('OLD', application_time=now.application_time-timedelta(days=8))])['N-C03'].status == 'NOT_HIT'
    assert run(now,[*nine,rec('FUTURE',application_time=now.application_time+timedelta(days=1))])['N-C03'].status == 'NOT_HIT'


def test_park_address_match_is_separate_from_exact_business_address():
    now=rec(company_address='湖北省鄂州市临空经济区将军大道88号中国（鄂州）跨境电商产业园-564（自主申报）')
    other=rec('H',company_address='湖北省鄂州市临空经济区将军大道88号中国（鄂州）跨境电商产业园--568（自主申报）')
    results=run(now,[other])
    assert results['N-C02'].status == 'HIT'
    assert results['N-C04'].status == 'NOT_HIT'


def test_phone_counts_distinct_people_not_same_person_roles():
    now=rec(agent_id='P1234567', legal_person_id='P1234567', legal_person_phone='13800000001')
    assert run(now,[rec('H',agent_id='P1234567', legal_person_id='P1234567',legal_person_phone='13800000001')])['N-A02'].status == 'NOT_HIT'
    assert run(now,[rec('H',legal_person_id='OTHER',legal_person_phone='13800000001')])['N-A02'].status == 'HIT'


def test_each_operator_has_independent_findings_and_reciprocal_cross_roles():
    now=rec(operator_request_state='REQUESTED', operators=[
        OperatorApplicant(sequence=1,name='甲',person_id='OP1',phone='13900000001'),
        OperatorApplicant(sequence=2,name='乙',person_id='OP2',phone='13900000002')])
    other=rec('H',legal_person_id='OP2',operators=[OperatorApplicant(sequence=1,person_id='E1234567')])
    results=run(now,[other])
    findings=results['N-O03'].stage_findings
    assert [(f.subject_ref,f.status.value) for f in findings] == [('operator:1','NOT_HIT'),('operator:2','HIT')]
    assert results['N-O03'].evidence[0]['related_applications'][0]['application_no'] == 'H'
    assert all(r.status == 'NOT_APPLICABLE' for k,r in run(rec(),[]).items() if k.startswith('N-O'))


def test_missing_identity_is_not_matched_by_same_name():
    result=run(rec(agent_id='', agent_name='同名'),[rec('H',agent_id='',agent_name='同名')])['N-A01']
    assert result.status == 'NOT_EVALUATED'


@pytest.mark.parametrize('raw,expected',[
    ('湖北省 荆州市 沙市区 湖北省荆州市沙市区测试路1号','湖北省荆州市沙市区'),
    ('湖北省 省辖市（县、区） 仙桃市 湖北省仙桃市测试路1号','湖北省仙桃市'),
    ('湖北省 省辖市（县、区） 潜江市 潜江经济开发区','湖北省潜江市'),
    ('湖北省 武汉市 武汉市 湖北省武汉市江夏区测试路1号','湖北省武汉市江夏区'),
    ('湖北省 武汉市 武汉市 测试路1号',''),
])
def test_region_parsing_uses_real_county_names_and_direct_cities(raw,expected):
    assert address_region(raw)==expected


def test_shared_address_keeps_building_and_ignores_unit_and_room():
    from card_audit.rules import shared_address
    first=shared_address('湖北省武汉市洪山区测试路88号3栋2单元2903')
    assert first==shared_address('湖北省武汉市洪山区测试路88号3栋1单元1201')
    assert first!=shared_address('湖北省武汉市洪山区测试路88号4栋1单元1201')


def test_cross_company_identity_required_for_reciprocal_roles():
    current=rec(unified_social_credit_code='',operator_request_state='REQUESTED',
        operators=[OperatorApplicant(sequence=1,person_id='OP1')])
    other=rec('H',legal_person_id='OP1',operators=[OperatorApplicant(sequence=1,person_id='E1234567')])
    assert run(current,[other])['N-O03'].status=='NOT_EVALUATED'


def test_exact_address_does_not_merge_distinct_building_numbers():
    current=rec(company_address='湖北省武汉市洪山区测试路1-23号')
    other=rec('H',company_address='湖北省武汉市洪山区测试路123号')
    assert run(current,[other])['N-C04'].status=='NOT_HIT'
