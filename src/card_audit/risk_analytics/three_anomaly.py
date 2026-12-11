"""三异企业: a 新办 application whose Qichacha check found 经营异常, 失信 or 被执行 records.

The source is the N-C08 evidence saved with each audit. One row per application keeps the most recent *usable* evidence,
so a later audit that did not call Qichacha (batch audits do not) can never overwrite an earlier real check."""
from __future__ import annotations

import json
from datetime import datetime, UTC

SECTIONS = ('abnormal', 'dishonest', 'enforcement')
LABELS = {'abnormal': '经营异常', 'dishonest': '失信核查', 'enforcement': '被执行核查'}
RULE_ID = 'N-C08'


def parse_evidence(evidence: dict) -> dict:
    """Registration status is deliberately ignored: a de-registered company is a 快闪 matter, not a 三异 one."""
    out = {}
    for key in SECTIONS:
        section = evidence.get(key) or {}
        out[key] = dict(hit=bool(section.get('hit')), count=len(section.get('records') or []), complete=bool(section.get('complete')))
    out['is_three_anomaly'] = any(out[k]['hit'] for k in SECTIONS)
    out['verified'] = out['is_three_anomaly'] or all(out[k]['complete'] for k in SECTIONS)
    out['check_id'] = evidence.get('check_id', '') or ''
    out['checked_at'] = evidence.get('queried_at', '') or ''
    return out


def evidence_of(audit) -> dict | None:
    for rule in audit.rule_results:
        if rule.rule_id != RULE_ID:
            continue
        for item in [*rule.evidence, *[e for f in rule.stage_findings for e in f.evidence]]:
            if isinstance(item, dict) and item.get('evidence_type') == 'enterprise_risk':
                return item
    return None


def _utc(text: str, fallback: datetime) -> datetime:
    try:
        moment = datetime.fromisoformat(str(text).replace('Z', '+00:00'))
    except ValueError:
        return fallback
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def save_fact(connection, audit) -> bool:
    """Called inside the audit's own transaction. Returns whether a row was written."""
    if audit.business_type.value != 'NEW' or getattr(audit, 'execution_status', 'COMPLETED') != 'COMPLETED':
        return False
    evidence = evidence_of(audit)
    if evidence is None:
        return False
    parsed = parse_evidence(evidence)
    if not parsed['verified']:
        return False
    created = audit.created_at if audit.created_at.tzinfo else audit.created_at.replace(tzinfo=UTC)
    checked_at = _utc(parsed['checked_at'], created).isoformat()
    existing = connection.execute('SELECT checked_at FROM three_anomaly_facts WHERE business_type=? AND application_no=?',
                                  (audit.business_type.value, audit.application_no)).fetchone()
    if existing and _utc(existing['checked_at'], created) >= _utc(checked_at, created):
        return False
    from card_audit.risk_analytics.common import credit_key
    values = dict(business_type=audit.business_type.value, application_no=audit.application_no,
        credit_code=credit_key(audit.unified_social_credit_code), company_name=audit.company_name,
        application_time=audit.application_time.isoformat() if audit.application_time else None,
        audit_id=audit.audit_id, check_id=parsed['check_id'], checked_at=checked_at,
        **{f'{k}_{f}': int(parsed[k][f]) for k in SECTIONS for f in ('hit', 'count', 'complete')},
        is_three_anomaly=int(parsed['is_three_anomaly']), verified=1, updated_at=datetime.now(UTC).isoformat())
    columns = list(values)
    connection.execute(f'INSERT OR REPLACE INTO three_anomaly_facts ({",".join(columns)}) VALUES ({",".join("?" * len(columns))})',
                       [values[c] for c in columns])
    return True


MIGRATION = 'risk-analytics-three-anomaly-v1'


def backfill(connection, result_reader) -> int:
    """One-time: derive the facts for audits saved before this feature existed (oldest first, so the newest check wins)."""
    connection.execute('CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY,applied_at TEXT NOT NULL)')
    if connection.execute('SELECT 1 FROM schema_migrations WHERE version=?', (MIGRATION,)).fetchone():
        return 0
    written = 0
    for row in connection.execute("SELECT * FROM audit_results WHERE business_type='NEW' AND execution_status='COMPLETED' "
                                  'ORDER BY created_at, audit_id').fetchall():
        written += int(save_fact(connection, result_reader(row)))
    connection.execute('INSERT INTO schema_migrations VALUES (?,?)', (MIGRATION, datetime.now(UTC).isoformat()))
    return written


# ---------------------------------------------------------------- queries
def _range(date_from: str | None, date_to: str | None, column: str = 'substr(application_time,1,10)'):
    clauses, params = [], []
    if date_from:
        clauses.append(f'{column}>=?'); params.append(date_from)
    if date_to:
        clauses.append(f'{column}<=?'); params.append(date_to)
    return (' AND ' + ' AND '.join(clauses)) if clauses else '', params


def total_applications(connection, date_from, date_to) -> int:
    clause, params = _range(date_from, date_to, 'day')
    return connection.execute(f"SELECT COALESCE(SUM(n),0) FROM application_daily_counts WHERE business_type='NEW'{clause}", params).fetchone()[0]


def summary(connection, date_from, date_to) -> dict:
    clause, params = _range(date_from, date_to)
    rows = connection.execute(f"SELECT * FROM three_anomaly_facts WHERE business_type='NEW'{clause}", params).fetchall()
    total = total_applications(connection, date_from, date_to)
    hits = [r for r in rows if r['is_three_anomaly']]
    by_type = {k: sum(r[f'{k}_hit'] for r in rows) for k in SECTIONS}
    sizes = [sum(r[f'{k}_hit'] for k in SECTIONS) for r in hits]
    only = {k: sum(1 for r in hits if r[f'{k}_hit'] and sum(r[f'{j}_hit'] for j in SECTIONS) == 1) for k in SECTIONS}
    verified = len(rows)
    return dict(params=dict(date_from=date_from, date_to=date_to), total_applications=total, verified=verified,
        unverified=max(0, total - verified), coverage_rate=(verified / total) if total else 0.0,
        three_anomaly_applications=len(hits), three_anomaly_companies=len({r['credit_code'] for r in hits if r['credit_code']}),
        by_type=by_type, multi_type=sum(1 for n in sizes if n >= 2),
        overlap=dict(only_abnormal=only['abnormal'], only_dishonest=only['dishonest'], only_enforcement=only['enforcement'],
                     two=sum(1 for n in sizes if n == 2), three=sum(1 for n in sizes if n == 3)))


def trend(connection, date_from, date_to) -> list[dict]:
    from datetime import date
    from card_audit.risk_analytics.common import month_range, to_date
    clause, params = _range(date_from, date_to)
    rows = connection.execute(f"SELECT * FROM three_anomaly_facts WHERE business_type='NEW' AND is_three_anomaly=1{clause}", params).fetchall()
    bounds = [to_date(date_from) or (to_date(min((r['application_time'] for r in rows if r['application_time']), default=None)) or date.today()),
              to_date(date_to) or (to_date(max((r['application_time'] for r in rows if r['application_time']), default=None)) or date.today())]
    out = {m: dict(month=m, applications=0, abnormal=0, dishonest=0, enforcement=0) for m in month_range(*bounds)}
    for r in rows:
        month = (r['application_time'] or '')[:7]
        if month in out:
            out[month]['applications'] += 1
            for k in SECTIONS:
                out[month][k] += r[f'{k}_hit']
    return list(out.values())


def listing(connection, date_from, date_to, types, query, mode, page, page_size):
    clause, params = _range(date_from, date_to)
    rows = connection.execute(f"SELECT * FROM three_anomaly_facts WHERE business_type='NEW' AND is_three_anomaly=1{clause} "
                              'ORDER BY application_time DESC, application_no DESC', params).fetchall()
    wanted = [t for t in types if t in SECTIONS]
    if wanted:
        rows = [r for r in rows if any(r[f'{t}_hit'] for t in wanted)]
    needle = (query or '').strip().lower()
    if needle:
        rows = [r for r in rows if needle in f"{r['application_no']} {r['company_name']} {r['credit_code']}".lower()]
    if mode == 'company':
        seen, grouped = {}, []
        for r in rows:                                    # newest first, so the first one seen per company is its latest
            key = r['credit_code'] or r['application_no']
            if key in seen:
                seen[key]['app_count'] += 1
            else:
                item = dict(r) | {'app_count': 1}
                seen[key] = item
                grouped.append(item)
        rows = grouped
    else:
        rows = [dict(r) | {'app_count': 1} for r in rows]
    total, start = len(rows), max(page - 1, 0) * page_size
    items = []
    for r in rows[start:start + page_size]:
        items.append(dict(application_no=r['application_no'], credit_code=r['credit_code'], company_name=r['company_name'],
            application_time=r['application_time'], checked_at=r['checked_at'], audit_id=r['audit_id'], app_count=r['app_count'],
            types=[k for k in SECTIONS if r[f'{k}_hit']], counts={k: r[f'{k}_count'] for k in SECTIONS}))
    return items, total


def detail(connection, store, application_no) -> dict | None:
    row = connection.execute("SELECT * FROM three_anomaly_facts WHERE business_type='NEW' AND application_no=?", (application_no,)).fetchone()
    if row is None:
        return None
    audit = store.get_audit(row['audit_id'], effective=False)
    evidence = evidence_of(audit) if audit else None
    sections = {}
    for key in SECTIONS:
        section = (evidence or {}).get(key) or {}
        sections[key] = dict(label=LABELS[key], hit=bool(row[f'{key}_hit']), count=row[f'{key}_count'],
                             complete=bool(row[f'{key}_complete']), records=section.get('records') or [])
    return dict(application_no=application_no, company_name=row['company_name'], credit_code=row['credit_code'],
        application_time=row['application_time'], audit_id=row['audit_id'], checked_at=row['checked_at'], sections=sections)
