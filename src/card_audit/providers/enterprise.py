from __future__ import annotations

from typing import Protocol

import httpx

from card_audit.config import Settings
from card_audit.enterprise_cache import EnterpriseCacheStore
from card_audit.models import ApplicationRecord, EnterpriseCheck


class EnterpriseInfoProvider(Protocol):
    def check(self, record: ApplicationRecord) -> EnterpriseCheck:
        ...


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


class CachedEnterpriseInfoProvider:
    def __init__(
        self,
        provider: EnterpriseInfoProvider,
        cache: EnterpriseCacheStore,
        api_code: str,
    ) -> None:
        self.provider = provider
        self.cache = cache
        self.api_code = api_code

    def check(self, record: ApplicationRecord) -> EnterpriseCheck:
        credit_code = record.unified_social_credit_code
        if not credit_code:
            return self.provider.check(record)
        cached = self.cache.get_valid(credit_code, self.api_code)
        if cached is not None:
            result = EnterpriseCheck.model_validate(cached)
            result.provider = f"{result.provider}:cache"
            result.message = "使用企业信息本地缓存"
            return result
        result = self.provider.check(record)
        self.cache.log_call(
            credit_code, self.api_code, result.available, result.message
        )
        if result.available:
            self.cache.put(credit_code, self.api_code, result.model_dump(mode="json"))
        return result


def build_enterprise_provider(
    settings: Settings, cache: EnterpriseCacheStore | None = None
) -> EnterpriseInfoProvider:
    if settings.enterprise_provider == "http":
        provider: EnterpriseInfoProvider = HttpEnterpriseInfoProvider(
            settings.enterprise_base_url,
            settings.enterprise_api_key,
            settings.enterprise_timeout_seconds,
        )
        if cache is not None:
            provider = CachedEnterpriseInfoProvider(
                provider, cache, settings.enterprise_api_code
            )
        return provider
    return DisabledEnterpriseInfoProvider()
