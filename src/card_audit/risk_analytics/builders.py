"""Rebuild the company-level fact tables from the business records and the enterprise cache.

Each builder is a pure function (records in, row dicts out) so it can be tested without a database."""
from __future__ import annotations

import json
from datetime import datetime, UTC

from card_audit.data_sources.spider import VOLUME_STATUSES
from card_audit.models import BusinessType
from card_audit.risk_analytics.common import CANCELLED_STATUS, credit_key, iso, normalize_date


def _now() -> str:
    return datetime.now(UTC).isoformat()


def card_numbers(record) -> list[str]:
    numbers = {record.legal_card_no, record.operator_card_no, *[o.card_no for o in record.operators]}
    return sorted(n for n in numbers if n)


def build_timeline(records, new_card_statuses) -> list[dict]:
    """One row per company: its first and latest successful 新办 card application. The latest one is the 快闪 start."""
    groups: dict[str, list] = {}
    for r in records:
        if r.business_type != BusinessType.NEW or r.application_status not in new_card_statuses or not r.application_time:
            continue
        code = credit_key(r.unified_social_credit_code)
        if code:
            groups.setdefault(code, []).append(r)
    now, rows = _now(), []
    for code, items in groups.items():
        items.sort(key=lambda r: (r.application_time, r.application_no))      # ties: the larger application number is "latest"
        first, latest = items[0], items[-1]
        rows.append(dict(credit_code=code, company_name=latest.company_name or first.company_name,
            first_apply_at=iso(first.application_time), first_application_no=first.application_no,
            latest_apply_at=iso(latest.application_time), latest_application_no=latest.application_no,
            latest_card_types=','.join(c.value for c in latest.requested_card_types),
            latest_card_nos_json=json.dumps(card_numbers(latest)), application_count=len(items), computed_at=now))
    return rows


def build_cancellations(records, settings) -> list[dict]:
    """Every 注销 application of a company, with the time that counts as "when the card was cancelled"."""
    now, rows = _now(), []
    for r in records:
        if r.business_type != BusinessType.CANCEL:
            continue
        code = credit_key(r.unified_social_credit_code)
        if not code:
            continue
        if r.cancellation_time:
            at, source = r.cancellation_time, 'CANCEL_CARD_TIME'
        elif settings['cancel_time_fallback'] == 'APPLICATION_TIME' and r.application_time:
            at, source = r.application_time, 'APPLICATION_TIME'
        else:
            at, source = None, 'NONE'
        rows.append(dict(application_no=r.application_no, credit_code=code, company_name=r.company_name,
            application_status=r.application_status, applied_at=iso(r.application_time), cancel_card_at=iso(r.cancellation_time),
            cancel_at=iso(at), cancel_time_source=source, card_nos_json=json.dumps(card_numbers(r)), computed_at=now))
    return rows


def build_daily_counts(records) -> list[tuple]:
    """Applications per (business, day, status) over the six volume statuses: the denominator of every coverage figure."""
    counts: dict[tuple, int] = {}
    for r in records:
        if r.application_status in VOLUME_STATUSES and r.application_time:
            key = (r.business_type.value, r.application_time.date().isoformat(), r.application_status)
            counts[key] = counts.get(key, 0) + 1
    return [(*k, n) for k, n in sorted(counts.items())]


def parse_revoke_info(profile_json: str) -> dict:
    """Qichacha's RevokeInfo block, tolerant of anything (missing, null, wrong type, odd date formats)."""
    try:
        profile = json.loads(profile_json or '{}')
    except ValueError:
        return {}
    info = profile.get('RevokeInfo') if isinstance(profile, dict) else None
    if not isinstance(info, dict):
        return {}
    return {'cancel_at': normalize_date(info.get('CancelDate')), 'revoke_at': normalize_date(info.get('RevokeDate'))}


def build_status_facts(profile_rows) -> list[dict]:
    now, rows = _now(), []
    for p in profile_rows:
        code = credit_key(p['credit_code'])
        if not code:
            continue
        status = (p.get('registration_status') or '').strip()
        cancelled = bool(CANCELLED_STATUS.fullmatch(status))
        revoke = parse_revoke_info(p.get('profile_json'))
        cancel_at = revoke.get('cancel_at')
        rows.append(dict(credit_code=code, company_name=p.get('company_name') or '', status_raw=status, is_cancelled=int(cancelled),
            qcc_cancel_at=cancel_at, qcc_revoke_at=revoke.get('revoke_at'), cancel_date_missing=int(cancelled and not cancel_at),
            fetched_at=p.get('profile_fetched_at') or '', last_attempt_at=p.get('last_attempt_at') or '',
            last_attempt_complete=int(bool(p.get('last_attempt_complete'))), computed_at=now))
    return rows


def replace_rows(connection, table: str, rows: list[dict] | list[tuple], columns: list[str] | None = None) -> int:
    """Swap a whole derived table inside the caller's transaction (readers never see a half-built table)."""
    connection.execute(f'DELETE FROM {table}')
    if not rows:
        return 0
    if isinstance(rows[0], dict):
        columns = list(rows[0])
        values = [tuple(r[c] for c in columns) for r in rows]
    else:
        values = rows
    marks = ','.join('?' * len(columns))
    connection.executemany(f'INSERT INTO {table} ({",".join(columns)}) VALUES ({marks})', values)
    return len(values)
