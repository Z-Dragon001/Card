from datetime import datetime,UTC

from card_audit.models import AuditStage,RiskLevel,RuleResult,RuleStageFinding,RuleStatus
from .models import TERMINAL_STATUSES,HOT_STATUSES


def too_old(value,seconds):
    if not value:return True
    try:
        moment=datetime.fromisoformat(value)
        if moment.tzinfo is None:moment=moment.replace(tzinfo=UTC)
        return (datetime.now(UTC)-moment).total_seconds()>seconds
    except (ValueError,TypeError):return True


def sync_metadata(row,settings,status,reference_version='',live_enabled=False):
    import json
    meta={'quality':json.loads(row['quality_json']) if row['quality_json'] else {},
          'status_checked_at':row['status_checked_at'],'detail_checked_at':row['detail_checked_at'],
          'last_seen_at':row['last_seen_at'],'component_checked_at':json.loads(row['component_checked_json'] or '{}'),
          'reference_version':str(reference_version),'live_enabled':live_enabled}
    # 终态(含退单)不再流转：复审与详情时长统一按终态间隔计算。
    detail_age=max(300,2*(settings.final_detail_interval_seconds if status in TERMINAL_STATUSES else settings.active_detail_interval_seconds))
    status_age=max(300,2*(settings.final_detail_interval_seconds if status in TERMINAL_STATUSES else settings.hot_interval_seconds if status in HOT_STATUSES else settings.warm_interval_seconds))
    meta['expired_components']=[kind for kind in ('DETAIL','OPERATORS') if meta['quality'].get(kind)=='COMPLETE'
        and too_old(meta['detail_checked_at'] if kind=='DETAIL' else meta['component_checked_at'].get(kind),detail_age)]
    meta['status_max_age_seconds']=status_age
    meta['status_expired']=too_old(meta['status_checked_at'],status_age)
    return meta


def quality_rules(record,context):
    if not context.get('live_enabled'):return []
    checks=[];quality=record.sync_metadata.get('quality',{})
    common=[AuditStage.AGENT,AuditStage.COMPANY,AuditStage.OPERATOR]
    expired=record.sync_metadata.get('expired_components',[])
    if quality.get('DETAIL')!='COMPLETE' or 'DETAIL' in expired:checks.append(('SYNC-DETAIL','申请详情完整性','申请详情尚未成功补齐或已过期，当前人员及地址资料需要核验。',common))
    if record.operator_request_state=='REQUESTED' and (quality.get('OPERATORS')!='COMPLETE' or 'OPERATORS' in expired):
        checks.append(('SYNC-OPERATORS','操作员同步完整性','操作员资料尚未成功补齐，不能将旧资料视为本次已核验。',[AuditStage.OPERATOR]))
    if not context.get('reference_coverage_complete'):
        checks.append(('SYNC-HISTORY','历史参考范围完整性','历史列表覆盖或参考申请详情尚未全部对齐、部分资料已过期，未命中不代表已排除关联风险。',common))
    checked=record.sync_metadata.get('status_checked_at')
    if too_old(checked,record.sync_metadata.get('status_max_age_seconds',context.get('status_max_age_seconds',300))):
        checks.append(('SYNC-STATUS','当前状态核验时间','当前状态尚未近期成功核对，请优先对齐该申请。',common))
    return [RuleResult(rule_id=code,rule_name=name,status=RuleStatus.NOT_EVALUATED,risk_level=RiskLevel.UNKNOWN,summary=message,
        source='LIVE_DATABASE',stage_findings=[RuleStageFinding(stage=stage,subject_role='DATA',status=RuleStatus.NOT_EVALUATED,
            risk_level=RiskLevel.UNKNOWN,summary=message) for stage in stages]) for code,name,message,stages in checks]
