from __future__ import annotations

from datetime import date
from typing import Protocol

from card_audit.models import ApplicationRecord, BusinessType, DataSourceInfo


class ApplicationDataSource(Protocol):
    def refresh(
        self, force: bool = False, business_type: BusinessType | None = None
    ) -> DataSourceInfo:
        ...

    def info(self, business_type: BusinessType | None = None) -> DataSourceInfo:
        ...

    def infos(self) -> dict[BusinessType, DataSourceInfo]:
        ...

    def list_applications(
        self,
        query: str = "",
        page: int = 1,
        page_size: int = 50,
        application_status: str = "",
        date_from: date | None = None,
        date_to: date | None = None,
        business_type: BusinessType = BusinessType.NEW,
    ) -> tuple[list[ApplicationRecord], int]:
        ...

    def get_application(
        self, application_no: str, business_type: BusinessType = BusinessType.NEW
    ) -> ApplicationRecord:
        ...

    def get_applications(
        self, application_nos: list[str], business_type: BusinessType = BusinessType.NEW
    ) -> list[ApplicationRecord]:
        ...

    def get_all_for_analysis(
        self, business_type: BusinessType = BusinessType.NEW
    ) -> list[ApplicationRecord]:
        ...
