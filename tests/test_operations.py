import asyncio
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI
from fastapi.testclient import TestClient

from card_audit.config import Settings
from card_audit.main import create_app


def app_for(tmp_path, workbook_path):
    settings = Settings(_env_file=None, project_dir=tmp_path, data_source_type='excel',
        excel_path=workbook_path, new_excel_path=workbook_path,
        system_db_path=tmp_path/'data/audit.db', enterprise_cache_db_path=tmp_path/'data/company.db',
        maintenance_file=tmp_path/'maintenance', llm_provider='disabled', enterprise_provider='disabled',
        qcc_api_key='', qcc_secret_key='')
    return create_app(settings)


def test_maintenance_blocks_new_work_and_recovers_without_restart(tmp_path, workbook_path):
    app = app_for(tmp_path, workbook_path)
    with TestClient(app) as client:
        assert client.get('/api/applications').status_code == 200
        (tmp_path/'maintenance').write_text('upgrade')
        response = client.post('/api/audits/single', json={'application_no': 'A001'})
        assert response.status_code == 503
        assert response.headers['retry-after'] == '30'
        assert client.get('/api/applications').status_code == 503
        status = client.get('/api/operations/status').json()
        assert status['maintenance'] is True and status['active_requests'] == 0
        assert status['database_ready'] is True
        assert app.state.store.recent_audits() == []
        (tmp_path/'maintenance').unlink()
        assert client.get('/api/applications').status_code == 200


def test_operations_status_requires_loopback(tmp_path, workbook_path):
    app = app_for(tmp_path, workbook_path)
    with TestClient(app, client=('192.168.1.20', 1234)) as client:
        assert client.get('/api/operations/status').status_code == 403


def test_maintenance_start_does_not_refresh_data_or_resume_workers(tmp_path, workbook_path, monkeypatch):
    (tmp_path/'maintenance').write_text('upgrade')
    app = app_for(tmp_path, workbook_path)
    def unwanted(*args, **kwargs):
        raise AssertionError('maintenance must not import data or launch a worker')
    monkeypatch.setattr(app.state.data_source, 'refresh', unwanted)
    monkeypatch.setattr(app.state.integrations.runtime, 'resume', unwanted)
    with TestClient(app) as client:
        assert client.get('/api/operations/status').status_code == 200


def test_request_count_includes_background_work(tmp_path):
    from card_audit.operations import MaintenanceMiddleware, OperationState
    state = OperationState(tmp_path/'maintenance')
    app = FastAPI()
    app.add_middleware(MaintenanceMiddleware, state=state)
    entered = asyncio.Event()
    release = asyncio.Event()
    @app.get('/api/slow')
    async def slow(background: BackgroundTasks):
        async def work():
            entered.set()
            await release.wait()
        background.add_task(work)
        return {'accepted': True}
    async def exercise():
        import httpx
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://localhost') as client:
            request = asyncio.create_task(client.get('/api/slow'))
            await entered.wait()
            assert state.active == 1
            release.set()
            await request
            assert state.active == 0
    asyncio.run(exercise())
