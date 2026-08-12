from __future__ import annotations

import hashlib
import io
import shutil
import threading
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from card_audit.models import ApplicationRecord, DataSourceInfo
from card_audit.normalization import identifier, parse_datetime, text


HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "application_no": ("申请单编号", "申请编号"),
    "unified_social_credit_code": ("统一社会信用代码", "社会信用代码"),
    "company_name": ("单位名称", "企业名称"),
    "application_type": ("申请单类型", "业务类型"),
    "card_type": ("申请卡类型", "卡类型"),
    "data_source": ("数据来源",),
    "application_status": ("申请单状态", "状态"),
    "application_time": ("申请时间", "办理时间"),
    "issuing_agency": ("制卡机构",),
    "legal_card_no": ("法人卡号",),
    "operator_card_no": ("操作员卡号",),
    "agent_name": ("经办人", "经办人姓名"),
    "agent_id": ("经办人身份证", "经办人身份证号", "经办人证件号码"),
    "agent_phone": ("经办人电话", "经办人手机号"),
    "company_address": ("企业地址", "单位地址", "主要经营场所", "住所"),
    "legal_person_name": ("法定代表人姓名", "法人姓名", "法定代表人"),
    "legal_person_id": ("法人身份证号码", "法人证件号", "法人身份证号"),
    "legal_person_phone": ("法人电话", "法定代表人电话"),
    "operator_name": ("操作员姓名",),
    "operator_id": ("操作员证件号码", "操作员身份证号", "操作员证件号"),
    "operator_phone": ("操作员电话", "操作员手机号"),
    "mailing_info": ("邮寄信息", "邮寄地址"),
    "government_check_status": ("政务平台核验结果", "政务核验结果"),
    "face_check_status": ("人脸识别核验结果", "人脸核验结果"),
    "seal_check_status": ("公章核验结果", "企业公章核验结果"),
    "signature_check_status": ("字迹核验结果", "签名核验结果"),
}


def _normalized_header(value: Any) -> str:
    return text(value).replace("\t", "").replace(" ", "")


class ExcelApplicationDataSource:
    """Read-only Excel data source. The source workbook is never modified."""

    def __init__(self, path: Path, snapshot_dir: Path | None = None) -> None:
        self.path = Path(path)
        self.snapshot_dir = Path(snapshot_dir) if snapshot_dir else None
        self._lock = threading.RLock()
        self._records: list[ApplicationRecord] = []
        self._by_application_no: dict[str, ApplicationRecord] = {}
        self._info = DataSourceInfo(available=False, path=str(self.path))

    def refresh(self, force: bool = False) -> DataSourceInfo:
        with self._lock:
            if not self.path.exists():
                self._records = []
                self._by_application_no = {}
                self._info = DataSourceInfo(
                    available=False,
                    path=str(self.path),
                    warnings=["Excel 数据源不存在，请配置 CARD_AUDIT_EXCEL_PATH"],
                )
                return self._info

            stat = self.path.stat()
            if (
                not force
                and self._info.available
                and self._info.modified_at
                and self._info.modified_at.timestamp() == stat.st_mtime
            ):
                return self._info

            source_bytes = self.path.read_bytes()
            source_version = hashlib.sha256(source_bytes).hexdigest()
            if not force and source_version == self._info.source_version:
                self._info.modified_at = datetime.fromtimestamp(stat.st_mtime)
                return self._info

            if self.snapshot_dir:
                self.snapshot_dir.mkdir(parents=True, exist_ok=True)
                snapshot_path = self.snapshot_dir / f"{source_version}.xlsx"
                if not snapshot_path.exists():
                    snapshot_path.write_bytes(source_bytes)

            workbook = load_workbook(
                io.BytesIO(source_bytes), read_only=True, data_only=True
            )
            sheet = workbook.active
            rows = sheet.iter_rows(values_only=True)
            try:
                header_row = next(rows)
            except StopIteration:
                header_row = ()

            headers = [_normalized_header(value) for value in header_row]
            header_to_index = {header: idx for idx, header in enumerate(headers) if header}
            field_indexes: dict[str, int] = {}
            warnings: list[str] = []
            for field_name, aliases in HEADER_ALIASES.items():
                for alias in aliases:
                    index = header_to_index.get(_normalized_header(alias))
                    if index is not None:
                        field_indexes[field_name] = index
                        break

            required = ("application_no", "unified_social_credit_code", "company_name")
            missing = [field for field in required if field not in field_indexes]
            if missing:
                workbook.close()
                aliases = {key: HEADER_ALIASES[key][0] for key in missing}
                raise ValueError(f"Excel 缺少必要字段: {', '.join(aliases.values())}")

            records: list[ApplicationRecord] = []
            for source_row, row in enumerate(rows, start=2):
                if not any(value is not None and text(value) for value in row):
                    continue
                raw_data = {
                    headers[idx] or f"未命名列{idx + 1}": value
                    for idx, value in enumerate(row)
                    if idx < len(headers)
                }

                def get(field: str) -> Any:
                    idx = field_indexes.get(field)
                    return row[idx] if idx is not None and idx < len(row) else None

                application_no = identifier(get("application_no"))
                if not application_no:
                    warnings.append(f"第 {source_row} 行缺少申请单编号，已跳过")
                    continue
                data_warnings: list[str] = []
                if get("application_time") and not parse_datetime(get("application_time")):
                    data_warnings.append("申请时间格式无法识别")
                record = ApplicationRecord(
                    record_id=f"{application_no}@{source_row}",
                    application_no=application_no,
                    unified_social_credit_code=identifier(get("unified_social_credit_code")),
                    company_name=text(get("company_name")),
                    application_type=text(get("application_type")),
                    card_type=text(get("card_type")),
                    data_source=text(get("data_source")),
                    application_status=text(get("application_status")),
                    application_time=parse_datetime(get("application_time")),
                    issuing_agency=text(get("issuing_agency")),
                    legal_card_no=identifier(get("legal_card_no")),
                    operator_card_no=identifier(get("operator_card_no")),
                    agent_name=text(get("agent_name")),
                    agent_id=identifier(get("agent_id")),
                    agent_phone=text(get("agent_phone")),
                    company_address=text(get("company_address")),
                    legal_person_name=text(get("legal_person_name")),
                    legal_person_id=identifier(get("legal_person_id")),
                    legal_person_phone=text(get("legal_person_phone")),
                    operator_name=text(get("operator_name")),
                    operator_id=identifier(get("operator_id")),
                    operator_phone=text(get("operator_phone")),
                    mailing_info=text(get("mailing_info")),
                    government_check_status=text(get("government_check_status")),
                    face_check_status=text(get("face_check_status")),
                    seal_check_status=text(get("seal_check_status")),
                    signature_check_status=text(get("signature_check_status")),
                    source_row=source_row,
                    source_version=source_version,
                    raw_data={key: text(value) for key, value in raw_data.items()},
                    data_warnings=data_warnings,
                )
                records.append(record)
            workbook.close()

            counts = Counter(record.application_no for record in records)
            duplicates = sorted(key for key, count in counts.items() if count > 1)
            if duplicates:
                warnings.append("存在重复申请单编号；检索时默认返回 Excel 中第一条记录")
            by_application_no: dict[str, ApplicationRecord] = {}
            for record in records:
                by_application_no.setdefault(record.application_no, record)

            self._records = records
            self._by_application_no = by_application_no
            self._info = DataSourceInfo(
                available=True,
                path=str(self.path),
                source_version=source_version,
                modified_at=datetime.fromtimestamp(stat.st_mtime),
                record_count=len(records),
                duplicate_application_nos=duplicates,
                warnings=warnings,
            )
            return self._info

    def info(self) -> DataSourceInfo:
        with self._lock:
            return self._info.model_copy(deep=True)

    def list_applications(
        self,
        query: str = "",
        page: int = 1,
        page_size: int = 50,
        application_status: str = "",
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> tuple[list[ApplicationRecord], int]:
        self._ensure_loaded()
        query_text = text(query).lower()
        with self._lock:
            records = self._records
            if query_text:
                records = [
                    record
                    for record in records
                    if query_text in record.application_no.lower()
                    or query_text in record.company_name.lower()
                    or query_text in record.unified_social_credit_code.lower()
                    or query_text in record.agent_name.lower()
                    or query_text in record.operator_name.lower()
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
                    if record.application_time and record.application_time.date() >= date_from
                ]
            if date_to:
                records = [
                    record
                    for record in records
                    if record.application_time and record.application_time.date() <= date_to
                ]
            total = len(records)
            start = max(page - 1, 0) * page_size
            return [item.model_copy(deep=True) for item in records[start : start + page_size]], total

    def get_application(self, application_no: str) -> ApplicationRecord:
        self._ensure_loaded()
        with self._lock:
            record = self._by_application_no.get(identifier(application_no))
            if not record:
                raise KeyError(f"申请单不存在: {application_no}")
            return record.model_copy(deep=True)

    def get_applications(self, application_nos: list[str]) -> list[ApplicationRecord]:
        return [self.get_application(number) for number in application_nos]

    def get_all_for_analysis(self) -> list[ApplicationRecord]:
        self._ensure_loaded()
        with self._lock:
            return [item.model_copy(deep=True) for item in self._records]

    def _ensure_loaded(self) -> None:
        if not self._info.available:
            self.refresh()
        if not self._info.available:
            raise FileNotFoundError(self._info.path)
