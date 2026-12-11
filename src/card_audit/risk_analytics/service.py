"""Keeps the derived tables fresh and answers the flash queries. Reads only; never calls Qichacha by itself."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, UTC

from card_audit.models import BusinessType
from card_audit.risk_analytics import builders, flash, schema, three_anomaly
from card_audit.risk_analytics.common import to_date, today_cn

log = logging.getLogger('card_audit.risk_analytics')
BUSINESS_TABLES = ('company_card_timeline', 'company_cancellations', 'application_daily_counts')
ENTERPRISE_TABLES = ('enterprise_status_facts',)
ALL_TABLES = BUSINESS_TABLES + ENTERPRISE_TABLES


def load_records(source) -> list:
    """Every application of every business type, whichever data source is configured."""
    if hasattr(source, 'read_snapshot'):
        return source.read_snapshot()[0]
    records = []
    for kind in BusinessType:
        try:
            records.extend(source.get_all_for_analysis(kind))
        except FileNotFoundError:
            pass
    return records


class RiskAnalyticsService:
    def __init__(self, store, data_source, enterprise_profiles, today=today_cn, min_rebuild_seconds=30):
        self.store, self.source, self.profiles = store, data_source, enterprise_profiles
        self.today, self.min_rebuild_seconds = today, min_rebuild_seconds
        self.lock = threading.RLock()
        self._cache: dict = {}

    # ------------------------------------------------------------ settings
    def connect(self):
        return self.store._connect()

    def settings(self) -> dict:
        with self.connect() as c:
            return schema.read_settings(c, self.today())

    def save_settings(self, values: dict, by: str = '') -> dict:
        with self.connect() as c:
            schema.write_settings(c, values, by)
        self._cache.clear()
        return self.settings()

    # ------------------------------------------------------------ freshness
    def _state(self, c) -> dict:
        return {r['name']: r for r in c.execute('SELECT * FROM risk_refresh_state')}

    def _fingerprints(self, settings) -> dict:
        business = f"{self.source.info().source_version}|{schema.build_settings_hash(settings)}"
        return {**{name: business for name in BUSINESS_TABLES}, 'enterprise_status_facts': self.profiles.fingerprint()}

    def ensure_fresh(self, force: bool = False, raise_errors: bool = False) -> dict:
        """Rebuild whatever is out of date. Business tables are throttled so live sync cannot cause a rebuild storm."""
        with self.lock:
            try:
                with self.connect() as c:
                    settings, state = schema.read_settings(c, self.today()), self._state(c)
                wanted, now = self._fingerprints(settings), time.time()
                due = []
                for group in (BUSINESS_TABLES, ENTERPRISE_TABLES):
                    rows = [state.get(n) for n in group]
                    missing = any(r is None for r in rows)
                    changed = any(r is not None and r['fingerprint'] != wanted[n] for n, r in zip(group, rows))
                    recent = (not missing) and now - max(_epoch(r['refreshed_at']) for r in rows) < self.min_rebuild_seconds
                    if force or missing or (changed and not (group is BUSINESS_TABLES and recent)):
                        due.append(group)
                for group in due:
                    self.rebuild(group)
            except Exception as exc:
                log.exception('risk analytics refresh failed')
                if raise_errors:
                    raise
                return {'ok': False, 'error': str(exc)}
            return {'ok': True}

    def rebuild(self, names=None) -> dict:
        names = tuple(names or ALL_TABLES)
        started, report = time.time(), {}
        with self.lock:
            settings = self.settings()
            fingerprints = self._fingerprints(settings)
            try:
                business = [n for n in names if n in BUSINESS_TABLES]
                records = load_records(self.source) if business else []
                status_rows = self.profiles.status_rows() if 'enterprise_status_facts' in names else []
                with self.connect() as c:
                    c.execute('BEGIN IMMEDIATE')
                    if business:
                        card, cancel = settings['new_card_statuses'], settings
                        tables = {
                            'company_card_timeline': lambda: builders.replace_rows(c, 'company_card_timeline', builders.build_timeline(records, card)),
                            'company_cancellations': lambda: builders.replace_rows(c, 'company_cancellations', builders.build_cancellations(records, cancel)),
                            'application_daily_counts': lambda: builders.replace_rows(c, 'application_daily_counts', builders.build_daily_counts(records),
                                                                                    ['business_type', 'day', 'status', 'n'])}
                        for name in business:
                            report[name] = tables[name]()
                    if 'enterprise_status_facts' in names:
                        report['enterprise_status_facts'] = builders.replace_rows(c, 'enterprise_status_facts', builders.build_status_facts(status_rows))
                    spent = int((time.time() - started) * 1000)
                    for name, count in report.items():
                        c.execute('INSERT INTO risk_refresh_state VALUES (?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET fingerprint=excluded.fingerprint,'
                                  'row_count=excluded.row_count,refreshed_at=excluded.refreshed_at,duration_ms=excluded.duration_ms,error=\'\'',
                                  (name, fingerprints[name], count, datetime.now(UTC).isoformat(), spent, ''))
            except Exception as exc:
                self._record_error(names, fingerprints, str(exc))
                raise
            self._cache.clear()
        return {'rebuilt': report, 'duration_ms': int((time.time() - started) * 1000)}

    def _record_error(self, names, fingerprints, message):
        try:
            with self.connect() as c:
                for name in names:
                    c.execute('INSERT INTO risk_refresh_state VALUES (?,?,0,?,0,?) ON CONFLICT(name) DO UPDATE SET error=excluded.error',
                              (name, '', datetime.now(UTC).isoformat(), message[:500]))
        except Exception:
            log.exception('could not record the refresh error')

    def status(self) -> dict:
        self.ensure_fresh()
        with self.connect() as c:
            state, settings = self._state(c), schema.read_settings(c, self.today())
            wanted = self._fingerprints(settings)
            tables = [dict(name=n, row_count=state[n]['row_count'] if n in state else 0, refreshed_at=state[n]['refreshed_at'] if n in state else None,
                           duration_ms=state[n]['duration_ms'] if n in state else 0, error=state[n]['error'] if n in state else '',
                           stale=(n not in state) or state[n]['fingerprint'] != wanted[n]) for n in ALL_TABLES]
            one = lambda sql: c.execute(sql).fetchone()[0]
            return dict(tables=tables,
                counts=dict(companies=one('SELECT count(*) FROM company_card_timeline'), cancel_orders=one('SELECT count(*) FROM company_cancellations'),
                    qcc_known=one("SELECT count(*) FROM enterprise_status_facts WHERE fetched_at<>''"),
                    qcc_cancelled=one('SELECT count(*) FROM enterprise_status_facts WHERE is_cancelled=1'),
                    qcc_cancel_date_missing=one('SELECT count(*) FROM enterprise_status_facts WHERE cancel_date_missing=1'),
                    three_anomaly_applications=one('SELECT count(*) FROM three_anomaly_facts')))

    # ------------------------------------------------------------ flash
    def params(self, since=None, threshold_days=None) -> flash.Params:
        settings = self.settings()
        return flash.Params(since=to_date(since) or to_date(settings['flash_since']),
            threshold_days=threshold_days or settings['flash_threshold_days'], today=self.today(),
            cancel_statuses=tuple(settings['cancel_statuses']), card_match=settings['cancel_match_mode'])

    def flash_results(self, p: flash.Params) -> list[dict]:
        self.ensure_fresh()
        with self.connect() as c:
            stamp = tuple(sorted((r['name'], r['refreshed_at']) for r in c.execute('SELECT name,refreshed_at FROM risk_refresh_state')))
            key = (p.key(), stamp)
            if key not in self._cache:
                if len(self._cache) > 8:
                    self._cache.clear()
                self._cache[key] = flash.evaluate(c, p)
            return self._cache[key]

    # ------------------------------------------------------------ three anomaly
    def three(self, fn, *args):
        self.ensure_fresh()
        with self.connect() as c:
            return fn(c, *args)


def _epoch(text: str) -> float:
    try:
        return datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError):
        return 0.0
