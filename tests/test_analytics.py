from datetime import date
from card_audit.analytics import build_statistics
from card_audit.models import BusinessType
from test_new_rules import rec
from test_workflows import client_for
from types import SimpleNamespace
from datetime import datetime
from card_audit.review_state import application_fingerprint,review_freshness


def test_statistics_six_status_denominator_success_and_districts():
    rows=[rec('1',application_status='已处理'),rec('2',application_status='制卡中'),
          rec('3',application_status='退单'),rec('4',application_status='暂存'),
          rec('5',business_type=BusinessType.CANCEL,application_status='已处理',
              company_address_region='广东省深圳市南山区测试路1号')]
    stats=build_statistics(rows,[],date(2026,9,1),date(2026,9,30))
    assert stats['overview'][0]['applications']==3
    assert stats['overview'][0]['completed']==1
    assert stats['overview'][0]['success']==2
    assert round(stats['overview'][0]['completion_rate'],2)==33.33
    assert stats['trend'][0]['applications']==4
    assert stats['trend'][0]['success']==3
    assert stats['regions'][0]['region']=='湖北省武汉市洪山区'
    assert stats['other_provinces']['applications']==1
    assert len(stats['overview'])==4


def test_industry_local_profiles_unique_applications_companies_and_filters():
    company='914201000000000001'
    rows=[rec('A',unified_social_credit_code=company),rec('A',unified_social_credit_code=company),
          rec('B',unified_social_credit_code=company.lower(),application_status='制卡中'),
          rec('C',unified_social_credit_code=company,business_type=BusinessType.CANCEL),
          rec('U',unified_social_credit_code='914201000000000002'),
          rec('EMPTY',unified_social_credit_code=''),
          rec('EXCLUDED',unified_social_credit_code=company,application_status='暂存'),
          rec('OLD',unified_social_credit_code=company,application_time=datetime(2025,9,1))]
    profiles={company:{'industry_code':'M','industry_name':'科学研究和技术服务业',
                       'profile_fetched_at':'2026-09-11T00:00:00+00:00','last_attempt_complete':True}}
    stats=build_statistics(rows,[],date(2026,9,1),date(2026,9,30),enterprise_profiles=profiles)
    group=stats['industries'][0];coverage=stats['industry_coverage']
    assert group['applications']==3 and group['companies']==1 and group['success']==3
    assert group['share']==60
    assert coverage['known_applications']==3 and coverage['unknown_applications']==2
    assert coverage['coverage_rate']==60 and coverage['missing_code_applications']==1
    assert group['applications']+coverage['unknown_applications']==stats['totals']['applications']
    filtered=build_statistics(rows,[],date(2026,9,1),date(2026,9,30),BusinessType.NEW,profiles)
    assert filtered['industries'][0]['applications']==2
    empty=build_statistics(rows,[],date(2026,10,1),date(2026,10,31),enterprise_profiles=profiles)
    assert empty['industries']==[] and empty['industry_coverage']['coverage_rate']==0


def test_industry_no_local_data_does_not_report_demo_data(tmp_path):
    with client_for(tmp_path) as client:
        def forbidden(*args,**kwargs):raise AssertionError('Analytics attempted an external request')
        client.app.state.qcc_client.query=forbidden
        result=client.get('/api/analytics',params={'date_from':'2026-09-01','date_to':'2026-09-30'}).json()
        assert result['industries']==[]
        assert result['industry_coverage']['unknown_applications']==3
        report=client.post('/api/analytics/report',json={'date_from':'2026-09-01','date_to':'2026-09-30'}).json()
        assert '待补齐3单' in report['report']


def test_analytics_real_api_report_pdf_and_filter_errors(tmp_path):
    with client_for(tmp_path) as client:
        stats=client.get('/api/analytics',params={'date_from':'2026-09-01','date_to':'2026-09-30'})
        assert stats.status_code==200
        assert stats.json()['overview'][0]['applications']==3
        assert client.get('/api/analytics',params={'date_from':'2026-10-01','date_to':'2026-09-01'}).status_code==422
        report=client.post('/api/analytics/report',json={'date_from':'2026-09-01','date_to':'2026-09-30'})
        assert report.status_code==200
        assert '3' in report.json()['report']
        pdf=client.get('/api/analytics/report/'+report.json()['report_id']+'.pdf')
        assert pdf.status_code==200
        assert pdf.content.startswith(b'%PDF')
        assert len(pdf.content)>1000


def test_high_risk_counts_only_latest_review_once_per_business_application():
    reviews=[SimpleNamespace(business_type=BusinessType.NEW,application_no='ONE',risk_level='HIGH',created_at=datetime(2026,9,1)),
             SimpleNamespace(business_type=BusinessType.NEW,application_no='ONE',risk_level='NONE',created_at=datetime(2026,9,2)),
             SimpleNamespace(business_type=BusinessType.NEW,application_no='TWO',risk_level='HIGH',created_at=datetime(2026,9,1)),
             SimpleNamespace(business_type=BusinessType.NEW,application_no='TWO',risk_level='HIGH',created_at=datetime(2026,9,3)),
             SimpleNamespace(business_type=BusinessType.CANCEL,application_no='ONE',risk_level='HIGH',created_at=datetime(2026,9,1))]
    records=[rec('ONE'),rec('TWO'),rec('ONE',business_type=BusinessType.CANCEL)]
    stats=build_statistics(records,reviews,date(2026,9,1),date(2026,9,30))
    assert stats['overview'][0]['high_risk']==1
    assert stats['overview'][2]['high_risk']==1


def test_statistics_joins_current_population_and_separates_review_coverage():
    original=rec('B',agent_phone='13800000000')
    changed=original.model_copy(update={'agent_phone':'13900000000'})
    records=[rec('A'),changed,rec('C'),rec('D'),rec('IGNORED',application_status='暂存'),rec('D')]
    def audit(number,risk,day,**extra):
        return SimpleNamespace(business_type=BusinessType.NEW,application_no=number,risk_level=risk,
            created_at=datetime(2026,9,day),**extra)
    reviews=[audit('A','HIGH',1,origin='SINGLE'),audit('A','NONE',2,origin='BATCH'),
        audit('B','HIGH',1,application_snapshot=original.model_dump(mode='json')),
        audit('B','NONE',3,execution_status='FAILED'),audit('C','UNKNOWN',2),
        audit('ORPHAN','HIGH',2),audit('IGNORED','HIGH',2)]
    row=build_statistics(records,reviews,date(2026,9,1),date(2026,9,30))['overview'][0]
    assert row['applications']==4
    assert row['high_risk']==1
    assert row['audited']==3 and row['unaudited']==1
    assert row['unverified']==1
    assert row['audit_coverage_rate']==75
    assert row['high_risk_needs_reaudit']==1


def test_freshness_ignores_import_locations_but_detects_business_changes():
    record=rec('A')
    imported=record.model_copy(update={'source_file':'另一个文件.xlsx','source_version':'新导入版本','source_row':999})
    assert application_fingerprint(record.model_dump(mode='json'))==application_fingerprint(imported.model_dump(mode='json'))
    audit=SimpleNamespace(application_snapshot=record.model_dump(mode='json'))
    assert review_freshness(imported,audit)['status']=='CURRENT'
    changed=record.model_copy(update={'company_address':'湖北省武汉市武昌区新地址'})
    assert review_freshness(changed,audit)['status']=='CHANGED'


def test_high_risk_application_with_unverified_stage_is_counted_in_both_metrics(tmp_path):
    with client_for(tmp_path,count=10) as client:
        for rule_id in ['B-A01','N-A01','N-A02','N-A03']:
            client.patch('/api/rules/'+rule_id,json={'enabled':False})
        result=client.post('/api/audits/single',json={'application_no':'N1'}).json()
        assert result['risk_level']=='HIGH'
        assert result['stage_results'][0]['risk_level']=='UNKNOWN'
        overview=client.get('/api/analytics').json()['overview'][0]
        assert overview['high_risk']==1
        assert overview['unverified']==1
