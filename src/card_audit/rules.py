from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from functools import lru_cache

from card_audit.associations import operators_for
from card_audit.models import (AuditStage, BusinessType, EnterpriseCheck, RiskLevel, RuleDefinition,
                               RuleResult, RuleSet, RuleStageFinding, RuleStatus, OperatorRequestState)
from card_audit.normalization import compact, identifier, phone, text


def exact_address(value):
    raw=re.sub(r'[（(](?:自主申报|住所申报|申报承诺)[）)]','',text(value))
    # Preserve digits and apartment numbers; normalize punctuation only.
    raw=re.sub(r'[-—－]+','-',raw)
    return re.sub(r'[\s,，。.;；:：]+','',raw).lower()


def shared_address(value):
    raw=re.sub(r'[（(](?:自主申报|住所申报|申报承诺)[）)]','',text(value))
    raw=re.sub(r'[-—－]+\s*\d+[A-Za-z]?\s*$', '',raw)
    raw=re.sub(r'(?<=[栋幢])(?:\d+单元)?\d+(?:室|房)?\s*$','',raw)
    raw=re.sub(r'(?<=号楼)(?:\d+单元)?\d+(?:室|房)?\s*$','',raw)
    raw=re.sub(r'\d+(?:室|房)\s*$','',raw)
    return compact(raw)


@lru_cache(maxsize=1)
def _hubei_regions():
    data=json.loads((Path(__file__).parent/'static/hubei-counties.json').read_text(encoding='utf-8'))
    return [(f['properties']['region'],f['properties']['name']) for f in data['features']]


def address_region(value):
    raw=re.sub(r'\s+','',text(value))
    if raw.startswith('湖北省'):
        raw=raw.replace('监利县','监利市')
        matches=[(raw.index(area),area) for area,_ in _hubei_regions() if area in raw]
        if matches:return min(matches,key=lambda p:(p[0],-len(p[1])))[1]
        matches=[area for area,name in _hubei_regions() if name in raw and
                 (area=='湖北省'+name or area.removeprefix('湖北省').removesuffix(name) in raw)]
        return max(matches,key=len) if matches else ''
    # Stop at the first complete province/city/district; some crawled fields repeat the full address.
    match=re.match(r'(.{2,8}省)(.{2,12}?(?:市|自治州|地区))(.{1,18}?(?:区|县|市))',raw)
    if match: return ''.join(match.groups())
    match=re.match(r'(北京市|上海市|天津市|重庆市)(.{1,15}?(?:区|县))',raw)
    if match: return ''.join(match.groups())
    # Hubei province-administered cities are county-level themselves.
    match=re.match(r'(湖北省)(仙桃市|潜江市|天门市|神农架林区)',raw)
    return ''.join(match.groups()) if match else ''


def people(record):
    return [('AGENT',record.agent_id,record.agent_phone),('LEGAL',record.legal_person_id,record.legal_person_phone),
            *[('OPERATOR',o.person_id,o.phone) for o in operators_for(record)]]


def evidence_record(r):
    return {k:getattr(r,k) for k in ('application_no','company_name','unified_social_credit_code','application_status',
            'company_address','agent_name','agent_id','agent_phone','legal_person_name','legal_person_id','legal_person_phone')} | {
                'application_time':r.application_time.isoformat() if r.application_time else None,
                'operators':[o.model_dump(mode='json') for o in operators_for(r)],'source_file':r.source_file,
                'source_sheet':r.source_sheet,'source_row':r.source_row}


class HistoryLookup:
    def __init__(self,index):
        self.by_person=defaultdict(list); self.by_phone=defaultdict(list)
        self.by_exact=defaultdict(list); self.by_shared=defaultdict(list); self.by_region=defaultdict(list)
        for r in index.records:
            if r.business_type != BusinessType.NEW or r.application_status not in {'制卡中','已处理'}: continue
            for role,pid,number in people(r):
                if identifier(pid): self.by_person[(role,identifier(pid))].append(r)
                if phone(number): self.by_phone[phone(number)].append(r)
            for target,key in [(self.by_exact,exact_address(r.company_address)),
                               (self.by_shared,shared_address(r.company_address)),
                               (self.by_region,address_region(r.company_address_region or r.company_address))]:
                if key: target[key].append(r)


class RuleEngine:
    def __init__(self,config_path: Path,risk_store=None):
        self.config_path=Path(config_path)
        self._base=RuleSet.model_validate_json(self.config_path.read_text(encoding='utf-8'))
        self.risk_store=risk_store
        self._index=None; self._lookup=None; self._lock=threading.RLock()

    @property
    def rule_set(self):
        result=self._base.model_copy(deep=True)
        if self.risk_store:
            overrides=self.risk_store.rule_overrides()
            for rule in result.rules:
                if rule.id in overrides:
                    rule.enabled=bool(overrides[rule.id]['enabled']); rule.priority=RiskLevel(overrides[rule.id]['priority'])
            if overrides:
                result.version += '+'+hashlib.sha256(json.dumps(overrides,sort_keys=True).encode()).hexdigest()[:10]
        result.rules.sort(key=lambda r:([AuditStage.AGENT,AuditStage.COMPANY,AuditStage.OPERATOR].index(r.stage),r.order,r.id))
        return result

    def update_rule(self,rule_id,changes):
        rule=next((r for r in self.rule_set.rules if r.id==rule_id),None)
        if not rule: raise KeyError('规则不存在')
        if not rule.implemented: raise ValueError('该业务规则待实现，暂不能启用')
        if set(changes)-{'enabled','priority'}: raise ValueError('仅支持修改启用状态与风险级别')
        priority=RiskLevel(changes.get('priority',rule.priority))
        if priority not in {RiskLevel.HIGH,RiskLevel.MEDIUM_HIGH,RiskLevel.LOW}: raise ValueError('风险级别必须为高、中、低')
        if rule.fixed_risk and priority!=RiskLevel.HIGH: raise ValueError('黑名单命中固定为高风险')
        enabled=changes.get('enabled',rule.enabled)
        if not isinstance(enabled,bool): raise ValueError('enabled必须为布尔值')
        self.risk_store.save_rule(rule_id,enabled,priority)
        return next(r for r in self.rule_set.rules if r.id==rule_id)

    def run(self,record,index,enterprise: EnterpriseCheck):
        rule_set = self.rule_set
        with self._lock:
            if self._index is not index:
                self._index=index; self._lookup=HistoryLookup(index)
            lookup=self._lookup
        results=[]
        if record.business_type != BusinessType.NEW:
            return [RuleResult(rule_id='PENDING',rule_name='业务审核规则待完善',status=RuleStatus.NOT_EVALUATED,
                     risk_level=RiskLevel.UNKNOWN,summary='该业务已接入数据查询和统计，审核规则尚未实现。',source='SYSTEM')]
        for definition in rule_set.rules:
            if not definition.enabled or record.business_type not in definition.business_types: continue
            findings=[]
            subjects=operators_for(record) if definition.stage==AuditStage.OPERATOR else [None]
            if definition.stage==AuditStage.OPERATOR and record.operator_request_state==OperatorRequestState.NONE:
                results.append(RuleResult(rule_id=definition.id,rule_name=definition.name,status=RuleStatus.NOT_APPLICABLE,
                    risk_level=RiskLevel.NONE,summary='本申请未申请操作员卡',rule_version=rule_set.version))
                continue
            if not subjects: subjects=[None]
            for operator in subjects:
                try:
                    finding=self._evaluate(definition,record,lookup,operator)
                except (ValueError,TypeError,KeyError) as exc:
                    finding=RuleStageFinding(stage=definition.stage,subject_role=definition.stage.value,
                        subject_ref=f'operator:{operator.sequence}' if operator else '',status=RuleStatus.ERROR,
                        risk_level=RiskLevel.UNKNOWN,summary=f'规则执行失败：{exc}')
                findings.append(finding)
            status=next((s for s in (RuleStatus.HIT,RuleStatus.ERROR,RuleStatus.NOT_EVALUATED) if any(f.status==s for f in findings)),RuleStatus.NOT_HIT)
            results.append(RuleResult(rule_id=definition.id,rule_name=definition.name,status=status,
                risk_level=definition.priority if status==RuleStatus.HIT else RiskLevel.UNKNOWN if status in {RuleStatus.ERROR,RuleStatus.NOT_EVALUATED} else RiskLevel.NONE,
                summary='；'.join(f.summary for f in findings),stage_findings=findings,
                evidence=[e for f in findings if f.status==RuleStatus.HIT for e in f.evidence],
                source='RISK_LIST' if definition.executor.startswith('blacklist_') else 'DATABASE',rule_version=rule_set.version))
        return results

    def _evaluate(self,d,r,lookup,o):
        role='OPERATOR' if d.stage==AuditStage.OPERATOR else 'AGENT' if d.stage==AuditStage.AGENT else 'LEGAL'
        pid,number=(o.person_id,o.phone) if o else (r.agent_id,r.agent_phone) if role=='AGENT' else (r.legal_person_id,r.legal_person_phone)
        label=f'操作员{o.sequence} {o.name}'.strip() if o else '经办人' if role=='AGENT' else '公司/法人'
        def finding(status,summary,evidence=None):
            return RuleStageFinding(stage=d.stage,subject_role=label,subject_ref=f'operator:{o.sequence}' if o else '',
                status=status,risk_level=d.priority if status==RuleStatus.HIT else RiskLevel.UNKNOWN if status==RuleStatus.NOT_EVALUATED else RiskLevel.NONE,
                summary=summary,evidence=evidence or [])
        if role=='OPERATOR' and o is None:
            return finding(RuleStatus.NOT_EVALUATED,'已申请操作员卡但缺少操作员明细')
        executor=d.executor
        if executor.startswith('blacklist_'):
            kind,value={'blacklist_agent':('USER',r.agent_id),'blacklist_legal':('USER',r.legal_person_id),
                'blacklist_company':('COMPANY',r.unified_social_credit_code),
                'blacklist_region':('REGION',r.company_address_region or r.company_address),
                'blacklist_operator':('USER',pid)}[executor]
            if not value: return finding(RuleStatus.NOT_EVALUATED,'缺少名单比对所需字段')
            matches=self.risk_store.match(kind,value) if self.risk_store else []
            return finding(RuleStatus.HIT if matches else RuleStatus.NOT_HIT,
                f'{label}命中{len(matches)}条名单' if matches else '未命中已启用名单',
                [{'blacklist_matches':matches}] if matches else [])
        threshold=int(d.threshold.get('count',1)); candidates=[]; values=set(); key=''; missing=''
        if executor.endswith('_phones') or executor.endswith('_companies') or executor=='operator_legals':
            if not identifier(pid): missing='缺少证件号，不能用姓名替代身份比对'
            else:
                candidates=lookup.by_person.get((role,identifier(pid)),[])
                records=[r,*candidates]
                if executor.endswith('_phones'):
                    for record in records:
                        values.update(phone(num) for pr,p,num in people(record) if pr==role and identifier(p)==identifier(pid) and phone(num))
                    key='phone_count'
                    if not phone(number): missing='缺少当前主体手机号'
                elif executor=='operator_legals':
                    values={identifier(record.legal_person_id) for record in records if identifier(record.legal_person_id)}
                    key='legal_person_count'
                    if not r.legal_person_id: missing='缺少当前法人证件号'
                else:
                    values={record.unified_social_credit_code for record in records if record.unified_social_credit_code}
                    key='company_count'
                    if not r.unified_social_credit_code: missing='缺少当前企业统一社会信用代码'
        elif executor.endswith('_phone_people'):
            if not phone(number): missing='缺少当前主体手机号'
            else:
                candidates=lookup.by_phone.get(phone(number),[])
                values={identifier(p) for record in [r,*candidates] for _,p,num in people(record)
                        if identifier(p) and phone(num)==phone(number)}
                key='person_count'
                if not identifier(pid): missing='缺少当前主体证件号'
        elif executor in {'shared_address','exact_address','region_week'}:
            if executor=='shared_address':
                target=shared_address(r.company_address); candidates=lookup.by_shared.get(target,[])
            elif executor=='exact_address':
                target=exact_address(r.company_address); candidates=lookup.by_exact.get(target,[])
            else:
                target=address_region(r.company_address_region or r.company_address)
                candidates=lookup.by_region.get(target,[])
                if r.application_time:
                    start=r.application_time-timedelta(days=int(d.threshold.get('days',7)))
                    candidates=[h for h in candidates if h.application_time and start <= h.application_time <= r.application_time]
                else: missing='缺少申请时间，无法核对近一周'
            if not target: missing='缺少完整企业地址或可识别省市区'
            if not r.unified_social_credit_code: missing='缺少当前企业统一社会信用代码'
            values={h.unified_social_credit_code for h in [r,*candidates] if h.unified_social_credit_code}
            key='company_count'
        elif executor=='cross_roles':
            if not identifier(pid) or not identifier(r.legal_person_id): missing='缺少操作员或法人证件号'
            elif not r.unified_social_credit_code:missing='缺少当前企业统一社会信用代码，无法核对跨企业关系'
            else:
                candidates=[h for h in lookup.by_person.get(('LEGAL',identifier(pid)),[])
                    if h.unified_social_credit_code and h.unified_social_credit_code != r.unified_social_credit_code
                    and any(identifier(op.person_id)==identifier(r.legal_person_id) for op in operators_for(h))]
                values={h.unified_social_credit_code for h in candidates};key='company_count'
        else: missing='该规则待实现'
        if missing: return finding(RuleStatus.NOT_EVALUATED,missing)
        # Current snapshot participates in counts once, but is never a related row.
        unique={h.application_no:h for h in candidates if h.application_no != r.application_no}
        count=len(values)
        hit=count >= threshold
        summary=f'{label}：{d.name}，去重计数{count}，命中阈值≥{threshold}'
        evidence={'count':count,key:count,'threshold':threshold,'values':sorted(values),
                  'related_count':len(unique),'related_applications':[evidence_record(h) for h in unique.values()]}
        return finding(RuleStatus.HIT if hit else RuleStatus.NOT_HIT,summary,[evidence])
