import os
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .bundle import MAX_BYTES
from .storage import sync_dir


def origin(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError('下载地址必须是不含账号密码或片段的 HTTPS URL')
    return parsed.hostname.lower(), parsed.port or 443


class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if origin(req.full_url) != origin(newurl):
            raise ValueError('拒绝跨来源的更新下载重定向')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, target, limit=MAX_BYTES, opener=None):
    origin(url)
    target = Path(target)
    partial = target.with_name(target.name+'.part')
    if target.exists() or partial.exists(): raise ValueError('下载目标已存在')
    opener = opener or urllib.request.build_opener(SameOriginRedirect())
    started = time.monotonic()
    try:
        with opener.open(urllib.request.Request(url, headers={'User-Agent':'card-audit-admin/1'}), timeout=30) as response:
            length = response.headers.get('Content-Length')
            expected = int(length) if length is not None else None
            if expected is not None and (expected < 0 or expected > limit): raise ValueError('下载大小超限')
            total = 0
            with partial.open('xb') as stream:
                while True:
                    block = response.read(1024**2)
                    if not block: break
                    total += len(block)
                    if total > limit or time.monotonic()-started > 3600:
                        raise ValueError('下载大小或时间超限')
                    stream.write(block)
                stream.flush(); os.fsync(stream.fileno())
            if not total or (expected is not None and total != expected):
                raise ValueError('下载内容不完整')
        os.replace(partial, target); sync_dir(target.parent)
    finally:
        if partial.exists(): partial.unlink()
    return target
