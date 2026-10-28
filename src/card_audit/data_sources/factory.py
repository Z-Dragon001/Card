from __future__ import annotations

from card_audit.config import Settings
from card_audit.data_sources.base import ApplicationDataSource
from card_audit.data_sources.business import BusinessDataSourceRouter
from card_audit.data_sources.customs_api import CustomsApiApplicationDataSource
from card_audit.data_sources.database import (
    BusinessDataStore,
    DatabaseApplicationDataSource,
    DatasetRole,
)
from card_audit.data_sources.excel import ExcelApplicationDataSource
from card_audit.models import BusinessType


def build_data_source(settings: Settings) -> ApplicationDataSource:
    if settings.data_source_type == "spider":
        from card_audit.data_sources.spider import SpiderApplicationDataSource
        if settings.spider_db_path.resolve() == settings.system_db_path.resolve():
            raise ValueError("业务数据库与审核数据库必须分开存储")
        return SpiderApplicationDataSource(settings.spider_data_dir, settings.spider_db_path)
    if settings.data_source_type == "customs_api":
        return BusinessDataSourceRouter(
            {
                BusinessType.NEW: CustomsApiApplicationDataSource(
                    settings.customs_api_base_url,
                    settings.customs_api_api_key,
                    settings.customs_api_timeout_seconds,
                )
            }
        )
    if settings.data_source_type == "database":
        store = BusinessDataStore(
            settings.business_db_path,
            {
                DatasetRole.NEW_HISTORY: (
                    settings.new_history_excel_path
                    or settings.new_excel_path
                    or settings.excel_path
                ),
                DatasetRole.NEW_PENDING: settings.new_pending_excel_path,
                DatasetRole.CANCEL_HISTORY: settings.cancel_history_excel_path,
                DatasetRole.CANCEL_PENDING: settings.cancel_pending_excel_path,
            },
        )
        return BusinessDataSourceRouter(
            {
                BusinessType.NEW: DatabaseApplicationDataSource(
                    store, BusinessType.NEW
                ),
                BusinessType.CANCEL: DatabaseApplicationDataSource(
                    store, BusinessType.CANCEL
                ),
            }
        )
    new_source: ApplicationDataSource = ExcelApplicationDataSource(
        settings.new_excel_path or settings.excel_path,
        settings.snapshot_dir / "new",
        BusinessType.NEW,
    )
    sources: dict[BusinessType, ApplicationDataSource] = {
        BusinessType.NEW: new_source
    }
    if settings.cancel_excel_path is not None:
        sources[BusinessType.CANCEL] = ExcelApplicationDataSource(
            settings.cancel_excel_path,
            settings.snapshot_dir / "cancel",
            BusinessType.CANCEL,
        )
    return BusinessDataSourceRouter(sources)
