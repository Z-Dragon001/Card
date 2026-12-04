from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Payload(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class ExternalConfig(Payload):
    name: str = Field(default='外部模型', max_length=100)
    base_url: str = Field(default='', max_length=2000)
    model: str = Field(default='', max_length=200)
    api_key: str = Field(default='', max_length=8192, repr=False)
    clear_api_key: bool = False
    allow_http: bool = False
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    concurrency: int = Field(default=1, ge=1, le=8)

    @model_validator(mode='after')
    def address(self):
        if self.base_url:
            url = urlsplit(self.base_url)
            if not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ValueError('API 地址不能包含账号、查询参数或片段')
            if url.scheme not in {'http', 'https'}:
                raise ValueError('API 地址必须为 HTTP 或 HTTPS')
            if url.scheme == 'http' and url.hostname not in {'localhost','127.0.0.1','::1'} and not self.allow_http:
                raise ValueError('内网 HTTP 地址需要明确允许未加密连接')
            self.base_url = self.base_url.rstrip('/')
        return self


class ModelSave(Payload):
    version: int = Field(ge=0)
    source: Literal['local', 'external']
    external: ExternalConfig | None = None
    activate: bool = False
    test_id: str = ''
    auto_start: bool = False


class QccSave(Payload):
    version: int = Field(ge=0)
    enabled: bool = True
    api_key: str = Field(default='', max_length=1024, repr=False)
    secret_key: str = Field(default='', max_length=4096, repr=False)
    clear_api_key: bool = False
    clear_secret_key: bool = False
    timeout_seconds: int = Field(default=20, ge=1, le=120)
    max_pages: int = Field(default=100, ge=1, le=1000)
    cache_ttl_days: int = Field(default=30, ge=1, le=365)


class QccTest(QccSave):
    api_code: Literal['2001','410','739','740','741'] = '2001'
    search_key: str = Field(min_length=2, max_length=1000)


class Deployment(Payload):
    check_id: str
    model_file: str = Field(default='', max_length=1000)
    model_name: str = Field(default='local-model', min_length=1, max_length=100, pattern=r'^[\w.\-]+$')
    device: Literal['cpu', 'cuda', 'cann'] = 'cpu'
    gpu_index: int = Field(default=0, ge=0, le=255)
    context_length: int = Field(default=4096, ge=512, le=131072)
    concurrency: int = Field(default=1, ge=1, le=8)
    port: int = Field(default=8091, ge=1024, le=65535)


class StopRequest(Payload):
    force: bool = False


class RuntimeInstall(Payload):
    backend: Literal['cpu','cuda','cann'] = 'cpu'
