from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from card_audit.models import AuditResult, BatchJob, BusinessType, HumanDecision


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
                    business_type TEXT NOT NULL DEFAULT 'NEW',
                    company_name TEXT NOT NULL DEFAULT '',
                    application_status TEXT NOT NULL DEFAULT '',
                    application_time TEXT,
                    source_version TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    result_json TEXT NOT NULL
                );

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
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(audit_results)")
            }
            additions = {
                "company_name": "TEXT NOT NULL DEFAULT ''",
                "application_status": "TEXT NOT NULL DEFAULT ''",
                "application_time": "TEXT",
                "business_type": "TEXT NOT NULL DEFAULT 'NEW'",
            }
            for name, definition in additions.items():
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE audit_results ADD COLUMN {name} {definition}"
                    )
            connection.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_audit_application
                    ON audit_results(business_type, application_no, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_company
                    ON audit_results(company_name, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_created
                    ON audit_results(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_business_application
                    ON audit_results(business_type, application_no, created_at DESC);
                """
            )

    def save_audit(self, result: AuditResult) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO audit_results
                (audit_id, application_no, business_type, company_name, application_status,
                 application_time, source_version, risk_level, created_at, result_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.audit_id,
                    result.application_no,
                    result.business_type.value,
                    result.company_name,
                    result.application_status,
                    result.application_time.isoformat()
                    if result.application_time
                    else None,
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

    def search_audits(
        self,
        query: str = "",
        risk_level: str = "",
        application_status: str = "",
        date_from: str = "",
        date_to: str = "",
        page: int = 1,
        page_size: int = 30,
        latest_only: bool = True,
        business_type: BusinessType | None = None,
    ) -> tuple[list[dict], int]:
        where: list[str] = []
        parameters: list[object] = []
        if latest_only:
            where.append(
                "a.audit_id = (SELECT b.audit_id FROM audit_results b "
                "WHERE b.application_no = a.application_no AND b.business_type = a.business_type "
                "ORDER BY b.created_at DESC, b.audit_id DESC LIMIT 1)"
            )
        query = query.strip()
        if query:
            where.append("(a.application_no LIKE ? OR a.company_name LIKE ?)")
            pattern = f"%{query}%"
            parameters.extend([pattern, pattern])
        if risk_level:
            where.append("a.risk_level = ?")
            parameters.append(risk_level)
        if application_status:
            where.append("a.application_status = ?")
            parameters.append(application_status)
        if business_type is not None:
            where.append("a.business_type = ?")
            parameters.append(business_type.value)
        if date_from:
            where.append("a.created_at >= ?")
            parameters.append(f"{date_from}T00:00:00")
        if date_to:
            where.append("a.created_at <= ?")
            parameters.append(f"{date_to}T23:59:59.999999")
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        offset = max(page - 1, 0) * page_size
        with self._connect() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) AS total FROM audit_results a {clause}",
                parameters,
            ).fetchone()["total"]
            rows = connection.execute(
                f"""
                SELECT a.audit_id, a.application_no, a.business_type, a.company_name,
                       a.application_status, a.application_time, a.risk_level,
                       a.created_at, a.result_json
                FROM audit_results a {clause}
                ORDER BY a.created_at DESC, a.audit_id DESC
                LIMIT ? OFFSET ?
                """,
                [*parameters, page_size, offset],
            ).fetchall()
        items: list[dict] = []
        for row in rows:
            result = AuditResult.model_validate_json(row["result_json"])
            items.append(
                {
                    "audit_id": row["audit_id"],
                    "application_no": row["application_no"],
                    "business_type": row["business_type"],
                    "company_name": row["company_name"] or result.company_name,
                    "application_status": row["application_status"]
                    or result.application_status,
                    "application_time": row["application_time"]
                    or (
                        result.application_time.isoformat()
                        if result.application_time
                        else None
                    ),
                    "risk_level": row["risk_level"],
                    "created_at": row["created_at"],
                    "stage_results": [
                        stage.model_dump(mode="json") for stage in result.stage_results
                    ],
                }
            )
        return items, total

    def list_audit_versions(
        self, application_no: str, business_type: BusinessType = BusinessType.NEW
    ) -> list[AuditResult]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT result_json FROM audit_results
                WHERE application_no = ? AND business_type = ?
                ORDER BY created_at DESC, audit_id DESC
                """,
                (application_no, business_type.value),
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
