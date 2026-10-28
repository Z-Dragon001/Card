"""Join current business facts with immutable, completed review snapshots."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime


_IMPORT_FIELDS = {'record_id','raw_data','data_source','data_warnings'}


def application_fingerprint(snapshot: dict) -> str:
    if not snapshot:
        return ''

    def business_values(value):
        if isinstance(value,dict):
            return {k:business_values(v) for k,v in value.items()
                    if k not in _IMPORT_FIELDS and not k.startswith('source_')}
        if isinstance(value,list):
            return [business_values(v) for v in value]
        return value

    payload=json.dumps(business_values(snapshot),ensure_ascii=False,sort_keys=True,separators=(',',':'),default=str)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def review_freshness(record, audit) -> dict:
    if record is None:
        return {'status':'APPLICATION_MISSING','needs_reaudit':True,'message':'当前业务数据中未找到该申请单，以下为历史审核快照。'}
    fingerprint=getattr(audit,'application_fingerprint','') or application_fingerprint(getattr(audit,'application_snapshot',{}))
    if not fingerprint:
        return {'status':'UNVERIFIED','needs_reaudit':True,'message':'历史申请快照不完整，请重新核验当前申请数据。'}
    changed=fingerprint != application_fingerprint(record.model_dump(mode='json'))
    return {'status':'CHANGED' if changed else 'CURRENT','needs_reaudit':changed,
            'message':'申请数据已变化，保留上次审核结果，待重新审核。' if changed else ''}


def latest_completed_audits(audits) -> dict:
    latest={}
    def order(audit):
        moment=audit.created_at
        if moment.tzinfo is None:
            moment=moment.replace(tzinfo=UTC)
        return moment.timestamp(),getattr(audit,'audit_id','')
    for audit in sorted(audits,key=order):
        if getattr(audit,'execution_status','COMPLETED')=='COMPLETED':
            latest[(audit.business_type,audit.application_no)]=audit
    return latest


def has_unverified_checks(audit) -> bool:
    def field(item,name,default=None):
        return item.get(name,default) if isinstance(item,dict) else getattr(item,name,default)
    if field(audit,'risk_level')=='UNKNOWN' or field(field(audit,'summary'),'missing_checks',[]):
        return True
    return any(field(stage,'applicable',True) and
        (field(stage,'risk_level')=='UNKNOWN' or field(stage,'missing_rule_ids',[]))
        for stage in field(audit,'stage_results',[]))


def history_freshness(data_source, application_no, business_type, audit):
    try:
        record=data_source.get_application(application_no,business_type)
    except (KeyError,FileNotFoundError,ValueError):
        record=None
    return review_freshness(record,audit)
