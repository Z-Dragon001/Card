"""Latest enterprise facts and immutable QCC collection runs, separate from TTL cache."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path


def credit_key(value: str) -> str:
    return ''.join(str(value or '').split()).upper()


class EnterpriseProfileStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS enterprise_profiles (
                    credit_code TEXT PRIMARY KEY, company_name TEXT NOT NULL DEFAULT '',
                    registration_status TEXT NOT NULL DEFAULT '',
                    industry_code TEXT NOT NULL DEFAULT '', industry_name TEXT NOT NULL DEFAULT '',
                    subindustry_code TEXT NOT NULL DEFAULT '', subindustry_name TEXT NOT NULL DEFAULT '',
                    middle_code TEXT NOT NULL DEFAULT '', middle_name TEXT NOT NULL DEFAULT '',
                    small_code TEXT NOT NULL DEFAULT '', small_name TEXT NOT NULL DEFAULT '',
                    profile_json TEXT NOT NULL DEFAULT '{}', profile_fetched_at TEXT NOT NULL DEFAULT '',
                    last_attempt_at TEXT NOT NULL, last_attempt_complete INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS enterprise_check_runs (
                    check_id TEXT PRIMARY KEY, credit_code TEXT NOT NULL,
                    started_at TEXT NOT NULL, finished_at TEXT NOT NULL,
                    complete INTEGER NOT NULL, check_json TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_enterprise_runs_company
                    ON enterprise_check_runs(credit_code, started_at);
            ''')

    def _connect(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA journal_mode=WAL')
        return c

    def save(self, check: dict, profile: dict | None):
        code, moment = check['credit_code'], check['started_at']
        with self._connect() as c:
            c.execute('INSERT INTO enterprise_check_runs VALUES (?,?,?,?,?,?)', (
                check['check_id'], code, moment, check['finished_at'], int(check['complete']),
                json.dumps(check, ensure_ascii=False)))
            c.execute('''INSERT INTO enterprise_profiles(credit_code,last_attempt_at,last_attempt_complete)
                VALUES (?,?,?) ON CONFLICT(credit_code) DO UPDATE SET
                    last_attempt_at=excluded.last_attempt_at,
                    last_attempt_complete=excluded.last_attempt_complete
                WHERE excluded.last_attempt_at >= enterprise_profiles.last_attempt_at''',
                (code, moment, int(check['complete'])))
            if profile is not None:
                industry = profile.get('Industry') or {}
                if not isinstance(industry, dict): industry = {}
                c.execute('''UPDATE enterprise_profiles SET company_name=?, registration_status=?,
                    industry_code=?,industry_name=?,subindustry_code=?,subindustry_name=?,
                    middle_code=?,middle_name=?,small_code=?,small_name=?,profile_json=?,profile_fetched_at=?
                    WHERE credit_code=? AND profile_fetched_at <= ?''', (
                    str(profile.get('Name') or '').strip(), str(profile.get('Status') or '').strip(),
                    *[str(industry.get(k) or '').strip() for k in (
                        'IndustryCode','Industry','SubIndustryCode','SubIndustry',
                        'MiddleCategoryCode','MiddleCategory','SmallCategoryCode','SmallCategory')],
                    json.dumps(profile, ensure_ascii=False), moment, code, moment))

    def profiles(self) -> dict[str, dict]:
        # One local query for analytics, irrespective of the number of applications.
        with self._connect() as c:
            return {r['credit_code']: dict(r) for r in c.execute('''SELECT credit_code,company_name,
                registration_status,industry_code,industry_name,subindustry_code,subindustry_name,
                middle_code,middle_name,small_code,small_name,profile_fetched_at,
                last_attempt_at,last_attempt_complete FROM enterprise_profiles''')}

    def status_rows(self) -> list[dict]:
        """Registration facts of every known company (read-only; used by risk analytics)."""
        with self._connect() as c:
            return [dict(r) for r in c.execute('''SELECT credit_code,company_name,registration_status,profile_json,
                profile_fetched_at,last_attempt_at,last_attempt_complete FROM enterprise_profiles''')]

    def fingerprint(self) -> str:
        with self._connect() as c:
            count,latest,fetched=c.execute(
                'SELECT count(*),COALESCE(max(last_attempt_at),\'\'),COALESCE(max(profile_fetched_at),\'\') FROM enterprise_profiles').fetchone()
        return f'{count}|{latest}|{fetched}'
