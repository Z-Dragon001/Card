"""Join current business facts with immutable, completed review snapshots."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime


_IMPORT_FIELDS = {'record_id','raw_data','data_source','data_warnings','sync_metadata'}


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
    if getattr(audit,'human_review',{}).get('active'):
        from card_audit.review_outcomes import material_fingerprint
        manual=audit.human_review
        changed=record is None or manual.get('material_fingerprint') != material_fingerprint(record.model_dump(mode='json'))
        new_facts=changed or manual.get('new_facts',False)
        return {'status':'NEW_FACTS' if new_facts else 'HUMAN_REVIEWED','needs_reaudit':False,'new_facts':new_facts,
            'message':'出现新事实，保留人工结论，等待重新认定。' if new_facts else '已人工复核，沿用人工结论。'}
    if record is None:
        return {'status':'APPLICATION_MISSING','needs_reaudit':True,'message':'当前业务数据中未找到该申请单，以下为历史审核快照。'}
    fingerprint=getattr(audit,'application_fingerprint','') or application_fingerprint(getattr(audit,'application_snapshot',{}))
    if not fingerprint:
        return {'status':'UNVERIFIED','needs_reaudit':True,'message':'历史申请快照不完整，请重新核验当前申请数据。'}
    changed=fingerprint != application_fingerprint(record.model_dump(mode='json'))
    reference=getattr(audit,'reference_version','')
    current_reference=getattr(record,'sync_metadata',{}).get('reference_version','')
    meta=getattr(record,'sync_metadata',{})
    previous=getattr(audit,'application_snapshot',{}).get('sync_metadata',{})
    if not changed and meta.get('live_enabled') and (meta.get('expired_components') or meta.get('status_expired') or
        (previous.get('quality') and previous['quality']!=meta.get('quality')) or
        (getattr(audit,'sync_context',{}).get('reference_coverage_complete') and not meta.get('reference_coverage_complete',True))):
        return {'status':'SYNC_STALE','needs_reaudit':True,'message':'资料质量或核验时效已变化，以下保留当时审核结果，请先对齐资料后复核。'}
    if not changed and reference and current_reference and reference!=current_reference:
        return {'status':'REFERENCE_CHANGED','needs_reaudit':True,'message':'关联参考资料已有更新，以下保留当时审核结果，建议复核。'}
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
