from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any


class EnterpriseCacheStore:
    """Persistent cache A for normalized enterprise API responses and snapshots."""

    def __init__(self, path: Path, ttl_days: int = 30) -> None:
        self.path = Path(path)
        self.ttl_days = ttl_days
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS enterprise_api_cache (
                    credit_code TEXT NOT NULL,
                    api_code TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    PRIMARY KEY (credit_code, api_code)
                );
                CREATE TABLE IF NOT EXISTS enterprise_api_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    credit_code TEXT NOT NULL,
                    api_code TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    fetched_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS enterprise_api_call_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    credit_code TEXT NOT NULL,
                    api_code TEXT NOT NULL,
                    called_at TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    message TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_enterprise_cache_expiry
                    ON enterprise_api_cache(expires_at);
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def get_valid(self, credit_code: str, api_code: str) -> dict[str, Any] | None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as connection:
            row = connection.execute(
                """SELECT payload_json FROM enterprise_api_cache
                   WHERE credit_code = ? AND api_code = ? AND expires_at > ?""",
                (credit_code, api_code, now),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def put(self, credit_code: str, api_code: str, payload: dict[str, Any]) -> None:
        now = datetime.now(UTC)
        expires_at = now + timedelta(days=self.ttl_days)
        payload_json = json.dumps(payload, ensure_ascii=False, default=str)
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO enterprise_api_cache
                   (credit_code, api_code, payload_json, fetched_at, expires_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(credit_code, api_code) DO UPDATE SET
                   payload_json=excluded.payload_json,
                   fetched_at=excluded.fetched_at,
                   expires_at=excluded.expires_at""",
                (
                    credit_code,
                    api_code,
                    payload_json,
                    now.isoformat(),
                    expires_at.isoformat(),
                ),
            )
            connection.execute(
                """INSERT INTO enterprise_api_snapshots
                   (credit_code, api_code, payload_json, fetched_at) VALUES (?, ?, ?, ?)""",
                (credit_code, api_code, payload_json, now.isoformat()),
            )

    def log_call(
        self, credit_code: str, api_code: str, success: bool, message: str = ""
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO enterprise_api_call_log
                   (credit_code, api_code, called_at, success, message) VALUES (?, ?, ?, ?, ?)""",
                (
                    credit_code,
                    api_code,
                    datetime.now(UTC).isoformat(),
                    int(success),
                    message,
                ),
            )
