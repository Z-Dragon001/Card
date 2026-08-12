from __future__ import annotations

from typing import Protocol

import httpx

from card_audit.config import Settings
from card_audit.models import ApplicationRecord, EnterpriseCheck


class EnterpriseInfoProvider(Protocol):
    def check(self, record: ApplicationRecord) -> EnterpriseCheck: ...


class DisabledEnterpriseInfoProvider:
    def check(self, record: ApplicationRecord) -> EnterpriseCheck:
        return EnterpriseCheck(
            available=False,
            provider="disabled",
            message="企业信息接口未启用，生命周期相关规则未核验",
        )


class HttpEnterpriseInfoProvider:
    """Adapter for an enterprise-data proxy maintained by the deployment site.

    Expected endpoint: GET /company-check?credit_code=...&legal_person_name=...
    The proxy may connect to Qichacha during development or an internal data
    service in production without changing the audit application.
    """

    def __init__(self, base_url: str, api_key: str, timeout: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def check(self, record: ApplicationRecord) -> EnterpriseCheck:
        if not self.base_url:
            return EnterpriseCheck(
                available=False,
                provider="http",
                message="企业信息接口地址未配置",
            )
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        try:
            response = httpx.get(
                f"{self.base_url}/company-check",
                params={
                    "credit_code": record.unified_social_credit_code,
                    "legal_person_name": record.legal_person_name,
                },
                headers=headers,
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
            payload.setdefault("available", True)
            payload.setdefault("provider", "http")
            payload.setdefault("message", "企业信息核验完成")
            return EnterpriseCheck.model_validate(payload)
        except (httpx.HTTPError, ValueError) as exc:
            return EnterpriseCheck(
                available=False,
                provider="http",
                message=f"企业信息接口调用失败：{type(exc).__name__}",
            )


def build_enterprise_provider(settings: Settings) -> EnterpriseInfoProvider:
    if settings.enterprise_provider == "http":
        return HttpEnterpriseInfoProvider(
            settings.enterprise_base_url,
            settings.enterprise_api_key,
            settings.enterprise_timeout_seconds,
        )
    return DisabledEnterpriseInfoProvider()

