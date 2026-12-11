"""HTTP interface of the risk analytics. Login is enforced for every /api path by the application middleware."""
from __future__ import annotations

import io
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import BaseModel, Field

from card_audit.risk_analytics import flash, three_anomaly

router = APIRouter(prefix='/api/risk-analytics', tags=['risk-analytics'])
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def service(request: Request):
    return request.app.state.risk_analytics


def flash_params(request: Request, since: date | None, threshold_days: int | None) -> flash.Params:
    return service(request).params(since, threshold_days)


def xlsx(name: str, headers: list[str], rows: list[list]) -> Response:
    book = Workbook()
    sheet = book.active
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font, cell.fill = Font(bold=True), PatternFill('solid', fgColor='EAF0FB')
        cell.alignment = Alignment(vertical='center')
    for row in rows:
        sheet.append(row)
    for index, header in enumerate(headers, 1):
        sheet.column_dimensions[sheet.cell(1, index).column_letter].width = max(12, min(40, len(header) * 3))
    buffer = io.BytesIO()
    book.save(buffer)
    return Response(buffer.getvalue(), media_type=XLSX, headers={'Content-Disposition': f'attachment; filename="{name}.xlsx"'})


def check_range(date_from: date | None, date_to: date | None):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, '开始日期不能晚于结束日期')
    return (date_from.isoformat() if date_from else None), (date_to.isoformat() if date_to else None)


# ---------------------------------------------------------------- settings / status
@router.get('/settings')
def get_settings(request: Request):
    svc = service(request)
    return svc.settings() | {'today': svc.today().isoformat()}


@router.put('/settings')
def put_settings(payload: dict, request: Request):
    try:
        return service(request).save_settings(payload, by='admin')
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get('/status')
def status(request: Request):
    return service(request).status()


@router.post('/refresh')
def refresh(request: Request):
    try:
        return service(request).rebuild()
    except Exception as exc:
        raise HTTPException(500, f'重建失败：{exc}') from exc


# ---------------------------------------------------------------- overview
@router.get('/overview')
def overview(request: Request):
    from card_audit.management_api import _statistics
    svc = service(request)
    stats = _statistics(request, None, None, None)
    keys = ['business_type', 'label', 'applications', 'audited', 'audit_coverage_rate', 'high_risk', 'computed_high_risk', 'human_reviewed',
            'human_downgraded_from_high', 'redetermine', 'new_facts', 'unverified', 'reaudit_required', 'reaudit_breakdown']
    today = svc.today()
    f_summary = flash.summarize(svc.flash_results(svc.params()), svc.params(), svc.settings()['rate_min_coverage'])
    t_summary = svc.three(three_anomaly.summary, (today - timedelta(days=365)).isoformat(), today.isoformat())
    return dict(by_business=[{k: o.get(k) for k in keys} for o in stats['overview']], totals=stats['review_coverage'],
        flash=dict(flash=f_summary['counts']['flash'], flash_rate=f_summary['flash_rate'], since=f_summary['params']['since'],
                   threshold_days=f_summary['params']['threshold_days'], rate_reliable=f_summary['coverage']['rate_reliable'],
                   qcc_checked_rate=f_summary['coverage']['qcc_checked_rate']),
        three=dict(companies=t_summary['three_anomaly_companies'], applications=t_summary['three_anomaly_applications'], verified=t_summary['verified'],
                   coverage_rate=t_summary['coverage_rate'], date_from=t_summary['params']['date_from'], date_to=t_summary['params']['date_to']))


# ---------------------------------------------------------------- flash companies
@router.get('/flash/summary')
def flash_summary(request: Request, since: date | None = None, threshold_days: int | None = Query(None, ge=1, le=720)):
    p = flash_params(request, since, threshold_days)
    return flash.summarize(service(request).flash_results(p), p, service(request).settings()['rate_min_coverage'])


@router.get('/flash/trend')
def flash_trend(request: Request, basis: str = Query('cancel', pattern='^(cancel|start)$'), since: date | None = None,
                threshold_days: int | None = Query(None, ge=1, le=720)):
    p = flash_params(request, since, threshold_days)
    return dict(basis=basis, items=flash.trend(service(request).flash_results(p), p, basis))


@router.get('/flash/distribution')
def flash_distribution(request: Request, since: date | None = None, threshold_days: int | None = Query(None, ge=1, le=720)):
    p = flash_params(request, since, threshold_days)
    return flash.distribution(service(request).flash_results(p), p)


STATE_PATTERN = '^(ALL|FLASH|OBSERVING|UNVERIFIED|LATE|NORMAL|ANOMALY)$'


@router.get('/flash/companies/export')
def flash_export(request: Request, since: date | None = None, threshold_days: int | None = Query(None, ge=1, le=720),
                 state: str = Query('ALL', pattern=STATE_PATTERN), source: str = Query('ALL', pattern='^(ALL|CANCEL|QCC|BOTH)$'), q: str = ''):
    p = flash_params(request, since, threshold_days)
    items, _ = flash.listing(service(request).flash_results(p), state, source, q, 'gap', 1, 10 ** 6)
    headers = ['企业名称', '统一社会信用代码', '最新新办申请日期', '最新新办申请单', '卡类型', '注销单时间', '注销单时间来源', '企查查登记状态', '企查查注销日期',
               '企查查核验时间', '间隔天数', '判定依据', '判定结果', '待核验原因']
    rows = [[i['company_name'], i['credit_code'], i['start_at'], i['start_application_no'], '、'.join({'LEGAL': '法人卡', 'OPERATOR': '操作员卡'}.get(c, c) for c in i['card_types']),
             (i['cancel_order'] or {}).get('at') or '', (i['cancel_order'] or {}).get('source') or '', i['qcc']['status'], i['qcc']['cancel_at'] or '',
             i['qcc']['fetched_at'] or '', i['gap_days'] if i['gap_days'] is not None else '',
             '、'.join(flash.SOURCE_LABELS[s] for s in i['sources']), i['state_label'], flash.REASONS.get(i['unverified_reason'], '')] for i in items]
    return xlsx('flash-companies', headers, rows)


@router.get('/flash/companies')
def flash_companies(request: Request, since: date | None = None, threshold_days: int | None = Query(None, ge=1, le=720),
                    state: str = Query('ALL', pattern=STATE_PATTERN), source: str = Query('ALL', pattern='^(ALL|CANCEL|QCC|BOTH)$'),
                    q: str = '', sort: str = Query('gap', pattern='^(gap|start_desc)$'), page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=200)):
    p = flash_params(request, since, threshold_days)
    items, total = flash.listing(service(request).flash_results(p), state, source, q, sort, page, page_size)
    return dict(items=items, total=total, page=page, page_size=page_size)


@router.get('/flash/companies/{credit_code}')
def flash_company(credit_code: str, request: Request, since: date | None = None, threshold_days: int | None = Query(None, ge=1, le=720)):
    p = flash_params(request, since, threshold_days)
    wanted = credit_code.strip().upper()
    for result in service(request).flash_results(p):
        if result['timeline']['credit_code'] == wanted:
            return flash.detail(result, p)
    raise HTTPException(404, '该企业不在当前分析范围内（最新新办申请早于分析起点，或没有成功办理的新办申请）')


# ---------------------------------------------------------------- three anomaly
@router.get('/three-anomaly/summary')
def three_summary(request: Request, date_from: date | None = None, date_to: date | None = None):
    return service(request).three(three_anomaly.summary, *check_range(date_from, date_to))


@router.get('/three-anomaly/trend')
def three_trend(request: Request, date_from: date | None = None, date_to: date | None = None):
    return dict(items=service(request).three(three_anomaly.trend, *check_range(date_from, date_to)))


def parse_types(types: str) -> list[str]:
    wanted = [t.strip() for t in types.split(',') if t.strip()]
    if any(t not in three_anomaly.SECTIONS for t in wanted):
        raise HTTPException(422, '类型只能是 abnormal、dishonest、enforcement')
    return wanted


@router.get('/three-anomaly/applications/export')
def three_export(request: Request, date_from: date | None = None, date_to: date | None = None, types: str = '', q: str = '',
                 mode: str = Query('app', pattern='^(app|company)$')):
    start, end = check_range(date_from, date_to)
    items, _ = service(request).three(three_anomaly.listing, start, end, parse_types(types), q, mode, 1, 10 ** 6)
    headers = ['申请单号', '企业名称', '统一社会信用代码', '申请时间', '命中类型', '经营异常条数', '失信核查条数', '被执行核查条数', '核验时间', '该企业已核验申请单数']
    rows = [[i['application_no'], i['company_name'], i['credit_code'], (i['application_time'] or '')[:10], '、'.join(three_anomaly.LABELS[t] for t in i['types']),
             i['counts']['abnormal'], i['counts']['dishonest'], i['counts']['enforcement'], i['checked_at'], i['app_count']] for i in items]
    return xlsx('three-anomaly', headers, rows)


@router.get('/three-anomaly/applications')
def three_applications(request: Request, date_from: date | None = None, date_to: date | None = None, types: str = '', q: str = '',
                       mode: str = Query('app', pattern='^(app|company)$'), page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=200)):
    start, end = check_range(date_from, date_to)
    items, total = service(request).three(three_anomaly.listing, start, end, parse_types(types), q, mode, page, page_size)
    return dict(items=items, total=total, page=page, page_size=page_size)


@router.get('/three-anomaly/applications/{application_no}')
def three_application(application_no: str, request: Request):
    svc = service(request)
    svc.ensure_fresh()
    with svc.connect() as c:
        data = three_anomaly.detail(c, request.app.state.store, application_no)
    if data is None:
        raise HTTPException(404, '该申请单没有可用的企业核验结果')
    return data


# ---------------------------------------------------------------- paid look-ups (manual, capped)
class EnrichmentBody(BaseModel):
    since: date | None = None
    threshold_days: int | None = Field(default=None, ge=1, le=720)
    max_calls: int | None = None


@router.post('/enrichment/estimate')
def enrichment_estimate(body: EnrichmentBody, request: Request):
    return request.app.state.enrichment.estimate(flash_params(request, body.since, body.threshold_days))


@router.post('/enrichment/jobs')
def enrichment_create(body: EnrichmentBody, request: Request):
    if body.max_calls is None:
        raise HTTPException(422, '请填写调用次数上限')
    try:
        return request.app.state.enrichment.create(flash_params(request, body.since, body.threshold_days), body.max_calls, by='admin')
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get('/enrichment/jobs')
def enrichment_jobs(request: Request):
    return dict(items=request.app.state.enrichment.recent())


@router.get('/enrichment/jobs/{job_id}')
def enrichment_job(job_id: str, request: Request):
    job = request.app.state.enrichment.get(job_id)
    if job is None:
        raise HTTPException(404, '任务不存在')
    return job


@router.post('/enrichment/jobs/{job_id}/resume')
def enrichment_resume(job_id: str, request: Request):
    try:
        return request.app.state.enrichment.resume(job_id)
    except KeyError as exc:
        raise HTTPException(404, '任务不存在') from exc
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post('/enrichment/jobs/{job_id}/cancel')
def enrichment_cancel(job_id: str, request: Request):
    job = request.app.state.enrichment.cancel(job_id)
    if job is None:
        raise HTTPException(404, '任务不存在')
    return job
