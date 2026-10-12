from __future__ import annotations

from datetime import date

from card_audit.data_sources.base import ApplicationDataSource
from card_audit.models import ApplicationRecord, BusinessType, DataSourceInfo


class BusinessDataSourceRouter:
    """Route NEW and CANCEL requests to independent sources."""

    def __init__(self, sources: dict[BusinessType, ApplicationDataSource]) -> None:
        self._sources = sources

    def _source(self, business_type: BusinessType) -> ApplicationDataSource:
        source = self._sources.get(business_type)
        if source is None:
            raise FileNotFoundError(f"{business_type.value} 业务数据源尚未配置")
        return source

    def refresh(
        self, force: bool = False, business_type: BusinessType | None = None
    ) -> DataSourceInfo:
        if business_type is not None:
            return self._source(business_type).refresh(force)
        return self._aggregate(
            [source.refresh(force) for source in self._sources.values()]
        )

    def info(self, business_type: BusinessType | None = None) -> DataSourceInfo:
        if business_type is not None:
            return self._source(business_type).info()
        return self._aggregate([source.info() for source in self._sources.values()])

    def infos(self) -> dict[BusinessType, DataSourceInfo]:
        return {kind: source.info() for kind, source in self._sources.items()}

    @staticmethod
    def _aggregate(infos: list[DataSourceInfo]) -> DataSourceInfo:
        if not infos:
            return DataSourceInfo(available=False, path="", warnings=["未配置业务数据源"])
        paths = list(dict.fromkeys(item.path for item in infos if item.path))
        source_versions = list(
            dict.fromkeys(item.source_version for item in infos if item.source_version)
        )
        return DataSourceInfo(
            available=any(item.available for item in infos),
            path="; ".join(paths),
            source_version="|".join(source_versions),
            modified_at=max(
                (item.modified_at for item in infos if item.modified_at), default=None
            ),
            record_count=sum(item.record_count for item in infos),
            duplicate_application_nos=sorted(
                {number for item in infos for number in item.duplicate_application_nos}
            ),
            warnings=list(
                dict.fromkeys(
                    warning for item in infos for warning in item.warnings
                )
            ),
        )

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
        return self._source(business_type).list_applications(
            query, page, page_size, application_status, date_from, date_to
        )

    def get_application(
        self, application_no: str, business_type: BusinessType = BusinessType.NEW
    ) -> ApplicationRecord:
        return self._source(business_type).get_application(application_no)

    def get_applications(
        self, application_nos: list[str], business_type: BusinessType = BusinessType.NEW
    ) -> list[ApplicationRecord]:
        return self._source(business_type).get_applications(application_nos)

    def get_all_for_analysis(
        self, business_type: BusinessType = BusinessType.NEW
    ) -> list[ApplicationRecord]:
        return self._source(business_type).get_all_for_analysis()
