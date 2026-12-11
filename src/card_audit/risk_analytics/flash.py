"""快闪型企业: a company whose card was cancelled very soon after its latest 新办 card application.

Start  = the company's latest successful 新办 application date (company_card_timeline.latest_apply_at).
Cancel = the earliest cancel date that is not before the start, from either source:
         ① a 注销 application (company_cancellations.cancel_at), ② Qichacha registration status 注销 (enterprise_status_facts.qcc_cancel_at).
Flash  = a gap strictly smaller than the threshold in days. Dates only; times of day are ignored."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta

from card_audit.risk_analytics.common import month_range, to_date

STATES = ('FLASH', 'OBSERVING', 'UNVERIFIED', 'LATE', 'NORMAL', 'ANOMALY')
STATE_LABELS = {'FLASH': '快闪型', 'OBSERVING': '观察期内', 'UNVERIFIED': '待核验', 'LATE': '已注销·超阈值', 'NORMAL': '正常', 'ANOMALY': '数据异常'}
SOURCE_LABELS = {'CANCEL_ORDER': '注销单', 'QCC': '企查查'}
REASONS = {'NOT_CHECKED': '无注销单，企查查未核验，无法判定', 'CHECKED_BEFORE_WINDOW_END': '企查查核验时间早于观察期结束，需重新核验',
           'CANCEL_DATE_MISSING': '企查查显示已注销，但注销日期缺失'}


@dataclass(frozen=True)
class Params:
    since: date
    threshold_days: int
    today: date
    cancel_statuses: tuple = ('已处理',)
    card_match: str = 'AUTO'

    def key(self):
        return (self.since.isoformat(), self.threshold_days, self.today.isoformat(), self.cancel_statuses, self.card_match)


def _cards(text) -> set:
    try:
        return set(json.loads(text or '[]'))
    except ValueError:
        return set()


def pick_cancel(timeline, cancels, p):
    """Returns (chosen cancel row or None, rows with the reason each unused one was ignored)."""
    start = to_date(timeline['latest_apply_at'])
    new_cards, best, notes = _cards(timeline['latest_card_nos_json']), None, []
    for c in cancels:
        reason = None
        at = to_date(c['cancel_at'])
        if c['application_status'] not in p.cancel_statuses:
            reason = '注销单状态不是「已注销」口径内的状态'
        elif at is None:
            reason = '注销单没有可用的注销时间'
        elif at < start:
            reason = '注销早于最新新办申请，对应更早的卡'
        else:
            cards = _cards(c['card_nos_json'])
            if p.card_match != 'COMPANY' and cards and new_cards and not (cards & new_cards):
                reason = '注销单的卡号不是最新新办申请的卡'
            elif p.card_match == 'STRICT' and not (cards & new_cards):
                reason = '严格匹配模式下卡号未命中'
        notes.append((c, reason))
        if reason is None and (best is None or at < to_date(best['cancel_at'])):
            best = c
    return best, notes


def classify(timeline, cancels, status, p) -> dict:
    start = to_date(timeline['latest_apply_at'])
    gaps, anomaly, qcc_note = [], False, None
    chosen, notes = pick_cancel(timeline, cancels, p)
    if chosen:
        at = to_date(chosen['cancel_at'])
        gaps.append(dict(source='CANCEL_ORDER', gap=(at - start).days, at=at))
    checked = bool(status and status['fetched_at'])
    cancelled = checked and bool(status['is_cancelled'])
    if cancelled and status['qcc_cancel_at']:
        q = to_date(status['qcc_cancel_at'])
        gap = (q - start).days
        if gap >= 0:
            gaps.append(dict(source='QCC', gap=gap, at=q))
        else:
            anomaly, qcc_note = True, f'企查查注销日期 {q.isoformat()} 早于最新新办申请 {start.isoformat()}，视为数据异常，不计入快闪'
    out = dict(gaps=gaps, notes=notes, chosen=chosen, qcc_note=qcc_note, checked=checked, cancelled=cancelled)
    hits = [g for g in gaps if g['gap'] < p.threshold_days]
    if hits:
        return out | dict(state='FLASH', gap=min(g['gap'] for g in hits), sources=sorted({g['source'] for g in hits}),
                          event_at=min(g['at'] for g in hits), reason=None)
    if anomaly:
        return out | dict(state='ANOMALY', gap=None, sources=[], event_at=None, reason=None)
    if gaps:
        return out | dict(state='LATE', gap=min(g['gap'] for g in gaps), sources=sorted({g['source'] for g in gaps}), event_at=None, reason=None)
    if cancelled and not status['qcc_cancel_at']:
        return out | dict(state='UNVERIFIED', gap=None, sources=[], event_at=None, reason='CANCEL_DATE_MISSING')
    if (p.today - start).days < p.threshold_days:
        return out | dict(state='OBSERVING', gap=None, sources=[], event_at=None, reason=None)
    if not checked:
        return out | dict(state='UNVERIFIED', gap=None, sources=[], event_at=None, reason='NOT_CHECKED')
    if to_date(status['fetched_at']) < start + timedelta(days=p.threshold_days):
        return out | dict(state='UNVERIFIED', gap=None, sources=[], event_at=None, reason='CHECKED_BEFORE_WINDOW_END')
    return out | dict(state='NORMAL', gap=None, sources=[], event_at=None, reason=None)


def evaluate(connection, p: Params) -> list[dict]:
    """Classify every company whose latest 新办 application is on or after ``p.since``."""
    timeline = connection.execute('SELECT * FROM company_card_timeline WHERE substr(latest_apply_at,1,10)>=?', (p.since.isoformat(),)).fetchall()
    cancels: dict[str, list] = {}
    for row in connection.execute('SELECT * FROM company_cancellations'):
        cancels.setdefault(row['credit_code'], []).append(row)
    statuses = {r['credit_code']: r for r in connection.execute('SELECT * FROM enterprise_status_facts')}
    results = []
    for t in timeline:
        status = statuses.get(t['credit_code'])
        results.append(dict(timeline=t, status=status, all_cancels=cancels.get(t['credit_code'], []),
                            **classify(t, cancels.get(t['credit_code'], []), status, p)))
    return results


# ---------------------------------------------------------------- views over an evaluation
def _card_types(t):
    return [c for c in (t['latest_card_types'] or '').split(',') if c]


def row_view(r) -> dict:
    t, s, chosen = r['timeline'], r['status'], r['chosen']
    return dict(credit_code=t['credit_code'], company_name=t['company_name'], start_at=t['latest_apply_at'][:10],
        start_application_no=t['latest_application_no'], card_types=_card_types(t), application_count=t['application_count'],
        cancel_order=dict(application_no=chosen['application_no'], at=chosen['cancel_at'][:10] if chosen['cancel_at'] else None,
                          source=chosen['cancel_time_source'], status=chosen['application_status']) if chosen else None,
        qcc=dict(checked=r['checked'], status=(s['status_raw'] if s else ''), is_cancelled=bool(s and s['is_cancelled']),
                 cancel_at=(s['qcc_cancel_at'] if s else None), fetched_at=(s['fetched_at'] or None) if s else None,
                 cancel_date_missing=bool(s and s['cancel_date_missing'])),
        gap_days=r['gap'], sources=r['sources'], state=r['state'], state_label=STATE_LABELS[r['state']], unverified_reason=r['reason'],
        event_at=r['event_at'].isoformat() if r['event_at'] else None)


def summarize(results, p: Params, min_coverage: float) -> dict:
    counts = {s.lower(): 0 for s in STATES}
    for r in results:
        counts[r['state'].lower()] += 1
    flash = [r for r in results if r['state'] == 'FLASH']
    both = sum(1 for r in flash if len(r['sources']) == 2)
    only_cancel = sum(1 for r in flash if r['sources'] == ['CANCEL_ORDER'])
    decidable = counts['flash'] + counts['late'] + counts['normal']
    scope = len(results)
    checked = sum(1 for r in results if r['checked'])
    return dict(params=dict(since=p.since.isoformat(), threshold_days=p.threshold_days, today=p.today.isoformat()),
        scope_companies=scope, counts=counts,
        flash_sources=dict(cancel_order_only=only_cancel, qcc_only=len(flash) - both - only_cancel, both=both),
        decidable=decidable, flash_rate=(counts['flash'] / decidable) if decidable else None,
        coverage=dict(qcc_checked=checked, qcc_checked_rate=(checked / scope) if scope else 0.0,
                      with_cancel_order=sum(1 for r in results if r['chosen']),
                      rate_reliable=bool(scope) and (checked / scope) >= min_coverage, rate_min_coverage=min_coverage))


def trend(results, p: Params, basis: str) -> list[dict]:
    months = month_range(p.since, p.today)
    if basis == 'cancel':
        out = {m: dict(month=m, flash=0) for m in months}
        for r in results:
            if r['state'] == 'FLASH' and r['event_at'].strftime('%Y-%m') in out:
                out[r['event_at'].strftime('%Y-%m')]['flash'] += 1
        return list(out.values())
    out = {m: dict(month=m, **{s.lower(): 0 for s in STATES}) for m in months}
    for r in results:
        month = r['timeline']['latest_apply_at'][:7]
        if month in out:
            out[month][r['state'].lower()] += 1
    for row in out.values():
        decidable = row['flash'] + row['late'] + row['normal']
        row['flash_rate'] = (row['flash'] / decidable) if decidable else None
    return list(out.values())


def distribution(results, p: Params) -> dict:
    t = p.threshold_days
    width = 10 if t <= 60 else 15 if t <= 120 else 30 if t <= 240 else 60
    bins = [dict(**{'from': i * width, 'to': (i + 1) * width - 1}, count=0, is_flash=i * width < t) for i in range(-(-t * 2 // width))]
    for r in results:
        if r['gaps']:
            index = min(g['gap'] for g in r['gaps']) // width
            if index < len(bins):
                bins[index]['count'] += 1
    return dict(bin_width=width, bins=bins, threshold_days=t)


def listing(results, state='ALL', source='ALL', query='', sort='gap', page=1, page_size=10):
    rows = [r for r in results if state in ('', 'ALL') or r['state'] == state]
    if source in ('CANCEL', 'QCC', 'BOTH'):
        wanted = {'CANCEL': ['CANCEL_ORDER'], 'QCC': ['QCC'], 'BOTH': ['CANCEL_ORDER', 'QCC']}[source]
        rows = [r for r in rows if r['sources'] == wanted]
    needle = (query or '').strip().lower()
    if needle:
        rows = [r for r in rows if needle in f"{r['timeline']['company_name']} {r['timeline']['credit_code']}".lower()]
    rows.sort(key=lambda r: r['timeline']['latest_apply_at'], reverse=True)          # newest start first (tie-break)
    if sort != 'start_desc':
        rows.sort(key=lambda r: (r['gap'] is None, r['gap'] if r['gap'] is not None else 0))   # then smallest gap first (stable)
    total, start = len(rows), max(page - 1, 0) * page_size
    return [row_view(r) for r in rows[start:start + page_size]], total


def detail(result, p: Params) -> dict:
    t, s = result['timeline'], result['status']
    start = to_date(t['latest_apply_at'])
    lines = []
    for c, reason in result['notes']:
        at = to_date(c['cancel_at'])
        lines.append(dict(source='CANCEL_ORDER', ref=c['application_no'], at=at.isoformat() if at else None, status=c['application_status'],
            time_source=c['cancel_time_source'], gap_days=(at - start).days if at else None, used=reason is None, ignored_reason=reason,
            within_threshold=reason is None and (at - start).days < p.threshold_days))
    if s and s['fetched_at']:
        q = to_date(s['qcc_cancel_at']) if s['qcc_cancel_at'] else None
        lines.append(dict(source='QCC', ref=s['status_raw'], at=q.isoformat() if q else None, status=s['status_raw'], time_source='RevokeInfo.CancelDate',
            gap_days=(q - start).days if q else None, used=bool(s['is_cancelled'] and q and q >= start),
            ignored_reason=(result['qcc_note'] or ('企查查登记状态不是注销' if not s['is_cancelled'] else '企查查未给出注销日期')) if not (s['is_cancelled'] and q and q >= start) else None,
            within_threshold=bool(s['is_cancelled'] and q and 0 <= (q - start).days < p.threshold_days)))
    view = row_view(result)
    return dict(company=view, first_apply_at=t['first_apply_at'][:10], first_application_no=t['first_application_no'],
        threshold_days=p.threshold_days, calculation=lines, reason_text=REASONS.get(result['reason']) if result['reason'] else None)
