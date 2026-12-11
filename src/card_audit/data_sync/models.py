from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator

BUSINESSES={'NEW':'新办','REPLACE':'补办','CANCEL':'注销','CHANGE':'变更'}
STATUSES={'已提交':'apply','受理中':'accept','制卡中':'docard','需提供介质':'nocard',
          '暂存':'temp','导入中':'imp','已处理':'ok','退单':'reject','强制办结':'pass'}
HOT_STATUSES=('已提交','受理中','制卡中')
# 流转中：状态仍可能变化，需要周期性重扫。
WARM_STATUSES=('需提供介质','暂存','导入中')
# 终态：状态不再流转。退单后重新提交会生成新的申请单号，原单永久保持退单。
TERMINAL_STATUSES=('已处理','强制办结','退单')
# 办结终态：只有这些状态存在"办结资料"(initFinishPage2)。
CARD_COMPLETED_STATUSES=('已处理','强制办结')


def today_cn():
    return datetime.now(ZoneInfo('Asia/Shanghai')).date()


class SyncSettings(BaseModel):
    model_config=ConfigDict(extra='forbid')
    start_date: date|None=None
    business_types: list[str]=Field(default_factory=lambda:list(BUSINESSES))
    statuses: list[str]=Field(default_factory=lambda:list(STATUSES))
    hot_interval_seconds: int=Field(default=60,ge=15,le=86400)
    warm_interval_seconds: int=Field(default=300,ge=30,le=604800)
    recent_interval_seconds: int=Field(default=900,ge=60,le=604800)
    terminal_scan_interval_seconds: int=Field(default=3600,ge=300,le=604800)
    recent_days: int=Field(default=3,ge=1,le=90)
    history_interval_seconds: int=Field(default=86400,ge=300,le=2592000)
    active_detail_interval_seconds: int=Field(default=300,ge=60,le=604800)
    final_detail_interval_seconds: int=Field(default=86400,ge=300,le=2592000)
    face_refresh_interval_seconds: int=Field(default=604800,ge=300,le=2592000)
    resume_overlap_days: int=Field(default=1,ge=1,le=30)
    auto_resume: bool=True
    browser: str='edge'
    min_request_interval_seconds: float=Field(default=1.5,ge=1.5,le=60)
    pause_every: int=Field(default=6,ge=1,le=100)
    pause_seconds: float=Field(default=12,ge=1,le=300)
    max_pages: int=Field(default=200,ge=1,le=10000)
    page_size: int=Field(default=100,ge=10,le=100)
    retry_limit: int=Field(default=3,ge=1,le=10)

    @field_validator('start_date')
    @classmethod
    def valid_date(cls,value):
        if value and (value>today_cn() or value<date(2000,1,1)):
            raise ValueError('起始日期须在 2000-01-01 至今天之间')
        return value

    @field_validator('business_types','statuses')
    @classmethod
    def valid_scope(cls,value,info):
        allowed=BUSINESSES if info.field_name=='business_types' else STATUSES
        if not value or any(item not in allowed for item in value):raise ValueError('请选择有效的业务和状态范围')
        return list(dict.fromkeys(value))

    @field_validator('browser')
    @classmethod
    def valid_browser(cls,value):
        if value not in ('edge','chrome'):raise ValueError('浏览器仅支持 Edge 或 Chrome')
        return value


@dataclass
class ListPage:
    rows: list[dict[str,Any]]
    total: int
    verified: bool=True


@dataclass
class Component:
    fields: dict[str,Any]
    quality: str='COMPLETE'


class SourceError(Exception):
    pass


class LoginRequired(SourceError):
    pass


class FilterMismatch(SourceError):
    pass
