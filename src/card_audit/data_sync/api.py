from __future__ import annotations

from datetime import date,datetime,time,UTC
from zoneinfo import ZoneInfo
from fastapi import APIRouter,HTTPException,Query,Request

from .budget import planned_request_rate
from .models import SyncSettings

router=APIRouter(prefix='/api')


def manager_for(request,control=False):
    manager=getattr(request.app.state,'sync_manager',None)
    if manager is None:raise HTTPException(503,'当前数据源不支持在线爬虫同步')
    if control:
        origin=request.headers.get('origin')
        if origin and origin.rstrip('/')!=str(request.base_url).rstrip('/'):
            raise HTTPException(403,'同步控制只能从本工作台发起')
    return manager


@router.get('/settings/data-sync')
def settings(request:Request):
    manager=manager_for(request)
    current=manager.store.settings();counts=manager.store.application_counts()
    return {'settings':current,'defaults':SyncSettings(),'live_enabled':manager.store.live_enabled(),
            'budget':planned_request_rate(current,total_records=counts['total'],terminal_records=counts['terminal'])}


@router.put('/settings/data-sync')
def save_settings(payload:SyncSettings,request:Request):
    manager=manager_for(request,True)
    if manager.store.runtime()['desired_running'] and not payload.start_date:raise HTTPException(422,'运行中不能清空历史起始日期，请先停止同步')
    result=manager.store.save_settings(payload)
    manager.store.log('INFO','同步配置已保存，运行中的调度将读取新频率；浏览器选择在下次启动生效')
    counts=manager.store.application_counts()
    budget=planned_request_rate(result,total_records=counts['total'],terminal_records=counts['terminal'])
    message='配置已保存'+('；'+budget['warning'] if budget['warning'] else '')
    return {'settings':result,'message':message,'budget':budget}


@router.get('/data-sync/status')
def status(request:Request):return manager_for(request).store.status()


@router.get('/data-sync/metrics')
def metrics(request:Request,minutes:int=Query(60,ge=1,le=1440)):
    data=manager_for(request).store.metrics(minutes)
    totals={}
    for row in data['buckets']:
        item=totals.setdefault(row['kind'],{'kind':row['kind'],'requests':0,'errors':0,'total_ms':0,'rate_limited':0})
        for key in ('requests','errors','total_ms','rate_limited'):item[key]+=int(row[key] or 0)
    return {**data,'totals':sorted(totals.values(),key=lambda item:item['kind'])}


@router.post('/data-sync/start',status_code=202)
def start(request:Request):
    try:return manager_for(request,True).start()
    except ValueError as error:raise HTTPException(422,str(error)) from error


@router.post('/data-sync/stop')
def stop(request:Request):return manager_for(request,True).stop()


@router.post('/data-sync/reconcile',status_code=202)
def reconcile(request:Request):
    try:return manager_for(request,True).command('reconcile')
    except ValueError as error:raise HTTPException(409,str(error)) from error


@router.post('/data-sync/relogin',status_code=202)
def relogin(request:Request):
    try:return manager_for(request,True).command('relogin')
    except ValueError as error:raise HTTPException(409,str(error)) from error


@router.post('/data-sync/retry')
def retry(request:Request):return manager_for(request,True).retry()


def record_where(date_from,date_to,column):
    if date_from and date_to and date_from>date_to:raise HTTPException(422,'开始日期不能晚于结束日期')
    clauses=[];params=[]
    for value,operator,clock in ((date_from,'>=',time.min),(date_to,'<=',time.max)):
        if value:
            clauses.append(f'{column}{operator}?')
            params.append(datetime.combine(value,clock,ZoneInfo('Asia/Shanghai')).astimezone(UTC).isoformat())
    return clauses,params


@router.get('/data-sync/logs')
def logs(request:Request,page:int=Query(1,ge=1),page_size:int=Query(30,ge=1,le=100),level:str='',date_from:date|None=None,date_to:date|None=None,epoch:int|None=None):
    clauses,params=record_where(date_from,date_to,'created_at')
    if level:clauses.append('level=?');params.append(level)
    if epoch is not None:clauses.append('epoch=?');params.append(epoch)
    return manager_for(request).store.list_rows('sync_logs',page,page_size,' AND '.join(clauses),params,'id DESC')


@router.get('/data-sync/runs')
def runs(request:Request,page:int=Query(1,ge=1),page_size:int=Query(20,ge=1,le=100),date_from:date|None=None,date_to:date|None=None,epoch:int|None=None):
    clauses,params=record_where(date_from,date_to,'started_at')
    if epoch is not None:clauses.append('epoch=?');params.append(epoch)
    return manager_for(request).store.list_rows('sync_runs',page,page_size,' AND '.join(clauses),params)


@router.get('/data-sync/changes')
def changes(request:Request,page:int=Query(1,ge=1),page_size:int=Query(30,ge=1,le=100),business_type:str='',date_from:date|None=None,date_to:date|None=None,epoch:int|None=None):
    clauses,params=record_where(date_from,date_to,'observed_at')
    if business_type:clauses.append('business_type=?');params.append(business_type)
    if epoch is not None:
        clauses.append('observation_id IN (SELECT id FROM application_observations WHERE epoch=?)');params.append(epoch)
    return manager_for(request).store.list_rows('application_status_history',page,page_size,' AND '.join(clauses),params,'id DESC')


@router.get('/data-sync/tasks')
def tasks(request:Request,page:int=Query(1,ge=1),page_size:int=Query(30,ge=1,le=100)):
    return manager_for(request).store.list_rows('sync_items',page,page_size,"state!='COMPLETE'",order='priority,due_at')


@router.post('/data-sync/import-history')
def import_history(request:Request):
    manager=manager_for(request,True)
    try:
        info=request.app.state.data_source.refresh(force=True,import_history=True)
        request.app.state.audit_service.invalidate_index()
        manager.store.log('INFO','历史 Excel 已合并，在线来源申请不被旧文件覆盖')
        return info
    except (ValueError,OSError) as error:raise HTTPException(422,str(error)) from error
