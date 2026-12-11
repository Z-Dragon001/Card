from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request

from card_audit.models import (
    BatchAuditRequest,
    BusinessType,
    HumanDecisionRequest,
    SingleAuditRequest,
)
from card_audit.review_state import history_freshness
from pydantic import Field


class BulkReviewRequest(HumanDecisionRequest):
    audit_ids: list[str] = Field(min_length=1,max_length=200)


router = APIRouter(prefix="/api")


def _services(request: Request):
    return (
        request.app.state.data_source,
        request.app.state.audit_service,
        request.app.state.store,
    )


@router.get("/health")
def health(request: Request):
    data_source, _, _ = _services(request)
    info = data_source.info()
    return {
        "status": "ok" if info.available else "degraded",
        "app": request.app.title,
        "version": request.app.version,
        "data_source": info,
        "data_sources": data_source.infos(),
        "sync_available": request.app.state.sync_manager is not None,
        "live_sync": bool(request.app.state.sync_manager and request.app.state.sync_manager.store.live_enabled()),
    }


@router.post("/data-source/refresh")
def refresh_data_source(request: Request, business_type: BusinessType | None = None):
    data_source, audit_service, _ = _services(request)
    try:
        info = data_source.refresh(force=True, business_type=business_type)
        audit_service.invalidate_index()
        return info
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/applications")
def list_applications(
    request: Request,
    query: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    application_status: str = "",
    date_from: date | None = None,
    date_to: date | None = None,
    business_type: BusinessType = BusinessType.NEW,
):
    data_source, _, _ = _services(request)
    try:
        items, total = data_source.list_applications(
            query,
            page,
            page_size,
            application_status,
            date_from,
            date_to,
            business_type,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail="业务数据源尚未配置") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/applications/{application_no}")
def get_application(
    application_no: str,
    request: Request,
    business_type: BusinessType = BusinessType.NEW,
):
    data_source, _, _ = _services(request)
    try:
        return data_source.get_application(application_no, business_type)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail="Excel 数据源尚未配置") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/audits/single")
def audit_single(payload: SingleAuditRequest, request: Request):
    _, audit_service, _ = _services(request)
    try:
        return audit_service.audit_single(payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail="Excel 数据源尚未配置") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/audits")
def recent_audits(request: Request, limit: int = Query(default=50, ge=1, le=500)):
    _, _, store = _services(request)
    from card_audit.management_api import _freshness_resolver
    items=store.recent_audits(limit)
    resolve=_freshness_resolver(request)
    for audit in items:resolve(audit)
    return {"items": items}


@router.get("/audits/history/search")
def search_audit_history(
    request: Request,
    query: str = "",
    risk_level: str = "",
    application_status: str = "",
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=200),
    latest_only: bool = True,
    business_type: BusinessType | None = None,
    origin: Literal['SINGLE','BATCH'] = 'SINGLE',
    manual_status: Literal['','ACTIVE','UNREVIEWED','NEW_FACTS','REVOKED','REDETERMINE'] = '',
    risk_preset: Literal['','MID_PLUS'] = '',
):
    _, _, store = _services(request)
    if date_from and date_to and date_from>date_to:
        raise HTTPException(422,'开始日期不能晚于结束日期')
    from card_audit.management_api import _freshness_resolver
    items, total = store.search_audits(
        query=query,
        risk_level=risk_level,
        application_status=application_status,
        date_from=date_from.isoformat() if date_from else "",
        date_to=date_to.isoformat() if date_to else "",
        page=page,
        page_size=page_size,
        latest_only=latest_only,
        business_type=business_type,
        origin=origin,
        manual_status=manual_status,
        risk_preset=risk_preset,
        freshness_resolver=_freshness_resolver(request),
    )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/audits/by-application/{application_no}")
def audit_versions(
    application_no: str,
    request: Request,
    business_type: BusinessType = BusinessType.NEW,
    origin: Literal['SINGLE','BATCH'] = 'SINGLE',
):
    _, _, store = _services(request)
    items = store.list_audit_versions(application_no, business_type,origin)
    from card_audit.management_api import _freshness_resolver
    resolve=_freshness_resolver(request)
    for audit in items:resolve(audit)
    return {"items": items, "total": len(items)}


@router.get("/audits/{audit_id}")
def get_audit(audit_id: str, request: Request):
    _, _, store = _services(request)
    result = store.get_audit(audit_id)
    if not result:
        raise HTTPException(status_code=404, detail="审核结果不存在")
    from card_audit.management_api import _freshness_resolver
    review_state=_freshness_resolver(request)(result)
    return {
        "result": result,
        "decisions": store.get_decisions(audit_id),
        "review_state": review_state,
    }


@router.post("/audits/{audit_id}/decision")
def save_decision(audit_id: str, payload: HumanDecisionRequest, request: Request):
    _, _, store = _services(request)
    if not store.get_audit(audit_id):
        raise HTTPException(status_code=404, detail="审核结果不存在")
    allowed = {"无异常", "进一步核查", "退回补充材料", "低风险", "中风险", "高风险", "撤销人工结论"}
    if payload.decision not in allowed:
        raise HTTPException(
            status_code=422, detail=f"人工结论必须为：{'、'.join(sorted(allowed))}"
        )
    return store.save_decision(
        audit_id, payload.decision, payload.comment, payload.reviewer
    )


@router.post('/reviews/bulk')
def bulk_review(payload:BulkReviewRequest,request:Request):
    if payload.decision not in {'无异常','低风险','中风险','高风险','撤销人工结论'}:
        raise HTTPException(422,'请选择明确的人工风险认定或撤销人工结论')
    try:
        decisions=request.app.state.store.save_decisions(payload.audit_ids,payload.decision,payload.comment,payload.reviewer)
    except KeyError as exc:raise HTTPException(404,str(exc)) from exc
    return {'updated':len(decisions),'items':decisions}


@router.post("/audits/batch", status_code=202)
def create_batch(
    payload: BatchAuditRequest,
    background_tasks: BackgroundTasks,
    request: Request,
):
    _, audit_service, _ = _services(request)
    settings = request.app.state.settings
    application_nos = list(dict.fromkeys(payload.application_nos))
    if len(application_nos) > settings.batch_max_records:
        raise HTTPException(
            status_code=422,
            detail=f"单次批量审核最多 {settings.batch_max_records} 条",
        )
    payload.application_nos = application_nos
    try:
        payload = audit_service.resolve_batch(payload,settings.batch_max_records)
        job = audit_service.create_batch(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    background_tasks.add_task(audit_service.run_batch, job.job_id, payload)
    return job


@router.post("/audit-jobs/{job_id}/resume", status_code=202)
def resume_batch_job(job_id: str, background_tasks: BackgroundTasks, request: Request):
    """Continue a paused (out of balance / key problem) or interrupted bulk job: only the applications that are left."""
    _, audit_service, _ = _services(request)
    try:
        job = audit_service.resume_batch(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="批量任务不存在") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    background_tasks.add_task(audit_service.run_batch, job.job_id, None)
    return job


@router.get("/audit-jobs")
def list_batch_jobs(request: Request, limit: int = Query(default=20, ge=1, le=100), page: int = Query(default=1, ge=1)):
    _, _, store = _services(request)
    return {"items": store.list_batches(limit, (page-1)*limit), "total": store.count_batches(), "page": page, "page_size": limit}


@router.get("/audit-jobs/{job_id}")
def get_batch_job(job_id: str, request: Request,include_audits:bool=True):
    _, _, store = _services(request)
    job = store.get_batch(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    audits = [store.get_audit(audit_id) for audit_id in job.audit_ids] if include_audits else []
    from card_audit.management_api import _freshness_resolver
    resolve=_freshness_resolver(request) if audits else None
    for audit in audits:
        if audit:resolve(audit)
    return {"job": job, "audits": [item for item in audits if item]}


@router.get("/rules")
def list_rules(request: Request):
    _, audit_service, _ = _services(request)
    return audit_service.rule_engine.rule_set
