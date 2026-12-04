"""Read-only local operations status and an upgrade admission barrier."""
import ipaddress
import json
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse


class OperationState:
    def __init__(self, marker: Path | None):
        self.marker = marker
        self.active = 0
        self.lock = threading.Lock()

    @property
    def maintenance(self):
        return bool(self.marker and self.marker.exists())


class MaintenanceMiddleware:
    def __init__(self, app, state: OperationState):
        self.app, self.state = app, state

    async def __call__(self, scope, receive, send):
        tracked = (scope['type'] == 'http' and scope['path'].startswith('/api/')
                   and scope['path'] != '/api/operations/status'
                   and not scope['path'].startswith('/api/auth/'))
        if not tracked:
            return await self.app(scope, receive, send)
        with self.state.lock:
            blocked = self.state.maintenance
            if not blocked:
                self.state.active += 1
        if blocked:
            return await JSONResponse({'detail': '系统正在维护，请稍后重试'}, status_code=503,
                                      headers={'Retry-After': '30'})(scope, receive, send)
        try:
            # Await the complete ASGI invocation, including BackgroundTasks.
            await self.app(scope, receive, send)
        finally:
            with self.state.lock:
                self.state.active -= 1


def release_version(settings):
    if settings.release_manifest:
        content = json.loads(settings.release_manifest.read_text(encoding='utf-8'))
        version = content['version']
        if not isinstance(version, str) or not version:
            raise ValueError('发布版本无效')
        return version
    return settings.app_version


router = APIRouter()


@router.get('/api/operations/status')
def status(request: Request):
    host = request.client.host if request.client else ''
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == 'testclient'
    if not local or urlsplit(str(request.base_url)).hostname not in {'localhost', '127.0.0.1', '::1', 'testserver'}:
        raise HTTPException(403, '运行状态仅供服务器本机管理')
    app = request.app.state
    settings = app.settings
    paths = [settings.system_db_path, settings.enterprise_cache_db_path, app.integrations.store.path]
    if settings.data_source_type == 'spider':
        paths.append(settings.spider_db_path)
    ready = True
    for path in paths:
        try:
            with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
                ready = ready and db.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
        except (OSError, sqlite3.Error):
            ready = False
    with app.store._connect() as db:
        batches = db.execute("SELECT COUNT(*) FROM batch_jobs WHERE status IN ('PENDING','RUNNING')").fetchone()[0]
    tasks = sum(t.get('status') == 'running' for t in app.integrations.store.tasks())
    with app.operations.lock:
        active = app.operations.active
    return {'version': request.app.version, 'maintenance': app.operations.maintenance,
            'active_requests': active, 'active_batches': batches, 'active_model_tasks': tasks,
            'database_ready': ready}
