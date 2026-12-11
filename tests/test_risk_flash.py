"""快闪型企业: the decision function, the builders and the settings (no database or web app involved)."""
import json
from datetime import date, datetime

import pytest

from card_audit.models import BusinessType, RequestedCardType
from card_audit.risk_analytics import builders, flash, schema
from card_audit.risk_analytics.common import normalize_date, to_date
from test_new_rules import rec

TODAY = date(2026, 12, 7)


def P(t=180, today=TODAY, **k):
    return flash.Params(since=date(2026, 1, 1), threshold_days=t, today=today, **k)


def T(start, cards=()):
    return dict(latest_apply_at=start + 'T10:00:00', latest_card_nos_json=json.dumps(list(cards)))


def C(at, status='已处理', cards=(), no='X1'):
    return dict(application_no=no, application_status=status, cancel_at=at + 'T09:00:00' if at else None, cancel_time_source='CANCEL_CARD_TIME',
                card_nos_json=json.dumps(list(cards)))


def S(fetched='2026-12-01', cancelled=0, at=None, raw='存续'):
    return dict(fetched_at=fetched, is_cancelled=cancelled, qcc_cancel_at=at, status_raw=raw, cancel_date_missing=int(bool(cancelled and not at)))


CASES = [
    ('gap equal to the threshold is not flash (strictly less)', T('2026-03-01'), [C('2026-08-28')], None, P(180), 'LATE'),
    ('gap one day under the threshold is flash', T('2026-03-01'), [C('2026-08-27')], None, P(180), 'FLASH'),
    ('a cancellation before the start belongs to an older card', T('2026-03-01'), [C('2026-02-01')], S(), P(180), 'NORMAL'),
    ('no cancel order, alive at Qichacha after the window', T('2026-03-01'), [], S('2026-12-01'), P(180), 'NORMAL'),
    ('no cancel order and never checked', T('2026-03-01'), [], None, P(180), 'UNVERIFIED'),
    ('still inside the observation window', T('2026-11-01'), [], None, P(180), 'OBSERVING'),
    ('checked before the window ended proves nothing', T('2026-03-01'), [], S('2026-05-01'), P(180), 'UNVERIFIED'),
    ('only Qichacha says cancelled soon after', T('2026-03-01'), [], S('2026-12-01', 1, '2026-04-20', '注销'), P(180), 'FLASH'),
    ('both sources', T('2026-03-01'), [C('2026-04-20')], S('2026-12-01', 1, '2026-05-02', '注销'), P(180), 'FLASH'),
    ('Qichacha cancelled before the application: data anomaly', T('2026-03-01'), [], S('2026-12-01', 1, '2026-02-10', '注销'), P(180), 'ANOMALY'),
    ('cancelled at Qichacha without a date', T('2026-03-01'), [], S('2026-12-01', 1, None, '注销'), P(180), 'UNVERIFIED'),
    ('a cancel order still being processed does not count', T('2026-03-01'), [C('2026-04-01', '受理中')], S(), P(180), 'NORMAL'),
    ('cancel order for another card is ignored', T('2026-03-01', ['A1']), [C('2026-04-01', cards=['OLD9'])], S(), P(180), 'NORMAL'),
    ('cancel order for the newest card counts', T('2026-03-01', ['A1']), [C('2026-04-01', cards=['A1'])], S(), P(180), 'FLASH'),
    ('cancel order without card numbers matches the company', T('2026-03-01', ['A1']), [C('2026-04-01')], S(), P(180), 'FLASH'),
    ('a smaller threshold turns the same company into LATE', T('2026-03-01'), [C('2026-04-20')], None, P(30), 'LATE'),
    ('earliest valid of several cancel orders', T('2026-03-01'), [C('2026-02-01'), C('2026-09-30'), C('2026-04-10')], None, P(180), 'FLASH'),
    ('cancelled the same day', T('2026-03-01'), [C('2026-03-01')], None, P(180), 'FLASH'),
    ('company-level matching overrides card numbers', T('2026-03-01', ['A1']), [C('2026-04-01', cards=['OLD9'])], S(), P(180, card_match='COMPANY'), 'FLASH'),
    ('strict matching needs the card to match', T('2026-03-01', ['A1']), [C('2026-04-01')], S(), P(180, card_match='STRICT'), 'NORMAL'),
]


@pytest.mark.parametrize('name,timeline,cancels,status,params,expected', CASES, ids=[c[0] for c in CASES])
def test_classification(name, timeline, cancels, status, params, expected):
    assert flash.classify(timeline, cancels, status, params)['state'] == expected


def test_gap_sources_and_event_date_take_the_earliest_hit():
    r = flash.classify(T('2026-03-01'), [C('2026-04-20')], S('2026-12-01', 1, '2026-05-02', '注销'), P(180))
    assert r['gap'] == 50 and r['sources'] == ['CANCEL_ORDER', 'QCC'] and r['event_at'] == date(2026, 4, 20)
    only_qcc = flash.classify(T('2026-03-01'), [C('2026-09-30')], S('2026-12-01', 1, '2026-04-20', '注销'), P(180))
    assert only_qcc['sources'] == ['QCC'] and only_qcc['gap'] == 50, 'a late cancel order must not be credited as a flash source'


def test_observation_boundary_and_unverified_reasons():
    assert flash.classify(T('2026-06-10'), [], None, P(180, today=date(2026, 12, 6)))['state'] == 'OBSERVING'
    assert flash.classify(T('2026-06-10'), [], None, P(180, today=date(2026, 12, 7)))['reason'] == 'NOT_CHECKED'
    assert flash.classify(T('2026-03-01'), [], S('2026-05-01'), P(180))['reason'] == 'CHECKED_BEFORE_WINDOW_END'
    assert flash.classify(T('2026-03-01'), [], S('2026-12-01', 1, None, '注销'), P(180))['reason'] == 'CANCEL_DATE_MISSING'


def results_for(rows, p=None):
    p = p or P(180)
    out = []
    for t, cancels, status in rows:
        out.append(dict(timeline=t | dict(credit_code='C%d' % len(out), company_name='公司', latest_application_no='N', first_apply_at=t['latest_apply_at'],
                                          first_application_no='N0', latest_card_types='LEGAL', application_count=1),
                        status=status, all_cancels=cancels, **flash.classify(t, cancels, status, p)))
    return out, p


def test_rate_counts_only_companies_that_can_be_judged():
    results, p = results_for([(T('2026-03-01'), [C('2026-04-20')], None), (T('2026-03-01'), [], S()), (T('2026-03-01'), [], None),
                              (T('2026-11-20'), [], None), (T('2026-03-01'), [C('2026-09-30')], None)])
    s = flash.summarize(results, p, 0.6)
    assert s['counts'] == dict(flash=1, observing=1, unverified=1, late=1, normal=1, anomaly=0)
    assert s['decidable'] == 3 and s['flash_rate'] == pytest.approx(1 / 3)
    assert s['coverage']['qcc_checked'] == 1 and s['coverage']['rate_reliable'] is False
    assert s['flash_sources'] == dict(cancel_order_only=1, qcc_only=0, both=0)
    assert flash.summarize([], p, 0.6)['flash_rate'] is None


def test_trend_by_cancel_month_and_by_start_month():
    results, p = results_for([(T('2026-03-01'), [C('2026-04-20')], None), (T('2026-03-15'), [C('2026-04-25')], None), (T('2026-05-01'), [C('2026-06-01')], None)])
    by_cancel = {r['month']: r['flash'] for r in flash.trend(results, p, 'cancel')}
    assert by_cancel['2026-04'] == 2 and by_cancel['2026-06'] == 1 and by_cancel['2026-05'] == 0
    assert list(by_cancel)[0] == '2026-01' and list(by_cancel)[-1] == '2026-12'
    by_start = {r['month']: r for r in flash.trend(results, p, 'start')}
    assert by_start['2026-03']['flash'] == 2 and by_start['2026-03']['flash_rate'] == 1.0 and by_start['2026-02']['flash_rate'] is None


def test_distribution_bins_follow_the_threshold():
    results, p = results_for([(T('2026-03-01'), [C('2026-03-11')], None), (T('2026-03-01'), [C('2026-09-30')], None)], P(60))
    d = flash.distribution(results, p)
    assert d['bin_width'] == 10 and len(d['bins']) == 12
    assert d['bins'][1]['count'] == 1 and d['bins'][1]['is_flash'] and not d['bins'][6]['is_flash']
    assert flash.distribution(results, P(180))['bin_width'] == 30 and flash.distribution(results, P(400))['bin_width'] == 60


def test_listing_filters_sorts_and_pages():
    results, p = results_for([(T('2026-03-01'), [C('2026-04-20')], None), (T('2026-03-01'), [C('2026-03-05')], None), (T('2026-03-01'), [], None)])
    items, total = flash.listing(results, 'FLASH', 'ALL', '', 'gap', 1, 10)
    assert total == 2 and [i['gap_days'] for i in items] == [4, 50]
    assert flash.listing(results, 'ALL', 'ALL', '', 'gap', 1, 2)[1] == 3 and len(flash.listing(results, 'ALL', 'ALL', '', 'gap', 2, 2)[0]) == 1
    assert flash.listing(results, 'ALL', 'QCC', '', 'gap', 1, 10)[1] == 0
    assert flash.listing(results, 'ALL', 'CANCEL', '', 'gap', 1, 10)[1] == 2


# ---------------------------------------------------------------- builders
def test_dates_are_read_the_way_qichacha_and_the_business_system_write_them():
    assert normalize_date('2026-05-30') == normalize_date('2026-05-30 00:00:00') == normalize_date('2026/05/30') == '2026-05-30'
    assert normalize_date('2026年5月30日') == normalize_date('20260530') == '2026-05-30'
    assert normalize_date('2026-05-30T20:00:00+00:00') == '2026-05-31', 'an aware timestamp is converted to the Beijing day'
    for bad in (None, '', '  ', 'abc', '2026-13-45', 0, {}):
        assert normalize_date(bad) is None
    assert to_date(datetime(2026, 5, 30, 23, 59)) == date(2026, 5, 30)


def test_timeline_uses_the_latest_successful_new_application():
    rows = builders.build_timeline([
        rec('N1', unified_social_credit_code='c1', application_time=datetime(2026, 1, 15), requested_card_types=[RequestedCardType.LEGAL]),
        rec('N2', unified_social_credit_code=' C1 ', application_time=datetime(2026, 3, 1), legal_card_no='L1', operator_card_no='O1',
            requested_card_types=[RequestedCardType.LEGAL, RequestedCardType.OPERATOR]),
        rec('N3', unified_social_credit_code='C1', application_time=datetime(2026, 5, 1), application_status='受理中'),
        rec('N4', unified_social_credit_code='C1', application_time=None),
        rec('N5', unified_social_credit_code='', application_time=datetime(2026, 3, 1)),
        rec('R1', unified_social_credit_code='C1', business_type=BusinessType.REPLACE, application_time=datetime(2026, 8, 1)),
        rec('T1', unified_social_credit_code='C2', application_time=datetime(2026, 3, 1, 9)),
        rec('T2', unified_social_credit_code='C2', application_time=datetime(2026, 3, 1, 9))], ['已处理', '制卡中'])
    by = {r['credit_code']: r for r in rows}
    assert set(by) == {'C1', 'C2'}
    c1 = by['C1']
    assert c1['latest_application_no'] == 'N2' and c1['first_application_no'] == 'N1' and c1['application_count'] == 2
    assert c1['latest_card_types'] == 'LEGAL,OPERATOR' and json.loads(c1['latest_card_nos_json']) == ['L1', 'O1']
    assert by['C2']['latest_application_no'] == 'T2', 'ties go to the larger application number'
    assert builders.build_timeline([rec('X', application_status='制卡中')], ['已处理']) == []


def test_cancellations_pick_the_time_that_counts_and_remember_where_it_came_from():
    settings = {'cancel_time_fallback': 'APPLICATION_TIME'}
    records = [rec('K1', business_type=BusinessType.CANCEL, cancellation_time=datetime(2026, 4, 1), application_time=datetime(2026, 4, 3)),
               rec('K2', business_type=BusinessType.CANCEL, cancellation_time=None, application_time=datetime(2026, 4, 3)),
               rec('K3', business_type=BusinessType.CANCEL, cancellation_time=None, application_time=None),
               rec('K4', business_type=BusinessType.CANCEL, unified_social_credit_code=''), rec('N9')]
    rows = {r['application_no']: r for r in builders.build_cancellations(records, settings)}
    assert set(rows) == {'K1', 'K2', 'K3'}
    assert rows['K1']['cancel_at'].startswith('2026-04-01') and rows['K1']['cancel_time_source'] == 'CANCEL_CARD_TIME'
    assert rows['K2']['cancel_at'].startswith('2026-04-03') and rows['K2']['cancel_time_source'] == 'APPLICATION_TIME'
    assert rows['K3']['cancel_at'] is None and rows['K3']['cancel_time_source'] == 'NONE'
    strict = {r['application_no']: r for r in builders.build_cancellations(records, {'cancel_time_fallback': 'NONE'})}
    assert strict['K2']['cancel_at'] is None


def test_status_facts_recognise_cancellation_like_the_audit_rule_does():
    def row(status, info=None, fetched='2026-12-01T00:00:00+00:00'):
        profile = {'Status': status} | ({'RevokeInfo': info} if info is not None else {})
        return dict(credit_code='c1', company_name='甲', registration_status=status, profile_json=json.dumps(profile), profile_fetched_at=fetched,
                    last_attempt_at=fetched, last_attempt_complete=1)
    cases = [('注销', True), ('注销（简易注销）', True), ('注销(简易注销)', True), ('吊销，未注销', False), ('存续（在营、开业、在册）', False),
             ('注销申请中', False), ('', False)]
    for status, cancelled in cases:
        assert builders.build_status_facts([row(status)])[0]['is_cancelled'] == int(cancelled), status
    ok = builders.build_status_facts([row('注销', {'CancelDate': '2026-05-30 00:00:00', 'RevokeDate': '2026-05-01'})])[0]
    assert ok['qcc_cancel_at'] == '2026-05-30' and ok['qcc_revoke_at'] == '2026-05-01' and ok['cancel_date_missing'] == 0 and ok['credit_code'] == 'C1'
    for odd in (None, [], 'x', {'CancelDate': None}, {'CancelDate': '不详'}, {}):
        fact = builders.build_status_facts([row('注销', odd)])[0]
        assert fact['qcc_cancel_at'] is None and fact['cancel_date_missing'] == 1
    broken = dict(row('注销'), profile_json='not json')
    assert builders.build_status_facts([broken])[0]['cancel_date_missing'] == 1
    never = builders.build_status_facts([dict(row('', None), profile_fetched_at='', registration_status='')])[0]
    assert never['fetched_at'] == ''


def test_daily_counts_only_use_the_six_volume_statuses():
    rows = builders.build_daily_counts([rec('A', application_time=datetime(2026, 9, 1, 8)), rec('B', application_time=datetime(2026, 9, 1, 20)),
                                        rec('C', application_status='暂存'), rec('D', application_time=None)])
    assert rows == [('NEW', '2026-09-01', '已处理', 2)]


# ---------------------------------------------------------------- settings
def test_settings_validate_and_fill_defaults(tmp_path):
    import sqlite3
    c = sqlite3.connect(tmp_path / 's.db')
    c.row_factory = sqlite3.Row
    schema.ensure_schema(c)
    schema.ensure_schema(c)                                    # idempotent
    s = schema.read_settings(c, date(2026, 12, 7))
    assert s['flash_threshold_days'] == 180 and s['flash_since'] == '2025-12-07' and s['flash_since_pinned'] is False
    schema.write_settings(c, {'flash_threshold_days': 90, 'flash_since': '2026-03-01', 'cancel_statuses': ['已处理', '已处理', ' 退单 ']})
    s = schema.read_settings(c, date(2026, 12, 7))
    assert s['flash_threshold_days'] == 90 and s['flash_since'] == '2026-03-01' and s['flash_since_pinned'] and s['cancel_statuses'] == ['已处理', '退单']
    bad = [{'flash_threshold_days': 0}, {'flash_threshold_days': 721}, {'flash_threshold_days': '90'}, {'flash_threshold_days': True}, {'flash_since': 'x'},
           {'cancel_statuses': []}, {'new_card_statuses': ['']}, {'cancel_match_mode': 'X'}, {'cancel_time_fallback': 'X'}, {'rate_min_coverage': 2}, {'unknown': 1}]
    for values in bad:
        with pytest.raises(ValueError):
            schema.write_settings(c, values)
    assert schema.build_settings_hash(s) == schema.build_settings_hash(s | {'flash_threshold_days': 7}), 'only build-time settings change the hash'
    assert schema.build_settings_hash(s) != schema.build_settings_hash(s | {'cancel_statuses': ['已处理', '退单', '受理中']})
