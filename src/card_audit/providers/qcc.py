"""Direct Qichacha queries. Business failures are never negative risk findings."""
from __future__ import annotations

import hashlib
import time
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from card_audit.enterprise_cache import EnterpriseCacheStore


ENDPOINTS = {
    '2001': ('/EnterpriseInfo/Verify', 'searchKey'),
    '410': ('/ECIV4/GetBasicDetailsByName', 'keyword'),
    '739': ('/ExceptionCheck/GetList', 'searchKey'),
    '740': ('/ShixinCheck/GetList', 'searchKey'),
    '741': ('/ZhixingCheck/GetList', 'searchKey'),
}
PAGED = {'740', '741'}


class QccQuery(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')

    api_code: Literal['2001', '410', '739', '740', '741']
    search_key: str = Field(min_length=2, max_length=1000)
    page_index: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=20)
    refresh: bool = False

    @model_validator(mode='after')
    def validate_pagination(self):
        if self.api_code not in PAGED and (self.page_index != 1 or self.page_size != 20):
            raise ValueError('此接口不支持分页参数')
        return self


class QccResponse(BaseModel):
    provider: str = 'qichacha'
    api_code: str
    search_key: str
    queried_at: str
    http_status: int | None = None
    status: str | None = None
    message: str = ''
    order_number: str | None = None
    success: bool = False
    has_data: bool | None = None
    data: dict[str, Any] | list[Any] | None = None
    paging: dict[str, Any] | None = None
    has_more: bool | None = None
    from_cache: bool = False
    error: str | None = None
    payload: Any = None


class QccClient:
    def __init__(self, api_key: str, secret_key: str, timeout: float = 20,
                 cache: EnterpriseCacheStore | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        self._api_key = api_key
        self._secret_key = secret_key
        self.timeout = timeout
        self.cache = cache
        self.transport = transport

    def _redact(self, value: Any) -> Any:
        if isinstance(value, str):
            for secret in (self._api_key, self._secret_key):
                if secret:
                    value = value.replace(secret, '[REDACTED]')
        elif isinstance(value, dict):
            return {self._redact(k): self._redact(v) for k, v in value.items()}
        elif isinstance(value, list):
            return [self._redact(v) for v in value]
        return value

    def query(self, query: QccQuery) -> QccResponse:
        result = QccResponse(api_code=query.api_code, search_key=query.search_key,
                             queried_at=datetime.now(UTC).isoformat())
        if not self._api_key or not self._secret_key:
            result.error = 'not_configured'
            result.message = '企查查 Key 或 SecretKey 未配置'
            return result

        # Account and pagination isolation; never collide with the legacy proxy cache.
        account = hashlib.sha256(self._api_key.encode()).hexdigest()[:16]
        cache_code = f'qcc:v1:{account}:{query.api_code}:{query.page_index}:{query.page_size}'
        if self.cache and not query.refresh:
            cached = self.cache.get_valid(query.search_key, cache_code)
            if cached is not None:
                result = QccResponse.model_validate(cached)
                result.from_cache = True
                return result

        path, parameter = ENDPOINTS[query.api_code]
        timestamp = str(int(time.time()))
        token = hashlib.md5((self._api_key + timestamp + self._secret_key).encode()).hexdigest().upper()
        params = {'key': self._api_key, parameter: query.search_key}
        if query.api_code in PAGED:
            params.update(pageIndex=str(query.page_index), pageSize=str(query.page_size))
        try:
            # Fixed HTTPS origin; no redirect forwarding and no automatic paid retries.
            with httpx.Client(timeout=self.timeout, transport=self.transport, follow_redirects=False) as client:
                response = client.get('https://api.qichacha.com' + path, params=params,
                                      headers={'Token': token, 'Timespan': timestamp, 'Accept': 'application/json'})
            result.http_status = response.status_code
            try:
                result.payload = self._redact(response.json())
            except ValueError:
                result.error = 'invalid_response'
                result.message = '企查查返回非 JSON 数据，核查未完成'
            if not 200 <= response.status_code < 300:
                result.error = 'http_error'
                result.message = f'企查查 HTTP {response.status_code}，核查未完成'
            elif result.error is None:
                self._interpret(result, query)
        except httpx.HTTPError as exc:
            # HTTP exception messages can embed URLs containing the key.
            result.error = type(exc).__name__
            result.message = f'企查查请求失败：{type(exc).__name__}，核查未完成'

        if self.cache:
            self.cache.log_call(query.search_key, cache_code, result.success,
                                f'{result.status or result.error}: {result.message}')
            if result.success:
                self.cache.put(query.search_key, cache_code, result.model_dump(mode='json'))
        return result

    @staticmethod
    def _interpret(result: QccResponse, query: QccQuery) -> None:
        payload = result.payload
        if not isinstance(payload, dict) or not isinstance(payload.get('Status'), (str, int)):
            QccClient._invalid(result)
            return
        result.status = str(payload['Status'])
        result.message = str(payload.get('Message') or '')
        result.order_number = str(payload['OrderNumber']) if payload.get('OrderNumber') else None
        result.paging = payload.get('Paging') if isinstance(payload.get('Paging'), dict) else None
        if result.status == '201':
            result.success, result.has_data = True, False
            return
        if result.status != '200':
            result.error = 'provider_error'
            return

        data = payload.get('Result')
        if not isinstance(data, dict):
            QccClient._invalid(result)
            return
        if query.api_code == '410':
            if not data.get('Name'):
                QccClient._invalid(result)
                return
            result.data, result.has_data, result.success = data, True, True
            return

        verify = data.get('VerifyResult')
        contents = data.get('Data')
        if verify in (0, '0') and not isinstance(verify, bool) and contents in (None, [], {}):
            result.has_data, result.success = False, True
        elif verify in (1, '1') and not isinstance(verify, bool):
            expected_type = dict if query.api_code == '2001' else list
            if not isinstance(contents, expected_type) or not contents:
                QccClient._invalid(result)
                return
            if isinstance(contents, list) and not all(isinstance(item, dict) and item for item in contents):
                QccClient._invalid(result)
                return
            result.has_data, result.success = True, True
        else:
            QccClient._invalid(result)
            return
        result.data = contents
        if query.api_code in PAGED and result.paging:
            try:
                page = int(result.paging['PageIndex'])
                size = int(result.paging['PageSize'])
                total = int(result.paging['TotalRecords'])
                if page > 0 and size > 0 and total >= 0:
                    result.has_more = page * size < total
            except (KeyError, ValueError, TypeError):
                pass

    @staticmethod
    def _invalid(result: QccResponse) -> None:
        result.error = 'invalid_response'
        result.message = '企查查返回数据结构不符合接口文档，核查未完成'

