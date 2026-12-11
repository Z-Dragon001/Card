from __future__ import annotations

import json
import uuid
from datetime import date,datetime,timezone,timedelta
from typing import Any

from fastapi import APIRouter,HTTPException,Query,Request,UploadFile,File,Depends
from fastapi.responses import Response
from pydantic import BaseModel

from card_audit.analytics import build_statistics,statistics_report
from card_audit.exports import export_audits,read_risk_upload,workbook_bytes,RISK_HEADERS,report_pdf
from card_audit.models import BusinessType,RiskLevel
from card_audit.review_state import history_freshness

router=APIRouter(prefix='/api')


@router.patch('/rules/{rule_id}')
def update_rule(rule_id:str,payload:dict[str,Any],request:Request):
    try:return request.app.state.audit_service.rule_engine.update_rule(rule_id,payload)
    except KeyError as exc:raise HTTPException(404,str(exc)) from exc
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc


@router.get('/risk-lists/{kind}')
def list_risks(kind:str,request:Request,query:str='',enabled:bool|None=None):
    try:return request.app.state.risk_store.list(kind,query,enabled)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc


@router.post('/risk-lists/{kind}')
def add_risk(kind:str,payload:dict[str,Any],request:Request):
    try:return request.app.state.risk_store.upsert(kind,payload)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc


@router.patch('/risk-lists/{kind}/settings')
def risk_settings(kind:str,payload:dict[str,Any],request:Request):
    if not isinstance(payload.get('enabled'),bool):raise HTTPException(422,'enabled必须为布尔值')
    try:return request.app.state.risk_store.set_enabled(kind,payload['enabled'])
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc


@router.patch('/risk-lists/{kind}/entries/{item_id}')
def edit_risk(kind:str,item_id:str,payload:dict[str,Any],request:Request):
    try:return request.app.state.risk_store.update(kind,item_id,payload)
    except KeyError as exc:raise HTTPException(404,str(exc)) from exc
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc


@router.delete('/risk-lists/{kind}/entries/{item_id}')
def delete_risk(kind:str,item_id:str,request:Request):
    try:
        if not request.app.state.risk_store.delete(kind,item_id):raise HTTPException(404,'名单不存在')
        return {'deleted':True}
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc


@router.get('/risk-lists/{kind}/template')
def risk_template(kind:str,request:Request):
    try:request.app.state.risk_store._kind(kind)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    return Response(workbook_bytes(RISK_HEADERS,[],'名单模板'),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition':f'attachment; filename="risk-{kind.lower()}-template.xlsx"'})


@router.post('/risk-lists/{kind}/import')
def import_risks(kind:str,request:Request,file:UploadFile=File(...)):
    try:
        rows=read_risk_upload(file.filename or '',file.file.read(10*1024*1024+1))
        return request.app.state.risk_store.import_rows(kind,rows)
    except (ValueError,UnicodeError) as exc:raise HTTPException(422,str(exc)) from exc


def _batch_audit_search(request,business_type=None,application_status='',date_from=None,date_to=None,query='',job_id='',page=1,page_size=30,*,risk_only=True,risk_level='',reviewed_from=None,reviewed_to=None,**filters):
    if date_from and date_to and date_from>date_to:raise HTTPException(422,'开始日期不能晚于结束日期')
    if reviewed_from and reviewed_to and reviewed_from>reviewed_to:raise HTTPException(422,'审核开始日期不能晚于结束日期')
    return request.app.state.store.search_audits(business_type=business_type,application_status=application_status,
        date_from=date_from.isoformat() if date_from else '',date_to=date_to.isoformat() if date_to else '',
        query=query,job_id=job_id,origin='BATCH',risk_only=risk_only,risk_level=risk_level,
        application_dates=True,page=page,page_size=page_size,
        reviewed_from=reviewed_from.isoformat() if reviewed_from else '',reviewed_to=reviewed_to.isoformat() if reviewed_to else '',**filters)


class HistoryFilters:
    def __init__(self, manual_status: str='', verification_status: str='', finding_risk: str='', stage: str='',
                 rule_ids: str='', rule_mode: str='any', blacklist_only: bool=False, risk_preset: str='',freshness: str='',sort: str='attention',risk_levels: str='',
                 conclusion_source: str='',blacklist_status: str=''):
        for name,value,allowed in [('manual_status',manual_status,{'','ACTIVE','UNREVIEWED','NEW_FACTS','REVOKED','REDETERMINE'}),
            ('verification_status',verification_status,{'','PENDING','COMPLETE','HISTORY_UNKNOWN'}),('finding_risk',finding_risk,{'','HIGH','MEDIUM_HIGH','LOW'}),
            ('stage',stage,{'','AGENT','COMPANY','OPERATOR'}),('rule_mode',rule_mode,{'any','all'}),
            ('risk_preset',risk_preset,{'','MID_PLUS'}),('freshness',freshness,{'','CURRENT','STALE','UNVERIFIED'}),
            ('sort',sort,{'attention','risk','reviewed_desc','reviewed_asc','application_desc','application_asc'}),
            ('conclusion_source',conclusion_source,{'','RULE','HUMAN'}),('blacklist_status',blacklist_status,{'','HIT','NOT_HIT'})]:
            if value not in allowed:raise HTTPException(422,f'{name}筛选值无效')
        if any(v.strip() not in {'HIGH','MEDIUM_HIGH','LOW','NONE','UNKNOWN'} for v in risk_levels.split(',') if v.strip()):raise HTTPException(422,'综合风险筛选值无效')
        self.values=dict(sort=sort,risk_levels=risk_levels,conclusion_source=conclusion_source,blacklist_status=blacklist_status,manual_status=manual_status,verification_status=verification_status,finding_risk=finding_risk,
            stage=stage,rule_ids=rule_ids,rule_mode=rule_mode,blacklist_only=blacklist_only,risk_preset=risk_preset,freshness=freshness)


def _freshness_resolver(request,records_by_key=None):
    if records_by_key is None:
        source=request.app.state.data_source
        if hasattr(source,'read_snapshot'):records,_=source.read_snapshot()
        else:
            records=[]
            for kind in BusinessType:
                try:records.extend(source.get_all_for_analysis(kind))
                except FileNotFoundError:pass
        records_by_key={(r.business_type,r.application_no):r for r in records}
    by_key=records_by_key
    from card_audit.review_state import review_freshness
    policy=request.app.state.audit_service.rule_engine.policy_snapshot()
    version=policy['rule_set']['version']
    def resolve(audit):
        from card_audit.review_outcomes import flag_current_facts
        record=by_key.get((audit.business_type,audit.application_no))
        flag_current_facts(audit,record,policy)
        result=review_freshness(record,audit)
        if audit.human_review.get('stale'):
            result={'status':'REDETERMINE','needs_reaudit':True,'new_facts':False,'redetermine':True,
                    'message':audit.human_review.get('message') or '原人工结论不再沿用，请重新认定。'}
        elif not audit.human_review.get('active') and audit.rule_set_version!=version and not result['needs_reaudit']:
            result={'status':'RULES_CHANGED','needs_reaudit':True,'message':'规则或阈值已更新，保留上次审核结果。'}
        audit.freshness=result
        return result
    return resolve


@router.get('/batch-history')
def batch_history(request:Request,business_type:BusinessType|None=None,application_status:str='',date_from:date|None=None,
    date_to:date|None=None,query:str='',job_id:str='',risk_only:bool=False,risk_level:RiskLevel|None=None,
    page:int=Query(1,ge=1),page_size:int=Query(30,ge=1,le=200),reviewed_from:date|None=None,reviewed_to:date|None=None,
    filters:HistoryFilters=Depends()):
    items,total,distribution,attention=_batch_audit_search(request,business_type,application_status,date_from,date_to,query,job_id,page,page_size,
        risk_only=risk_only,risk_level=risk_level.value if risk_level else '',reviewed_from=reviewed_from,reviewed_to=reviewed_to,
        **filters.values,return_summary='extended',freshness_resolver=_freshness_resolver(request))
    return {'items':items,'total':total,'distribution':distribution,'scope_total':sum(distribution.values()),'attention_counts':attention,'page':page,'page_size':page_size}


@router.get('/batch-history/export')
def batch_history_export(request:Request,business_type:BusinessType|None=None,application_status:str='',date_from:date|None=None,
    date_to:date|None=None,query:str='',job_id:str='',risk_only:bool=False,risk_level:RiskLevel|None=None,
    reviewed_from:date|None=None,reviewed_to:date|None=None,filters:HistoryFilters=Depends()):
    results,_=_batch_audit_search(request,business_type,application_status,date_from,date_to,query,job_id,1,1000000,
        risk_only=risk_only,risk_level=risk_level.value if risk_level else '',reviewed_from=reviewed_from,reviewed_to=reviewed_to,
        **filters.values,results_only=True,freshness_resolver=_freshness_resolver(request))
    return Response(export_audits(results,title='历史批量审核'),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition':'attachment; filename="batch-audit-history.xlsx"'})


@router.get('/batch-risks')
def batch_risks(request:Request,business_type:BusinessType|None=None,application_status:str='',date_from:date|None=None,
    date_to:date|None=None,query:str='',job_id:str='',page:int=Query(1,ge=1),page_size:int=Query(30,ge=1,le=200)):
    items,total=_batch_audit_search(request,business_type,application_status,date_from,date_to,query,job_id,page,page_size)
    return {'items':items,'total':total,'page':page,'page_size':page_size}


@router.get('/batch-risks/export')
def risk_export(request:Request,business_type:BusinessType|None=None,application_status:str='',date_from:date|None=None,
    date_to:date|None=None,query:str='',job_id:str=''):
    rows,_=_batch_audit_search(request,business_type,application_status,date_from,date_to,query,job_id,1,1000000)
    results=[request.app.state.store.get_audit(row['audit_id']) for row in rows]
    return Response(export_audits(results),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition':'attachment; filename="batch-risk-audits.xlsx"'})


def _statistics(request,business_type,date_from,date_to):
    source=request.app.state.data_source
    audits=request.app.state.store.current_audits()
    if hasattr(source,'read_analytics_snapshot'):
        audit_keys={(audit.business_type,audit.application_no) for audit in audits}
        records,records_by_key=source.read_analytics_snapshot(audit_keys)
    else:
        # Generic sources expose a single shared snapshot for aggregation and freshness.
        if hasattr(source,'read_snapshot'):records,_=source.read_snapshot()
        else:
            records=[]
            for kind in BusinessType:
                try:records.extend(source.get_all_for_analysis(kind))
                except FileNotFoundError:pass
        records_by_key={(r.business_type,r.application_no):r for r in records}
    resolver=_freshness_resolver(request,records_by_key)
    for audit in audits:resolver(audit)
    profiles=request.app.state.enterprise_profiles.profiles()
    try:return build_statistics(records,audits,date_from,date_to,business_type,profiles)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc


@router.get('/analytics')
def analytics(request:Request,business_type:BusinessType|None=None,date_from:date|None=None,date_to:date|None=None):
    return _statistics(request,business_type,date_from,date_to)


class ReportRequest(BaseModel):
    business_type:BusinessType|None=None
    date_from:date|None=None
    date_to:date|None=None


@router.post('/analytics/report')
def create_report(payload:ReportRequest,request:Request):
    stats=_statistics(request,payload.business_type,payload.date_from,payload.date_to)
    service=request.app.state.audit_service
    providers=service._providers()
    text,generated_by=statistics_report(stats,providers.llm if providers else service.llm_provider)
    report={'report_id':str(uuid.uuid4()),'report':text,'generated_by':generated_by,'statistics':stats,
            'created_at':datetime.now(timezone(timedelta(hours=8))).isoformat(),
            'integration_versions':providers.versions if providers else {}}
    with request.app.state.store._connect() as c:
        c.execute('CREATE TABLE IF NOT EXISTS analytics_reports (report_id TEXT PRIMARY KEY,report_json TEXT NOT NULL)')
        c.execute('INSERT INTO analytics_reports VALUES (?,?)',(report['report_id'],json.dumps(report,ensure_ascii=False)))
    return report


@router.get('/analytics/report/{report_id}.pdf')
def download_report(report_id:str,request:Request):
    with request.app.state.store._connect() as c:
        c.execute('CREATE TABLE IF NOT EXISTS analytics_reports (report_id TEXT PRIMARY KEY,report_json TEXT NOT NULL)')
        row=c.execute('SELECT report_json FROM analytics_reports WHERE report_id=?',(report_id,)).fetchone()
    if not row:raise HTTPException(404,'报告不存在，请先生成报告')
    return Response(report_pdf(json.loads(row['report_json'])),media_type='application/pdf',
                    headers={'Content-Disposition':'attachment; filename="card-business-report.pdf"'})
