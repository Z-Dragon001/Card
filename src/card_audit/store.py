from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from card_audit.models import AuditResult, BatchJob, HumanDecision


class AuditStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS audit_results (
                    audit_id TEXT PRIMARY KEY,
                    application_no TEXT NOT NULL,
                    source_version TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    result_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_application
                    ON audit_results(application_no, created_at DESC);

                CREATE TABLE IF NOT EXISTS batch_jobs (
                    job_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    job_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS human_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    audit_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    comment TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(audit_id) REFERENCES audit_results(audit_id)
                );
                """
            )

    def save_audit(self, result: AuditResult) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO audit_results
                (audit_id, application_no, source_version, risk_level, created_at, result_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    result.audit_id,
                    result.application_no,
                    result.source_version,
                    result.risk_level.value,
                    result.created_at.isoformat(),
                    result.model_dump_json(),
                ),
            )

    def get_audit(self, audit_id: str) -> AuditResult | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT result_json FROM audit_results WHERE audit_id = ?", (audit_id,)
            ).fetchone()
        return AuditResult.model_validate_json(row["result_json"]) if row else None

    def recent_audits(self, limit: int = 50) -> list[AuditResult]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT result_json FROM audit_results ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [AuditResult.model_validate_json(row["result_json"]) for row in rows]

    def save_batch(self, job: BatchJob) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO batch_jobs
                (job_id, status, created_at, updated_at, job_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    job.job_id,
                    job.status,
                    job.created_at.isoformat(),
                    job.updated_at.isoformat(),
                    job.model_dump_json(),
                ),
            )

    def get_batch(self, job_id: str) -> BatchJob | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT job_json FROM batch_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return BatchJob.model_validate_json(row["job_json"]) if row else None

    def list_batches(self, limit: int = 20) -> list[BatchJob]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT job_json FROM batch_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [BatchJob.model_validate_json(row["job_json"]) for row in rows]

    def save_decision(
        self, audit_id: str, decision: str, comment: str, reviewer: str
    ) -> HumanDecision:
        created_at = datetime.now(UTC)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO human_decisions
                (audit_id, decision, comment, reviewer, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (audit_id, decision, comment, reviewer, created_at.isoformat()),
            )
        return HumanDecision(
            audit_id=audit_id,
            decision=decision,
            comment=comment,
            reviewer=reviewer,
            created_at=created_at,
        )

    def get_decisions(self, audit_id: str) -> list[HumanDecision]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT audit_id, decision, comment, reviewer, created_at
                FROM human_decisions WHERE audit_id = ? ORDER BY created_at
                """,
                (audit_id,),
            ).fetchall()
        return [HumanDecision.model_validate(dict(row)) for row in rows]

