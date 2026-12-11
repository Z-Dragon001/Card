from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from card_audit.api import router
from card_audit.audit_service import AuditService
from card_audit.config import Settings, get_settings
from card_audit.data_sources import build_data_source
from card_audit.enterprise_cache import EnterpriseCacheStore
from card_audit.enterprise_api import router as enterprise_router
from card_audit.providers import build_enterprise_provider, build_llm_provider
from card_audit.providers.qcc import QccClient
from card_audit.enterprise_profiles import EnterpriseProfileStore
from card_audit.enterprise_risk import EnterpriseRiskService
from card_audit.rules import RuleEngine
from card_audit.store import AuditStore
from card_audit.risk_lists import RiskListStore
from card_audit.management_api import router as management_router
from card_audit.data_sync.api import router as sync_router
from card_audit.data_sync.manager import SyncManager
from card_audit.integrations.service import IntegrationService
from card_audit.integrations.api import router as integrations_router
from card_audit.operations import OperationState, MaintenanceMiddleware, release_version, router as operations_router
from card_audit.auth import AuthService, AuthStore, SESSION_COOKIE, request_session_token
from card_audit.auth_api import router as auth_router
from card_audit.risk_analytics.api import router as risk_analytics_router
from card_audit.risk_analytics.enrichment import EnrichmentManager
from card_audit.risk_analytics.service import RiskAnalyticsService


PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    operations = OperationState(settings.maintenance_file)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if not operations.maintenance:
            try:
                app.state.data_source.refresh()
            except (OSError, ValueError):
                # Health endpoint and UI expose the actionable source error.
                pass
            if app.state.sync_manager:app.state.sync_manager.resume()
            app.state.integrations.runtime.resume()
        try:
            yield
        finally:
            if app.state.sync_manager:app.state.sync_manager.shutdown()
            app.state.integrations.runtime.shutdown()

    app = FastAPI(
        title=settings.app_name,
        version=release_version(settings),
        description="业务表只读导入、规则可审计、模型可替换的制卡辅助审核系统",
        lifespan=lifespan,
    )
    auth_path = settings.system_db_path.with_name(f"{settings.system_db_path.stem}_auth.sqlite3")
    app.state.auth_service = AuthService(AuthStore(auth_path))
    data_source = build_data_source(settings)
    store = AuditStore(settings.system_db_path)
    risk_store = RiskListStore(settings.system_db_path)
    for job in store.list_batches(100000):
        if job.status in {'RUNNING','PENDING'}:
            job.status = 'INTERRUPTED'
            if not job.pending_nos and not job.unverified_nos:
                # Jobs from before resumable batches (or interrupted before any save): what was never audited is what is left.
                audited = {a.application_no for a in (store.get_audit(i) for i in job.audit_ids) if a}
                job.pending_nos = [n for n in job.application_nos if n not in audited]
                job.include_enterprise_check = bool(job.filters.get('include_enterprise_check', False))
                job.include_llm_summary = bool(job.filters.get('include_llm_summary', False))
            store.save_batch(job)
    enterprise_cache = EnterpriseCacheStore(
        settings.enterprise_cache_db_path, settings.enterprise_cache_ttl_days
    )
    enterprise_profiles = EnterpriseProfileStore(settings.enterprise_cache_db_path)
    integrations = IntegrationService(settings, enterprise_profiles)
    qcc_client = QccClient(
        settings.qcc_api_key.get_secret_value(), settings.qcc_secret_key.get_secret_value(),
        timeout=settings.qcc_timeout_seconds, cache=enterprise_cache,
    )
    audit_service = AuditService(
        data_source=data_source,
        rule_engine=RuleEngine(settings.rule_config_path,risk_store),
        enterprise_provider=build_enterprise_provider(settings, enterprise_cache),
        llm_provider=build_llm_provider(settings),
        store=store,
        batch_max_workers=settings.batch_max_workers,
        enterprise_risk_service=EnterpriseRiskService(qcc_client, enterprise_profiles, settings.qcc_max_pages),
    )
    app.state.settings = settings
    app.state.operations = operations
    app.state.data_source = data_source
    app.state.store = store
    app.state.risk_store = risk_store
    app.state.enterprise_cache = enterprise_cache
    app.state.qcc_client = qcc_client
    app.state.enterprise_profiles = enterprise_profiles
    app.state.audit_service = audit_service
    app.state.integrations = integrations
    audit_service.integration_service = integrations

    def current_qcc_client():
        providers = audit_service._providers()
        enterprise = providers.enterprise if providers else audit_service.enterprise_risk_service
        return getattr(enterprise, 'client', None)

    app.state.risk_analytics = RiskAnalyticsService(store, data_source, enterprise_profiles)
    app.state.enrichment = EnrichmentManager(app.state.risk_analytics, current_qcc_client)
    app.state.enrichment.interrupt_unfinished()
    app.state.sync_manager = SyncManager(settings.spider_db_path,settings.crawler_dir) if settings.data_source_type=='spider' else None
    app.include_router(auth_router)
    app.include_router(router)
    app.include_router(management_router)
    app.include_router(sync_router)
    app.include_router(enterprise_router)
    app.include_router(integrations_router)
    app.include_router(risk_analytics_router)
    app.include_router(operations_router)
    app.add_middleware(MaintenanceMiddleware, state=operations)

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        path = request.url.path
        if path in {"/login", "/api/auth/login", "/api/auth/session", "/api/operations/status"} or (
            path.startswith("/assets/") and path != "/assets/index.html"
        ):
            return await call_next(request)
        authenticated = app.state.auth_service.is_authenticated(request_session_token(request))
        if authenticated:
            return await call_next(request)
        if path == "/assets/index.html":
            return RedirectResponse(url="/login", status_code=303)
        if path.startswith("/api/"):
            return JSONResponse(status_code=401, content={"detail": "登录状态已过期，请重新登录"})
        if path in {"/", "/docs", "/redoc", "/openapi.json"}:
            return RedirectResponse(url="/login", status_code=303)
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path in {"/", "/login"}:
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response

    app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")

    @app.get("/", include_in_schema=False)
    def index(request: Request):
        if not app.state.auth_service.is_authenticated(request.cookies.get(SESSION_COOKIE)):
            return RedirectResponse(url="/login", status_code=303)
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/login", include_in_schema=False)
    def login_page(request: Request):
        if app.state.auth_service.is_authenticated(request.cookies.get(SESSION_COOKIE)):
            return RedirectResponse(url="/", status_code=303)
        return FileResponse(STATIC_DIR / "login.html")

    return app


def run() -> None:
    settings = get_settings()
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    run()
