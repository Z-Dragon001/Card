from __future__ import annotations

from card_audit.config import Settings
from card_audit.data_sources.base import ApplicationDataSource
from card_audit.data_sources.customs_api import CustomsApiApplicationDataSource
from card_audit.data_sources.excel import ExcelApplicationDataSource


def build_data_source(settings: Settings) -> ApplicationDataSource:
    if settings.data_source_type == "customs_api":
        return CustomsApiApplicationDataSource(
            settings.customs_api_base_url,
            settings.customs_api_api_key,
            settings.customs_api_timeout_seconds,
        )
    return ExcelApplicationDataSource(settings.excel_path, settings.snapshot_dir)

