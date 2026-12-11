"""Tables and settings of risk analytics. Created in the audit database (system_db_path), additive only."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, UTC

from card_audit.risk_analytics.common import to_date, today_cn

DDL = '''
CREATE TABLE IF NOT EXISTS risk_analysis_settings (
  key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL DEFAULT '');

CREATE TABLE IF NOT EXISTS risk_refresh_state (
  name TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, row_count INTEGER NOT NULL,
  refreshed_at TEXT NOT NULL, duration_ms INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '');

CREATE TABLE IF NOT EXISTS company_card_timeline (
  credit_code TEXT PRIMARY KEY, company_name TEXT NOT NULL DEFAULT '',
  first_apply_at TEXT NOT NULL, first_application_no TEXT NOT NULL DEFAULT '',
  latest_apply_at TEXT NOT NULL, latest_application_no TEXT NOT NULL,
  latest_card_types TEXT NOT NULL DEFAULT '', latest_card_nos_json TEXT NOT NULL DEFAULT '[]',
  application_count INTEGER NOT NULL, computed_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_cct_latest ON company_card_timeline(latest_apply_at);

CREATE TABLE IF NOT EXISTS company_cancellations (
  application_no TEXT PRIMARY KEY, credit_code TEXT NOT NULL, company_name TEXT NOT NULL DEFAULT '',
  application_status TEXT NOT NULL, applied_at TEXT, cancel_card_at TEXT, cancel_at TEXT,
  cancel_time_source TEXT NOT NULL, card_nos_json TEXT NOT NULL DEFAULT '[]', computed_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_cc_credit ON company_cancellations(credit_code, cancel_at);

CREATE TABLE IF NOT EXISTS enterprise_status_facts (
  credit_code TEXT PRIMARY KEY, company_name TEXT NOT NULL DEFAULT '', status_raw TEXT NOT NULL DEFAULT '',
  is_cancelled INTEGER NOT NULL DEFAULT 0, qcc_cancel_at TEXT, qcc_revoke_at TEXT,
  cancel_date_missing INTEGER NOT NULL DEFAULT 0, fetched_at TEXT NOT NULL DEFAULT '',
  last_attempt_at TEXT NOT NULL DEFAULT '', last_attempt_complete INTEGER NOT NULL DEFAULT 0, computed_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS application_daily_counts (
  business_type TEXT NOT NULL, day TEXT NOT NULL, status TEXT NOT NULL, n INTEGER NOT NULL,
  PRIMARY KEY (business_type, day, status));

CREATE TABLE IF NOT EXISTS three_anomaly_facts (
  business_type TEXT NOT NULL, application_no TEXT NOT NULL, credit_code TEXT NOT NULL,
  company_name TEXT NOT NULL DEFAULT '', application_time TEXT, audit_id TEXT NOT NULL,
  check_id TEXT NOT NULL DEFAULT '', checked_at TEXT NOT NULL,
  abnormal_hit INTEGER NOT NULL, abnormal_count INTEGER NOT NULL, abnormal_complete INTEGER NOT NULL,
  dishonest_hit INTEGER NOT NULL, dishonest_count INTEGER NOT NULL, dishonest_complete INTEGER NOT NULL,
  enforcement_hit INTEGER NOT NULL, enforcement_count INTEGER NOT NULL, enforcement_complete INTEGER NOT NULL,
  is_three_anomaly INTEGER NOT NULL, verified INTEGER NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY (business_type, application_no),
  FOREIGN KEY (audit_id) REFERENCES audit_results(audit_id));
CREATE INDEX IF NOT EXISTS idx_taf_time ON three_anomaly_facts(application_time);
CREATE INDEX IF NOT EXISTS idx_taf_hit ON three_anomaly_facts(is_three_anomaly, application_time);
CREATE INDEX IF NOT EXISTS idx_taf_credit ON three_anomaly_facts(credit_code);

CREATE TABLE IF NOT EXISTS enterprise_check_jobs (
  job_id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, scope_json TEXT NOT NULL,
  max_calls INTEGER NOT NULL, used_calls INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
  completed INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS enterprise_check_job_items (
  job_id TEXT NOT NULL, credit_code TEXT NOT NULL, priority INTEGER NOT NULL, status TEXT NOT NULL,
  error TEXT NOT NULL DEFAULT '', finished_at TEXT,
  PRIMARY KEY (job_id, credit_code), FOREIGN KEY (job_id) REFERENCES enterprise_check_jobs(job_id));
'''

DEFAULTS = {
    'flash_since': None,                       # None = rolling "last 12 months"; a date string pins it
    'flash_threshold_days': 180,
    'new_card_statuses': ['已处理', '制卡中'],
    'cancel_statuses': ['已处理'],
    'cancel_time_fallback': 'APPLICATION_TIME',
    'cancel_match_mode': 'AUTO',
    'rate_min_coverage': 0.6,
}
# Only these change how the fact tables are built (the rest are query-time parameters).
BUILD_KEYS = ('new_card_statuses', 'cancel_statuses', 'cancel_time_fallback')


def ensure_schema(connection) -> None:
    connection.executescript(DDL)


def validate_settings(values: dict) -> dict:
    out = {}
    for key, value in values.items():
        if key not in DEFAULTS:
            raise ValueError(f'未知设置项：{key}')
        if key == 'flash_since':
            if value in (None, ''):
                out[key] = None
            elif to_date(value) is None:
                raise ValueError('分析起点必须是有效日期')
            else:
                out[key] = to_date(value).isoformat()
        elif key == 'flash_threshold_days':
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 720:
                raise ValueError('快闪阈值必须是 1 到 720 之间的整数天数')
            out[key] = value
        elif key in ('new_card_statuses', 'cancel_statuses'):
            if not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value):
                raise ValueError('状态列表不能为空')
            out[key] = [v.strip() for v in dict.fromkeys(value)]
        elif key == 'cancel_time_fallback':
            if value not in ('APPLICATION_TIME', 'NONE'):
                raise ValueError('注销时间回退方式只能是 APPLICATION_TIME 或 NONE')
            out[key] = value
        elif key == 'cancel_match_mode':
            if value not in ('AUTO', 'COMPANY', 'STRICT'):
                raise ValueError('注销单卡片匹配方式只能是 AUTO、COMPANY 或 STRICT')
            out[key] = value
        elif key == 'rate_min_coverage':
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                raise ValueError('快闪率可信覆盖率必须在 0 到 1 之间')
            out[key] = float(value)
    return out


def read_settings(connection, today=None) -> dict:
    settings = dict(DEFAULTS)
    for row in connection.execute('SELECT key,value_json FROM risk_analysis_settings'):
        if row['key'] in DEFAULTS:
            try:
                settings[row['key']] = json.loads(row['value_json'])
            except ValueError:
                pass
    today = today or today_cn()
    settings['flash_since_pinned'] = settings['flash_since'] is not None
    if settings['flash_since'] is None:
        settings['flash_since'] = (today - timedelta(days=365)).isoformat()
    return settings


def write_settings(connection, values: dict, by: str = '') -> dict:
    clean = validate_settings(values)
    now = datetime.now(UTC).isoformat()
    for key, value in clean.items():
        connection.execute('INSERT INTO risk_analysis_settings VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET '
                           'value_json=excluded.value_json,updated_at=excluded.updated_at,updated_by=excluded.updated_by',
                           (key, json.dumps(value, ensure_ascii=False), now, by))
    return clean


def build_settings_hash(settings: dict) -> str:
    import hashlib
    return hashlib.sha256(json.dumps({k: settings[k] for k in BUILD_KEYS}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
