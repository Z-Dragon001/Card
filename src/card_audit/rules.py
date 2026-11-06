from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import defaultdict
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


RANK = {RiskLevel.NONE:0, RiskLevel.UNKNOWN:0, RiskLevel.LOW:1, RiskLevel.MEDIUM_HIGH:2, RiskLevel.HIGH:3}


def validate_thresholds(value):
    if not isinstance(value,dict) or set(value) != {'low','medium','high'}:
        raise ValueError('请同时填写低、中、高风险三个阈值')
    if any(type(v) is not int or v <= 0 for v in value.values()):
        raise ValueError('阈值必须为正整数')
    if not value['low'] < value['medium'] < value['high']:
        raise ValueError('阈值必须满足低风险 < 中风险 < 高风险')
    return dict(value)


class HistoryLookup:
    def __init__(self,index):
        self.by_person=defaultdict(list); self.by_phone=defaultdict(list)
        self.by_exact=defaultdict(list); self.by_shared=defaultdict(list)
        unique={(r.business_type,r.application_no):r for r in index.records}
        for r in unique.values():
            if r.business_type != BusinessType.NEW or r.application_status not in {'制卡中','已处理'}: continue
            for _,pid,number in people(r):
                if identifier(pid): self.by_person[identifier(pid)].append(r)
                if phone(number): self.by_phone[phone(number)].append(r)
            for target,key in [(self.by_exact,exact_address(r.company_address)),(self.by_shared,shared_address(r.company_address))]:
                if key: target[key].append(r)


class RuleEngine:
    def __init__(self,config_path: Path,risk_store=None):
        self.config_path=Path(config_path)
        self._base=RuleSet.model_validate_json(self.config_path.read_text(encoding='utf-8'))
        self.risk_store=risk_store
        self._index=None; self._lookup=None; self._lock=threading.RLock()

    def policy_snapshot(self):
        result=self._base.model_copy(deep=True)
        overrides,entries=self.risk_store.policy_inputs() if self.risk_store else ({},[])
        for rule in result.rules:
            override=overrides.get(rule.id,{})
            if override:
                rule.enabled=bool(override['enabled'])
                if override.get('threshold_json') and not rule.fixed_risk:
                    rule.threshold=validate_thresholds(json.loads(override['threshold_json']))
        result.rules.sort(key=lambda r:([AuditStage.AGENT,AuditStage.COMPANY,AuditStage.OPERATOR].index(r.stage),r.order,r.id))
        material={'rules':[r.model_dump(mode='json') for r in result.rules],
                  'blacklist':[(e['kind'],e['match_key']) for e in entries]}
        result.version=self._base.version+'+'+hashlib.sha256(json.dumps(material,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:12]
        return {'rule_set':result.model_dump(mode='json'),'lists':entries}

    @property
    def rule_set(self):
        return RuleSet.model_validate(self.policy_snapshot()['rule_set'])

    def update_rule(self,rule_id,changes):
        rule=next((r for r in self.rule_set.rules if r.id==rule_id),None)
        if not rule: raise KeyError('规则不存在')
        if not rule.implemented: raise ValueError('该业务规则待实现，暂不能启用')
        if set(changes)-{'enabled','threshold','priority'}: raise ValueError('仅支持修改启用状态与风险阈值')
        if 'priority' in changes and changes['priority'] != 'HIGH':
            raise ValueError('固定风险规则命中为高风险；计数规则请设置三级阈值')
        if rule.fixed_risk and 'threshold' in changes: raise ValueError('本规则固定高风险，无计数阈值')
        threshold=validate_thresholds(changes.get('threshold',rule.threshold)) if not rule.fixed_risk else {}
        enabled=changes.get('enabled',rule.enabled)
        if type(enabled) is not bool: raise ValueError('enabled必须为布尔值')
        self.risk_store.save_rule(rule_id,enabled,rule.priority,threshold)
        return next(r for r in self.rule_set.rules if r.id==rule_id)

    def run(self,record,index,enterprise: EnterpriseCheck,policy=None):
        policy=policy or self.policy_snapshot()
        rule_set=RuleSet.model_validate(policy['rule_set'])
        with self._lock:
            if self._index is not index:
                self._index=index; self._lookup=HistoryLookup(index)
            lookup=self._lookup
        results=[]
        if record.business_type != BusinessType.NEW:
            return [RuleResult(rule_id='PENDING',rule_name='业务审核规则待完善',status=RuleStatus.NOT_EVALUATED,
                     risk_level=RiskLevel.UNKNOWN,summary='该业务已接入数据查询和统计，审核规则尚未实现。',source='SYSTEM',rule_version=rule_set.version)]
        for definition in rule_set.rules:
            if not definition.enabled or record.business_type not in definition.business_types: continue
            if definition.stage==AuditStage.OPERATOR and record.operator_request_state==OperatorRequestState.NONE:
                results.append(RuleResult(rule_id=definition.id,rule_name=definition.name,status=RuleStatus.NOT_APPLICABLE,
                    risk_level=RiskLevel.NONE,summary='本申请未申请操作员卡',rule_version=rule_set.version))
                continue
            subjects=operators_for(record) if definition.stage==AuditStage.OPERATOR else [None]
            findings=[]
            for operator in subjects or [None]:
                try:
                    finding=self._evaluate(definition,record,lookup,operator,policy['lists'],enterprise)
                except (ValueError,TypeError,KeyError) as exc:
                    finding=RuleStageFinding(stage=definition.stage,subject_role=definition.stage.value,
                        subject_ref=f'operator:{operator.sequence}' if operator else '',status=RuleStatus.ERROR,
                        risk_level=RiskLevel.UNKNOWN,summary=f'规则执行失败：{exc}')
                findings.append(finding)
            status=next((s for s in (RuleStatus.HIT,RuleStatus.ERROR,RuleStatus.NOT_EVALUATED) if any(f.status==s for f in findings)),
                        RuleStatus.NOT_APPLICABLE if all(f.status==RuleStatus.NOT_APPLICABLE for f in findings) else RuleStatus.NOT_HIT)
            level=max((f.risk_level for f in findings if f.status==RuleStatus.HIT),key=RANK.get,default=RiskLevel.UNKNOWN if status in {RuleStatus.ERROR,RuleStatus.NOT_EVALUATED} else RiskLevel.NONE)
            results.append(RuleResult(rule_id=definition.id,rule_name=definition.name,status=status,risk_level=level,
                summary='；'.join(f.summary for f in findings),stage_findings=findings,
                evidence=[e for f in findings for e in f.evidence],
                source='QICHACHA' if definition.executor=='enterprise_risk' else
                    'RISK_LIST' if definition.executor.startswith('blacklist_') else 'DATABASE',rule_version=rule_set.version))
        return results

    def _evaluate(self,d,r,lookup,o,entries,enterprise=None):
        role='OPERATOR' if d.stage==AuditStage.OPERATOR else 'AGENT' if d.stage==AuditStage.AGENT else 'LEGAL'
        pid,number=(o.person_id,o.phone) if o else (r.agent_id,r.agent_phone) if role=='AGENT' else (r.legal_person_id,r.legal_person_phone)
        label=f'操作员{o.sequence} {o.name}'.strip() if o else '经办人' if role=='AGENT' else '法人'
        def finding(status,summary,evidence=None,level=None):
            return RuleStageFinding(stage=d.stage,subject_role=label,subject_ref=f'operator:{o.sequence}' if o else '',
                status=status,risk_level=level or (RiskLevel.HIGH if status==RuleStatus.HIT else RiskLevel.UNKNOWN if status in {RuleStatus.NOT_EVALUATED,RuleStatus.ERROR} else RiskLevel.NONE),
                summary=summary,evidence=evidence or [])
        if role=='OPERATOR' and o is None:
            return finding(RuleStatus.NOT_EVALUATED,'已申请操作员卡但缺少操作员明细')
        executor=d.executor
        if executor=='enterprise_risk':
            from card_audit.enterprise_risk import unverified_evidence
            evidence=(enterprise.raw if enterprise and enterprise.raw.get('evidence_type')=='enterprise_risk' else
                      unverified_evidence(r,'企业外部核验尚未执行'))
            labels={'registration':'企业登记注销','abnormal':'未移出的经营异常',
                    'dishonest':'失信被执行记录','enforcement':'被执行记录'}
            hits=[label for key,label in labels.items() if evidence[key]['hit']]
            pending=[label for key,label in labels.items() if not evidence[key]['complete']]
            summary=('发现：'+'、'.join(hits)) if hits else '已完成的企业核查未发现风险'
            if pending:summary+='；待核验：'+'、'.join(pending)
            result=finding(RuleStatus.HIT if hits else RuleStatus.NOT_EVALUATED if pending else RuleStatus.NOT_HIT,
                           summary,[evidence])
            result.subject_role='公司'
            return result
        if executor.startswith('blacklist_'):
            kind,value={'blacklist_agent':('USER',r.agent_id),'blacklist_legal':('USER',r.legal_person_id),
                'blacklist_company':('COMPANY',r.unified_social_credit_code),
                'blacklist_region':('REGION',r.company_address_region or r.company_address),
                'blacklist_operator':('USER',pid)}[executor]
            if not value: return finding(RuleStatus.NOT_EVALUATED,'缺少名单比对所需字段')
            key=compact(value) if kind=='REGION' else identifier(value)
            matches=[e for e in entries if e['kind']==kind and e['match_key'] and
                     (e['match_key'] in key if kind=='REGION' else e['match_key']==key)]
            return finding(RuleStatus.HIT if matches else RuleStatus.NOT_HIT,
                f'{label}命中{len(matches)}条名单' if matches else '未命中已启用名单',
                [{'blacklist_matches':matches}] if matches else [])
        target=identifier(pid); candidates=[]; values=set(); missing=False; key='company_count'
        if executor.endswith('_phone_people'):
            target=phone(number)
            if not target:return finding(RuleStatus.NOT_EVALUATED,'缺少当前主体手机号')
            candidates=lookup.by_phone.get(target,[])
            match=lambda h:any(phone(num)==target for _,p,num in people(h))
            collect=lambda h:[identifier(p) for _,p,num in people(h) if phone(num)==target]
            key='person_count'
        elif executor.endswith('_phones') or executor.endswith('_companies'):
            if not target:return finding(RuleStatus.NOT_EVALUATED,'缺少证件号，不能用姓名替代身份比对')
            candidates=lookup.by_person.get(target,[])
            match=lambda h:any(identifier(p)==target for _,p,num in people(h))
            if executor.endswith('_phones'):
                collect=lambda h:[phone(num) for _,p,num in people(h) if identifier(p)==target]
                key='phone_count'
            else:collect=lambda h:[identifier(h.unified_social_credit_code)]
        elif executor in {'shared_address','exact_address'}:
            normalize=shared_address if executor=='shared_address' else exact_address
            target=normalize(r.company_address)
            if not target:return finding(RuleStatus.NOT_EVALUATED,'缺少企业地址')
            candidates=(lookup.by_shared if executor=='shared_address' else lookup.by_exact).get(target,[])
            match=lambda h:normalize(h.company_address)==target
            collect=lambda h:[identifier(h.unified_social_credit_code)]
        elif executor.startswith('cross_'):
            first,second={'cross_agent_legal':('AGENT','LEGAL'),'cross_operator_legal':('OPERATOR','LEGAL'),
                          'cross_operator_agent':('OPERATOR','AGENT')}[executor]
            a=identifier(o.person_id if o else r.agent_id)
            b=identifier(r.agent_id if second=='AGENT' else r.legal_person_id)
            if not a or not b:return finding(RuleStatus.NOT_EVALUATED,'缺少交叉办理的两名人员证件号')
            if a==b:return finding(RuleStatus.NOT_APPLICABLE,'同一人兼任两个角色，不属于两人交叉办理')
            candidates=lookup.by_person.get(a,[])
            def match(h):
                ids1={identifier(p) for role,p,_ in people(h) if role==first}
                ids2={identifier(p) for role,p,_ in people(h) if role==second}
                return (a in ids1 and b in ids2) or (b in ids1 and a in ids2)
            collect=lambda h:[identifier(h.unified_social_credit_code)]
        else:return finding(RuleStatus.NOT_EVALUATED,'该规则待实现')
        # Replace an older copy of this application before matching or counting.
        unique={(h.business_type,h.application_no):h for h in candidates if (h.business_type,h.application_no)!=(r.business_type,r.application_no)}
        records=[r,*unique.values()]
        related=[]
        for h in records:
            if not match(h):continue
            items=collect(h);missing=missing or any(not v for v in items)
            values.update(v for v in items if v)
            related.append(evidence_record(h)|{'is_current':(h.business_type,h.application_no)==(r.business_type,r.application_no)})
        thresholds=validate_thresholds(d.threshold); count=len(values)
        level=next((level for name,level in [('high',RiskLevel.HIGH),('medium',RiskLevel.MEDIUM_HIGH),('low',RiskLevel.LOW)] if count>=thresholds[name]),RiskLevel.NONE)
        threshold=thresholds[{RiskLevel.HIGH:'high',RiskLevel.MEDIUM_HIGH:'medium'}.get(level,'low')]
        evidence={'count':count,key:count,'threshold':threshold,'thresholds':thresholds,'values':sorted(values),
                  'related_count':len(related),'related_applications':related,'incomplete':missing,'includes_current':True}
        summary=f'{d.name}，去重计数{"至少" if missing else ""}{count}，阈值≥{threshold}'
        if missing:summary+='；部分计数字段缺失，需核验'
        return finding(RuleStatus.HIT if level!=RiskLevel.NONE else RuleStatus.NOT_EVALUATED if missing else RuleStatus.NOT_HIT,
                       summary,[evidence],level if level!=RiskLevel.NONE else None)
