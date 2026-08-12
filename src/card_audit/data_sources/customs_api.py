from __future__ import annotations

from datetime import UTC, date, datetime

import httpx

from card_audit.models import ApplicationRecord, DataSourceInfo
from card_audit.normalization import text


class CustomsApiApplicationDataSource:
    """Reserved phase-two adapter for an official/internal customs data API.

    Contract:
      GET /audit-data/snapshot -> {source_version, generated_at, items: [...]}

    Cross-company rules require the complete related-record snapshot rather
    than only the application currently open in the official portal.
    """

    def __init__(self, base_url: str, api_key: str = "", timeout: float = 30) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._records: list[ApplicationRecord] = []
        self._by_application_no: dict[str, ApplicationRecord] = {}
        self._info = DataSourceInfo(
            available=False,
            path=self.base_url,
            warnings=["尚未从电子口岸数据 API 获取快照"],
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def refresh(self, force: bool = False) -> DataSourceInfo:
        if not self.base_url:
            self._info = DataSourceInfo(
                available=False,
                path="",
                warnings=["CARD_AUDIT_CUSTOMS_API_BASE_URL 未配置"],
            )
            return self._info
        response = httpx.get(
            f"{self.base_url}/audit-data/snapshot",
            headers=self._headers(),
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        source_version = str(payload["source_version"])
        generated_at = payload.get("generated_at")
        records: list[ApplicationRecord] = []
        for position, item in enumerate(payload.get("items", []), start=1):
            enriched = dict(item)
            enriched.setdefault("source_version", source_version)
            enriched.setdefault("source_row", position)
            enriched.setdefault(
                "record_id", f"{enriched.get('application_no', '')}@api:{position}"
            )
            records.append(ApplicationRecord.model_validate(enriched))
        self._records = records
        self._by_application_no = {
            record.application_no: record for record in records
        }
        self._info = DataSourceInfo(
            available=True,
            path=self.base_url,
            source_version=source_version,
            modified_at=(
                datetime.fromisoformat(generated_at)
                if generated_at
                else datetime.now(UTC)
            ),
            record_count=len(records),
        )
        return self._info

    def info(self) -> DataSourceInfo:
        return self._info.model_copy(deep=True)

    def _ensure_loaded(self) -> None:
        if not self._info.available:
            self.refresh()
        if not self._info.available:
            raise RuntimeError("电子口岸数据 API 不可用")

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
        query = text(query).lower()
        records = self._records
        if query:
            records = [
                record
                for record in records
                if query in record.application_no.lower()
                or query in record.company_name.lower()
                or query in record.unified_social_credit_code.lower()
            ]
        if application_status:
            records = [
                record for record in records
                if record.application_status == application_status
            ]
        if date_from:
            records = [
                record for record in records
                if record.application_time and record.application_time.date() >= date_from
            ]
        if date_to:
            records = [
                record for record in records
                if record.application_time and record.application_time.date() <= date_to
            ]
        start = (page - 1) * page_size
        return [item.model_copy(deep=True) for item in records[start : start + page_size]], len(records)

    def get_application(self, application_no: str) -> ApplicationRecord:
        self._ensure_loaded()
        try:
            return self._by_application_no[application_no].model_copy(deep=True)
        except KeyError as exc:
            raise KeyError(f"申请单不存在: {application_no}") from exc

    def get_applications(self, application_nos: list[str]) -> list[ApplicationRecord]:
        return [self.get_application(number) for number in application_nos]

    def get_all_for_analysis(self) -> list[ApplicationRecord]:
        self._ensure_loaded()
        return [item.model_copy(deep=True) for item in self._records]
