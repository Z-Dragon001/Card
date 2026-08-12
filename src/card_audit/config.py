from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CARD_AUDIT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "海关制卡智能辅助审核系统"
    app_version: str = "0.1.0"
    host: str = "127.0.0.1"
    port: int = 8000
    data_source_type: Literal["excel", "customs_api"] = "excel"
    excel_path: Path = Path("data/applications.xlsx")
    customs_api_base_url: str = ""
    customs_api_api_key: str = ""
    customs_api_timeout_seconds: float = Field(default=30, ge=1, le=300)
    system_db_path: Path = Path("data/system.db")
    snapshot_dir: Path = Path("data/snapshots")
    rule_config_path: Path = Path("config/rules.json")

    llm_provider: Literal["disabled", "openai_compatible"] = "disabled"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_allow_raw_pii: bool = False
    llm_timeout_seconds: float = Field(default=60, ge=1, le=600)

    enterprise_provider: Literal["disabled", "http"] = "disabled"
    enterprise_base_url: str = ""
    enterprise_api_key: str = ""
    enterprise_timeout_seconds: float = Field(default=20, ge=1, le=120)

    batch_max_workers: int = Field(default=2, ge=1, le=8)
    batch_max_records: int = Field(default=5000, ge=1, le=100_000)


@lru_cache
def get_settings() -> Settings:
    return Settings()
