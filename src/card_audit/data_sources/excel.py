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

from card_audit.models import (
    ApplicationRecord,
    BusinessType,
    DataSourceInfo,
    OperatorApplicant,
    OperatorListCompleteness,
    OperatorRequestState,
    RequestedCardType,
)
from card_audit.normalization import identifier, parse_datetime, text


HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "application_no": ("申请单编号", "申请编号", "注销申请单编号"),
    "unified_social_credit_code": ("统一社会信用代码", "社会信用代码"),
    "company_name": ("单位名称", "企业名称"),
    "application_type": ("申请单类型", "业务类型"),
    "card_type": ("申请卡类型", "卡类型"),
    "data_source": ("数据来源",),
    "application_status": ("申请单状态", "状态"),
    "application_time": ("申请时间", "办理时间", "申请制卡时间"),
    "cancellation_time": ("注销卡时间", "注销时间", "注销申请时间"),
    "established_at": ("企业成立日期", "成立日期", "注册日期"),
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


def parse_requested_card_types(value: Any) -> list[RequestedCardType]:
    """Normalize values such as ``法人卡、操作员卡`` from the existing workbook."""
    raw = text(value).replace("，", "、").replace(",", "、").replace("/", "、")
    result: list[RequestedCardType] = []
    if "法人卡" in raw:
        result.append(RequestedCardType.LEGAL)
    if "操作员卡" in raw:
        result.append(RequestedCardType.OPERATOR)
    return result


def _operator_identity(operator: OperatorApplicant) -> str:
    return (
        operator.person_id
        or f"{operator.name}|{operator.phone}|{operator.card_no}"
    )


class ExcelApplicationDataSource:
    """Read-only Excel data source. The source workbook is never modified."""

    def __init__(
        self,
        path: Path,
        snapshot_dir: Path | None = None,
        business_type: BusinessType = BusinessType.NEW,
    ) -> None:
        self.path = Path(path)
        self.snapshot_dir = Path(snapshot_dir) if snapshot_dir else None
        self.business_type = business_type
        self._lock = threading.RLock()
        self._records: list[ApplicationRecord] = []
        self._by_application_no: dict[str, ApplicationRecord] = {}
        self._info = DataSourceInfo(
            available=False, path=str(self.path), business_type=business_type
        )

    def refresh(self, force: bool = False) -> DataSourceInfo:
        with self._lock:
            if not self.path.exists():
                self._records = []
                self._by_application_no = {}
                self._info = DataSourceInfo(
                    available=False,
                    path=str(self.path),
                    business_type=self.business_type,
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
            warnings: list[str] = []
            records: list[ApplicationRecord] = []
            for sheet in workbook.worksheets:
                rows = sheet.iter_rows(values_only=True)
                try:
                    header_row = next(rows)
                except StopIteration:
                    continue
                headers = [_normalized_header(value) for value in header_row]
                header_to_index = {
                    header: idx for idx, header in enumerate(headers) if header
                }
                field_indexes: dict[str, int] = {}
                for field_name, aliases in HEADER_ALIASES.items():
                    for alias in aliases:
                        index = header_to_index.get(_normalized_header(alias))
                        if index is not None:
                            field_indexes[field_name] = index
                            break

                required = (
                    "application_no",
                    "unified_social_credit_code",
                    "company_name",
                )
                missing = [field for field in required if field not in field_indexes]
                if missing:
                    aliases = {key: HEADER_ALIASES[key][0] for key in missing}
                    warnings.append(
                        f"工作表“{sheet.title}”缺少必要字段："
                        f"{', '.join(aliases.values())}，已跳过"
                    )
                    continue

                missing_application_rows = 0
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
                        missing_application_rows += 1
                        continue
                    application_time = parse_datetime(get("application_time"))
                    cancellation_time = parse_datetime(get("cancellation_time"))
                    if self.business_type == BusinessType.CANCEL:
                        application_time = application_time or cancellation_time
                        cancellation_time = cancellation_time or application_time
                    data_warnings: list[str] = []
                    if get("application_time") and not application_time:
                        data_warnings.append("申请时间格式无法识别")
                    if get("cancellation_time") and not cancellation_time:
                        data_warnings.append("注销卡时间格式无法识别")
                    requested_card_types = parse_requested_card_types(get("card_type"))
                    operator_values = (
                        text(get("operator_name")),
                        identifier(get("operator_id")),
                        text(get("operator_phone")),
                        identifier(get("operator_card_no")),
                    )
                    has_operator_data = any(operator_values)
                    if RequestedCardType.OPERATOR in requested_card_types:
                        operator_request_state = OperatorRequestState.REQUESTED
                        completeness = OperatorListCompleteness.PARTIAL
                        if not has_operator_data:
                            data_warnings.append("申请了操作员卡但当前表未提供操作员明细")
                    elif RequestedCardType.LEGAL in requested_card_types and not has_operator_data:
                        operator_request_state = OperatorRequestState.NONE
                        completeness = OperatorListCompleteness.COMPLETE
                    elif has_operator_data:
                        operator_request_state = OperatorRequestState.UNKNOWN
                        completeness = OperatorListCompleteness.UNKNOWN
                        data_warnings.append("申请卡类型与操作员字段不一致")
                    else:
                        operator_request_state = OperatorRequestState.UNKNOWN
                        completeness = OperatorListCompleteness.UNKNOWN
                    operators = (
                        [
                            OperatorApplicant(
                                sequence=1,
                                name=operator_values[0],
                                person_id=operator_values[1],
                                phone=operator_values[2],
                                card_no=operator_values[3],
                                source_sheet=sheet.title,
                                source_row=source_row,
                            )
                        ]
                        if has_operator_data
                        else []
                    )
                    record = ApplicationRecord(
                        record_id=(
                            f"{self.business_type.value}:{application_no}"
                            f"@{sheet.title}:{source_row}"
                        ),
                        application_no=application_no,
                        business_type=self.business_type,
                        unified_social_credit_code=identifier(
                            get("unified_social_credit_code")
                        ),
                        company_name=text(get("company_name")),
                        application_type=text(get("application_type")),
                        card_type=text(get("card_type")),
                        data_source=text(get("data_source")),
                        application_status=text(get("application_status")),
                        application_time=application_time,
                        cancellation_time=cancellation_time,
                        established_at=parse_datetime(get("established_at")),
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
                        requested_card_types=requested_card_types,
                        operator_request_state=operator_request_state,
                        operator_list_completeness=completeness,
                        operators=operators,
                        mailing_info=text(get("mailing_info")),
                        government_check_status=text(
                            get("government_check_status")
                        ),
                        face_check_status=text(get("face_check_status")),
                        seal_check_status=text(get("seal_check_status")),
                        signature_check_status=text(
                            get("signature_check_status")
                        ),
                        source_row=source_row,
                        source_sheet=sheet.title,
                        source_version=source_version,
                        raw_data={key: text(value) for key, value in raw_data.items()},
                        data_warnings=data_warnings,
                    )
                    records.append(record)
                if missing_application_rows:
                    warnings.append(
                        f"工作表“{sheet.title}”有 {missing_application_rows} 行"
                        "缺少申请单编号，已跳过"
                    )
            workbook.close()

            if not records and warnings:
                raise ValueError("；".join(warnings))

            counts = Counter(record.application_no for record in records)
            duplicates = sorted(key for key, count in counts.items() if count > 1)
            if duplicates:
                warnings.append("存在重复申请单编号；已按申请单合并操作员明细")

            merged_records: list[ApplicationRecord] = []
            grouped: dict[str, list[ApplicationRecord]] = {}
            for record in records:
                grouped.setdefault(record.application_no, []).append(record)
            for application_no, grouped_records in grouped.items():
                merged = grouped_records[0].model_copy(deep=True)
                merged.requested_card_types = list(
                    dict.fromkeys(
                        card_type
                        for item in grouped_records
                        for card_type in item.requested_card_types
                    )
                )
                operators: list[OperatorApplicant] = []
                seen: set[str] = set()
                for item in grouped_records:
                    for operator in item.operators:
                        identity = _operator_identity(operator)
                        if not identity or identity in seen:
                            continue
                        seen.add(identity)
                        operators.append(
                            operator.model_copy(update={"sequence": len(operators) + 1})
                        )
                merged.operators = operators
                if RequestedCardType.OPERATOR in merged.requested_card_types:
                    merged.operator_request_state = OperatorRequestState.REQUESTED
                elif operators:
                    merged.operator_request_state = OperatorRequestState.UNKNOWN
                elif RequestedCardType.LEGAL in merged.requested_card_types:
                    merged.operator_request_state = OperatorRequestState.NONE
                else:
                    merged.operator_request_state = OperatorRequestState.UNKNOWN
                if merged.operator_request_state == OperatorRequestState.NONE:
                    merged.operator_list_completeness = OperatorListCompleteness.COMPLETE
                elif merged.operator_request_state == OperatorRequestState.REQUESTED:
                    merged.operator_list_completeness = OperatorListCompleteness.PARTIAL
                if operators:
                    first = operators[0]
                    merged.operator_name = first.name
                    merged.operator_id = first.person_id
                    merged.operator_phone = first.phone
                    merged.operator_card_no = first.card_no
                merged.data_warnings = list(
                    dict.fromkeys(
                        warning
                        for item in grouped_records
                        for warning in item.data_warnings
                    )
                )
                if len(grouped_records) > 1:
                    merged.data_warnings.append(
                        f"申请单 {application_no} 合并了 {len(operators)} 名操作员"
                    )
                merged_records.append(merged)

            records = merged_records
            by_application_no = {record.application_no: record for record in records}

            self._records = records
            self._by_application_no = by_application_no
            self._info = DataSourceInfo(
                available=True,
                path=str(self.path),
                business_type=self.business_type,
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
                    or any(
                        query_text in value.lower()
                        for operator in record.operators
                        for value in (
                            operator.name,
                            operator.person_id,
                            operator.phone,
                            operator.card_no,
                        )
                        if value
                    )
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
            return [
                item.model_copy(deep=True)
                for item in records[start : start + page_size]
            ], total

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
