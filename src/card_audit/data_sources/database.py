from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path

from card_audit.data_sources.excel import ExcelApplicationDataSource
from card_audit.models import ApplicationRecord, BusinessType, DataSourceInfo
from card_audit.normalization import identifier, text


class DatasetRole(StrEnum):
    NEW_HISTORY = "NEW_HISTORY"
    NEW_PENDING = "NEW_PENDING"
    CANCEL_HISTORY = "CANCEL_HISTORY"
    CANCEL_PENDING = "CANCEL_PENDING"


ROLE_BUSINESS_TYPE = {
    DatasetRole.NEW_HISTORY: BusinessType.NEW,
    DatasetRole.NEW_PENDING: BusinessType.NEW,
    DatasetRole.CANCEL_HISTORY: BusinessType.CANCEL,
    DatasetRole.CANCEL_PENDING: BusinessType.CANCEL,
}


class BusinessDataStore:
    """SQLite store populated from the four read-only business workbooks."""

    def __init__(
        self,
        path: Path,
        source_paths: dict[DatasetRole, Path | None],
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.source_paths = source_paths
        self._lock = threading.RLock()
        self._warnings: list[str] = []
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS business_records (
                    dataset_role TEXT NOT NULL,
                    business_type TEXT NOT NULL,
                    application_no TEXT NOT NULL,
                    unified_social_credit_code TEXT NOT NULL DEFAULT '',
                    company_name TEXT NOT NULL DEFAULT '',
                    application_status TEXT NOT NULL DEFAULT '',
                    application_time TEXT,
                    source_version TEXT NOT NULL,
                    source_sheet TEXT NOT NULL DEFAULT '',
                    source_row INTEGER NOT NULL,
                    record_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    PRIMARY KEY (dataset_role, business_type, application_no)
                );

                CREATE INDEX IF NOT EXISTS idx_business_records_credit_code
                    ON business_records(unified_social_credit_code);
                CREATE INDEX IF NOT EXISTS idx_business_records_application_time
                    ON business_records(application_time);
                CREATE INDEX IF NOT EXISTS idx_business_records_role
                    ON business_records(dataset_role, business_type);

                CREATE TABLE IF NOT EXISTS business_imports (
                    dataset_role TEXT PRIMARY KEY,
                    source_path TEXT NOT NULL,
                    source_version TEXT NOT NULL,
                    source_modified_at TEXT,
                    record_count INTEGER NOT NULL,
                    warnings_json TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );
                """
            )

    def refresh(self, force: bool = False) -> None:
        warnings: list[str] = []
        with self._lock:
            for role, configured_path in self.source_paths.items():
                if configured_path is None:
                    warnings.append(f"{role.value} Excel 尚未配置")
                    continue
                source_path = Path(configured_path)
                if not source_path.exists():
                    warnings.append(f"{role.value} Excel 不存在：{source_path}")
                    continue
                source = ExcelApplicationDataSource(
                    source_path,
                    business_type=ROLE_BUSINESS_TYPE[role],
                )
                info = source.refresh(force=force)
                previous = self._import_state(role)
                if (
                    previous is not None
                    and previous["source_version"] == info.source_version
                ):
                    warnings.extend(f"{role.value}：{item}" for item in info.warnings)
                    continue
                records_by_number: dict[str, ApplicationRecord] = {}
                for record in source.get_all_for_analysis():
                    records_by_number[record.application_no] = record
                imported_at = datetime.now(UTC).isoformat()
                with self._connect() as connection:
                    connection.execute(
                        "DELETE FROM business_records WHERE dataset_role = ?",
                        (role.value,),
                    )
                    connection.executemany(
                        """
                        INSERT INTO business_records (
                            dataset_role, business_type, application_no,
                            unified_social_credit_code, company_name,
                            application_status, application_time, source_version,
                            source_sheet, source_row, record_json, imported_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                role.value,
                                record.business_type.value,
                                record.application_no,
                                record.unified_social_credit_code,
                                record.company_name,
                                record.application_status,
                                record.application_time.isoformat()
                                if record.application_time
                                else None,
                                record.source_version,
                                record.source_sheet,
                                record.source_row,
                                record.model_dump_json(),
                                imported_at,
                            )
                            for record in records_by_number.values()
                        ],
                    )
                    connection.execute(
                        """
                        INSERT INTO business_imports (
                            dataset_role, source_path, source_version,
                            source_modified_at, record_count, warnings_json,
                            imported_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(dataset_role) DO UPDATE SET
                            source_path = excluded.source_path,
                            source_version = excluded.source_version,
                            source_modified_at = excluded.source_modified_at,
                            record_count = excluded.record_count,
                            warnings_json = excluded.warnings_json,
                            imported_at = excluded.imported_at
                        """,
                        (
                            role.value,
                            str(source_path),
                            info.source_version,
                            info.modified_at.isoformat() if info.modified_at else None,
                            len(records_by_number),
                            json.dumps(info.warnings, ensure_ascii=False),
                            imported_at,
                        ),
                    )
                warnings.extend(f"{role.value}：{item}" for item in info.warnings)
            self._warnings = warnings

    def _import_state(self, role: DatasetRole) -> sqlite3.Row | None:
        with self._connect() as connection:
            return connection.execute(
                "SELECT * FROM business_imports WHERE dataset_role = ?",
                (role.value,),
            ).fetchone()

    def import_states(self, roles: list[DatasetRole]) -> list[sqlite3.Row]:
        if not roles:
            return []
        placeholders = ",".join("?" for _ in roles)
        with self._connect() as connection:
            return connection.execute(
                f"SELECT * FROM business_imports WHERE dataset_role IN ({placeholders})",
                tuple(role.value for role in roles),
            ).fetchall()

    def records(self, roles: list[DatasetRole]) -> list[ApplicationRecord]:
        if not roles:
            return []
        placeholders = ",".join("?" for _ in roles)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT record_json FROM business_records
                WHERE dataset_role IN ({placeholders})
                ORDER BY application_time, application_no
                """,
                tuple(role.value for role in roles),
            ).fetchall()
        return [ApplicationRecord.model_validate_json(row["record_json"]) for row in rows]

    @property
    def warnings(self) -> list[str]:
        return list(self._warnings)


class DatabaseApplicationDataSource:
    def __init__(
        self,
        store: BusinessDataStore,
        business_type: BusinessType,
    ) -> None:
        self.store = store
        self.business_type = business_type
        self.pending_role = (
            DatasetRole.NEW_PENDING
            if business_type == BusinessType.NEW
            else DatasetRole.CANCEL_PENDING
        )

    @property
    def analysis_roles(self) -> list[DatasetRole]:
        if self.business_type == BusinessType.NEW:
            return [DatasetRole.NEW_HISTORY, DatasetRole.NEW_PENDING]
        return [
            DatasetRole.NEW_HISTORY,
            DatasetRole.CANCEL_HISTORY,
            DatasetRole.CANCEL_PENDING,
        ]

    def refresh(self, force: bool = False) -> DataSourceInfo:
        self.store.refresh(force=force)
        return self.info()

    def info(self) -> DataSourceInfo:
        records = self.store.records([self.pending_role])
        states = self.store.import_states(self.analysis_roles)
        version_material = "|".join(
            sorted(f"{row['dataset_role']}:{row['source_version']}" for row in states)
        )
        source_version = (
            hashlib.sha256(version_material.encode("utf-8")).hexdigest()
            if version_material
            else ""
        )
        modified_values = [
            datetime.fromisoformat(row["source_modified_at"])
            for row in states
            if row["source_modified_at"]
        ]
        return DataSourceInfo(
            available=True,
            path=str(self.store.path),
            source_version=source_version,
            modified_at=max(modified_values, default=None),
            record_count=len(records),
            warnings=self.store.warnings,
            business_type=self.business_type,
        )

    def list_applications(
        self,
        query: str = "",
        page: int = 1,
        page_size: int = 50,
        application_status: str = "",
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> tuple[list[ApplicationRecord], int]:
        query_text = text(query).lower()
        records = self.store.records([self.pending_role])
        if query_text:
            records = [
                record
                for record in records
                if query_text in record.application_no.lower()
                or query_text in record.company_name.lower()
                or query_text in record.unified_social_credit_code.lower()
            ]
        if application_status:
            records = [
                record
                for record in records
                if record.application_status == application_status
            ]
        if date_from:
            records = [
                record
                for record in records
                if record.application_time
                and record.application_time.date() >= date_from
            ]
        if date_to:
            records = [
                record
                for record in records
                if record.application_time
                and record.application_time.date() <= date_to
            ]
        total = len(records)
        start = max(page - 1, 0) * page_size
        return records[start : start + page_size], total

    def get_application(self, application_no: str) -> ApplicationRecord:
        number = identifier(application_no)
        for record in self.store.records([self.pending_role]):
            if record.application_no == number:
                return record
        raise KeyError(f"申请单不存在于待审核业务表: {application_no}")

    def get_applications(self, application_nos: list[str]) -> list[ApplicationRecord]:
        return [self.get_application(number) for number in application_nos]

    def get_all_for_analysis(self) -> list[ApplicationRecord]:
        records = self.store.records(self.analysis_roles)
        by_key: dict[tuple[BusinessType, str], ApplicationRecord] = {}
        for record in records:
            by_key[(record.business_type, record.application_no)] = record
        return list(by_key.values())
