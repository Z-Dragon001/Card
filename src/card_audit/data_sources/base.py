from __future__ import annotations

from datetime import date
from typing import Protocol

from card_audit.models import ApplicationRecord, DataSourceInfo


class ApplicationDataSource(Protocol):
    def refresh(self, force: bool = False) -> DataSourceInfo: ...

    def info(self) -> DataSourceInfo: ...

    def list_applications(
        self,
        query: str = "",
        page: int = 1,
        page_size: int = 50,
        application_status: str = "",
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> tuple[list[ApplicationRecord], int]: ...

    def get_application(self, application_no: str) -> ApplicationRecord: ...

    def get_applications(self, application_nos: list[str]) -> list[ApplicationRecord]: ...

    def get_all_for_analysis(self) -> list[ApplicationRecord]: ...
