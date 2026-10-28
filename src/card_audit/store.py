from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from pathlib import Path

from card_audit.models import AuditResult, BatchJob, BusinessType, HumanDecision
from card_audit.review_state import application_fingerprint


class AuditStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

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
                "origin": "TEXT NOT NULL DEFAULT 'SINGLE'",
                "job_id": "TEXT NOT NULL DEFAULT ''",
                "company_name": "TEXT NOT NULL DEFAULT ''",
                "application_status": "TEXT NOT NULL DEFAULT ''",
                "application_time": "TEXT",
                "business_type": "TEXT NOT NULL DEFAULT 'NEW'",
                "origin_sequence": "INTEGER NOT NULL DEFAULT 0",
                "execution_status": "TEXT NOT NULL DEFAULT 'COMPLETED'",
                "application_fingerprint": "TEXT NOT NULL DEFAULT ''",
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
            self._migrate_history(connection)
            connection.executescript('''
                CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_origin_sequence
                    ON audit_results(business_type,application_no,origin,origin_sequence);
                CREATE INDEX IF NOT EXISTS idx_audit_origin_application
                    ON audit_results(origin,business_type,application_no,created_at DESC,audit_id DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_origin_time ON audit_results(origin,created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_job ON audit_results(job_id,created_at DESC);
                CREATE VIEW IF NOT EXISTS application_current_audits AS
                    SELECT a.* FROM audit_results a WHERE a.execution_status='COMPLETED' AND NOT EXISTS (
                        SELECT 1 FROM audit_results b WHERE b.business_type=a.business_type
                        AND b.application_no=a.application_no AND b.execution_status='COMPLETED'
                        AND (b.created_at>a.created_at OR (b.created_at=a.created_at AND b.audit_id>a.audit_id)));
                CREATE VIEW IF NOT EXISTS source_current_audits AS
                    SELECT a.* FROM audit_results a WHERE a.execution_status='COMPLETED' AND NOT EXISTS (
                        SELECT 1 FROM audit_results b WHERE b.business_type=a.business_type
                        AND b.application_no=a.application_no AND b.origin=a.origin AND b.execution_status='COMPLETED'
                        AND (b.created_at>a.created_at OR (b.created_at=a.created_at AND b.audit_id>a.audit_id)));
                CREATE TRIGGER IF NOT EXISTS audit_origin_valid BEFORE INSERT ON audit_results
                    WHEN NEW.origin NOT IN ('SINGLE','BATCH') OR NEW.origin_sequence<1
                    OR (NEW.origin='SINGLE' AND NEW.job_id<>'')
                    OR (NEW.origin='BATCH' AND (NEW.job_id='' OR NOT EXISTS (
                        SELECT 1 FROM batch_jobs WHERE job_id=NEW.job_id)))
                    OR NEW.execution_status NOT IN ('COMPLETED','FAILED','INTERRUPTED')
                    BEGIN SELECT RAISE(ABORT,'invalid audit origin, sequence or batch relationship'); END;
                CREATE TRIGGER IF NOT EXISTS audit_snapshot_immutable BEFORE UPDATE ON audit_results
                    BEGIN SELECT RAISE(ABORT,'audit records are append-only'); END;
            ''')

    @staticmethod
    def _migrate_history(connection):
        connection.execute('CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY,applied_at TEXT NOT NULL)')
        if connection.execute("SELECT 1 FROM schema_migrations WHERE version='history-origin-v1'").fetchone():
            return
        connection.execute('BEGIN IMMEDIATE')
        memberships={}
        for job in connection.execute('SELECT job_id,job_json FROM batch_jobs'):
            for audit_id in json.loads(job['job_json']).get('audit_ids',[]):
                memberships[audit_id]=job['job_id']
        sequences={}
        legacy=[]
        for row in connection.execute('SELECT * FROM audit_results').fetchall():
            snapshot=json.loads(row['result_json'])
            moment=datetime.fromisoformat((snapshot.get('created_at') or row['created_at']).replace('Z','+00:00'))
            moment=moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
            legacy.append((row,snapshot,moment))
        for row,snapshot,moment in sorted(legacy,key=lambda item:(item[2],item[0]['audit_id'])):
            job_id=memberships.get(row['audit_id']) or snapshot.get('job_id') or row['job_id'] or ''
            origin='BATCH' if job_id else snapshot.get('origin',row['origin'])
            if origin not in {'SINGLE','BATCH'} or (origin=='BATCH' and not job_id):
                raise ValueError(f"审核记录来源无法确定：{row['audit_id']}")
            business_type=BusinessType(snapshot.get('business_type') or row['business_type']).value
            application_no=snapshot.get('application_no') or row['application_no']
            key=(business_type,application_no,origin)
            sequences[key]=sequences.get(key,0)+1
            connection.execute('''UPDATE audit_results SET business_type=?,application_no=?,company_name=?,
                application_status=?,application_time=?,source_version=?,risk_level=?,origin=?,job_id=?,origin_sequence=?,
                execution_status=?,application_fingerprint=?,created_at=? WHERE audit_id=?''',(
                business_type,application_no,snapshot.get('company_name') or row['company_name'],
                snapshot.get('application_status') or row['application_status'],snapshot.get('application_time') or row['application_time'],
                snapshot.get('source_version') or row['source_version'],snapshot.get('risk_level') or row['risk_level'],
                origin,job_id,sequences[key],snapshot.get('execution_status','COMPLETED'),
                application_fingerprint(snapshot.get('application_snapshot',{})),moment.isoformat(),row['audit_id']))
        connection.execute('INSERT INTO schema_migrations VALUES(?,?)',('history-origin-v1',datetime.now(UTC).isoformat()))
        connection.commit()

    @staticmethod
    def _result(row):
        snapshot=json.loads(row['result_json'])
        for key in ('origin','job_id','origin_sequence','execution_status','application_fingerprint','created_at'):
            snapshot[key]=row[key]
        return AuditResult.model_validate(snapshot)

    def save_audit(self, result: AuditResult) -> None:
        if result.origin not in {'SINGLE','BATCH'}:
            raise ValueError('审核方式必须为单笔或批量')
        if result.origin=='BATCH' and not result.job_id:
            raise ValueError('批量审核必须关联批量任务')
        if result.origin=='SINGLE' and result.job_id:
            raise ValueError('单笔审核不能关联批量任务')
        result.created_at=result.created_at.replace(tzinfo=UTC) if result.created_at.tzinfo is None else result.created_at.astimezone(UTC)
        with self._connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            result.audit_count = connection.execute(
                'SELECT count(*) FROM audit_results WHERE business_type=? AND application_no=?',
                (result.business_type.value,result.application_no)).fetchone()[0] + 1
            result.origin_sequence=connection.execute('''SELECT COALESCE(MAX(origin_sequence),0)+1 FROM audit_results
                WHERE business_type=? AND application_no=? AND origin=?''',
                (result.business_type.value,result.application_no,result.origin)).fetchone()[0]
            result.application_fingerprint=application_fingerprint(result.application_snapshot)
            connection.execute(
                """
                INSERT INTO audit_results
                (audit_id, application_no, business_type, company_name, application_status,
                 application_time, source_version, risk_level, created_at, result_json,
                 origin,job_id,origin_sequence,execution_status,application_fingerprint)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    result.origin,result.job_id,result.origin_sequence,result.execution_status,result.application_fingerprint,
                ),
            )

    def get_audit(self, audit_id: str) -> AuditResult | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM audit_results WHERE audit_id = ?", (audit_id,)
            ).fetchone()
        return self._result(row) if row else None

    def current_audits(self) -> list[AuditResult]:
        with self._connect() as connection:
            rows=connection.execute('SELECT * FROM application_current_audits').fetchall()
        return [self._result(row) for row in rows]

    def recent_audits(self, limit: int = 50) -> list[AuditResult]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_results WHERE execution_status='COMPLETED' ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._result(row) for row in rows]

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
        origin: str = "",
        job_id: str = "",
        risk_only: bool = False,
        application_dates: bool = False,
        reviewed_from: str = '',
        reviewed_to: str = '',
    ) -> tuple[list[dict], int]:
        where: list[str] = ["a.execution_status='COMPLETED'"]
        parameters: list[object] = []
        if latest_only:
            if not job_id:
                view='source_current_audits' if origin else 'application_current_audits'
                where.append(f'a.audit_id IN (SELECT audit_id FROM {view})')
            else:
                where.append(
                "a.audit_id = (SELECT b.audit_id FROM audit_results b "
                "WHERE b.application_no = a.application_no AND b.business_type = a.business_type "
                "AND b.job_id=a.job_id AND b.origin=a.origin AND b.execution_status='COMPLETED' "
                "ORDER BY b.created_at DESC, b.audit_id DESC LIMIT 1)")
        if origin:
            where.append('a.origin=?'); parameters.append(origin)
        if job_id:
            where.append('a.job_id=?'); parameters.append(job_id)
        if risk_only:
            where.append("a.risk_level IN ('HIGH','MEDIUM_HIGH','LOW')")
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
            where.append(f"a.{'application_time' if application_dates else 'created_at'} >= ?")
            parameters.append(f"{date_from}T00:00:00" if application_dates else self._review_date(date_from))
        if date_to:
            where.append(f"a.{'application_time' if application_dates else 'created_at'} <= ?")
            parameters.append(f"{date_to}T23:59:59.999999" if application_dates else self._review_date(date_to,True))
        if reviewed_from:
            where.append('a.created_at >= ?');parameters.append(self._review_date(reviewed_from))
        if reviewed_to:
            where.append('a.created_at <= ?');parameters.append(self._review_date(reviewed_to,True))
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
                       a.created_at, a.result_json, a.origin, a.job_id,a.origin_sequence,
                       a.execution_status,a.application_fingerprint,
                       (SELECT count(*) FROM audit_results c WHERE c.application_no=a.application_no
                        AND c.business_type=a.business_type {'AND c.origin=a.origin' if origin else ''}
                        AND c.execution_status='COMPLETED') AS audit_count
                FROM audit_results a {clause}
                ORDER BY a.created_at DESC, a.audit_id DESC
                LIMIT ? OFFSET ?
                """,
                [*parameters, page_size, offset],
            ).fetchall()
        items: list[dict] = []
        for row in rows:
            result = self._result(row)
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
                    "origin": row['origin'],
                    "job_id": row['job_id'],
                    "audit_count": row['audit_count'],
                    "audit_number": result.origin_sequence,
                    "origin_sequence": result.origin_sequence,
                    "execution_status": result.execution_status,
                    "opinion": result.summary.risk_summary,
                    "stage_results": [
                        stage.model_dump(mode="json") for stage in result.stage_results
                    ],
                }
            )
        return items, total

    @staticmethod
    def _review_date(value: str, end: bool=False) -> str:
        from zoneinfo import ZoneInfo
        moment=datetime.combine(date.fromisoformat(value),time.max if end else time.min,ZoneInfo('Asia/Shanghai'))
        return moment.astimezone(UTC).isoformat()

    def list_audit_versions(
        self, application_no: str, business_type: BusinessType = BusinessType.NEW, origin: str = ''
    ) -> list[AuditResult]:
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM audit_results
                WHERE application_no = ? AND business_type = ? AND execution_status='COMPLETED'
                {'AND origin=?' if origin else ''}
                ORDER BY created_at DESC, audit_id DESC
                """,
                (application_no, business_type.value,origin) if origin else (application_no,business_type.value),
            ).fetchall()
        return [self._result(row) for row in rows]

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
