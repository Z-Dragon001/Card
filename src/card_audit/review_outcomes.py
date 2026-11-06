"""Derived query dimensions and application-level human decisions; never rewrite audit snapshots."""
from __future__ import annotations

import json
import hashlib
from card_audit.models import RiskLevel, RuleStatus
from card_audit.review_state import application_fingerprint

RANK = {'NONE': 0, 'UNKNOWN': 0, 'LOW': 1, 'MEDIUM_HIGH': 2, 'HIGH': 3}


def material_fingerprint(snapshot):
    return application_fingerprint({k:v for k,v in snapshot.items() if k not in {
        'application_status','application_time','cancellation_time','government_check_status',
        'face_check_status','seal_check_status','signature_check_status'}})


def blacklist_keys(audit):
    return sorted({f"{entry.get('kind')}:{entry.get('match_key')}"
        for rule in audit.rule_results if rule.status == RuleStatus.HIT
        for evidence in rule.evidence for entry in evidence.get('blacklist_matches',[])})


def enterprise_risk_keys(audit):
    keys=set()
    for rule in audit.rule_results:
        for evidence in rule.evidence:
            if evidence.get('evidence_type')!='enterprise_risk':continue
            for section in ('registration','abnormal','dishonest','enforcement'):
                value=evidence.get(section,{})
                if not value.get('hit'):continue
                rows=[{'status':value.get('status')}] if section=='registration' else value.get('records',[])
                for row in rows:
                    keys.add(section+':'+hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False).encode()).hexdigest())
    return sorted(keys)


def flag_current_facts(audit, record, policy):
    if not audit.human_review.get('active'):
        return audit
    from card_audit.rules import people
    from card_audit.normalization import identifier, compact
    rules={r['executor'] for r in policy['rule_set']['rules'] if r['enabled'] and r['executor'].startswith('blacklist_')
           and audit.business_type.value in r['business_types']}
    current=set()
    if record:
        keys={'blacklist_agent':('USER',[identifier(record.agent_id)]),
              'blacklist_legal':('USER',[identifier(record.legal_person_id)]),
              'blacklist_operator':('USER',[identifier(p) for role,p,_ in people(record) if role=='OPERATOR']),
              'blacklist_company':('COMPANY',[identifier(record.unified_social_credit_code)]),
              'blacklist_region':('REGION',[compact(record.company_address_region or record.company_address)])}
        for executor in rules:
            kind,values=keys[executor]
            for e in policy['lists']:
                if e['kind']==kind and e['match_key'] and any(
                    e['match_key'] in v if kind=='REGION' else e['match_key']==v for v in values if v):
                    current.add(f"{kind}:{e['match_key']}")
    manual=audit.human_review
    changed=record is None or manual.get('material_fingerprint')!=material_fingerprint(record.model_dump(mode='json'))
    manual['new_facts']=bool(changed or current-set(manual.get('blacklist_keys',[]))
        or set(enterprise_risk_keys(audit))-set(manual.get('enterprise_risk_keys',[])))
    manual['message']='出现新事实，保留人工结论，等待重新认定。' if manual['new_facts'] else ''
    return audit


def dimensions(audit):
    pending=set(); hits={}; findings=[]
    for rule in audit.rule_results:
        children=rule.stage_findings or [rule]
        for child in children:
            incomplete=any(e.get('incomplete') for e in child.evidence)
            if child.status in {RuleStatus.NOT_EVALUATED,RuleStatus.ERROR} or incomplete:
                pending.add(rule.rule_id)
            if child.status == RuleStatus.HIT:
                if RANK[child.risk_level] > RANK.get(hits.get(rule.rule_id,''),-1):
                    hits[rule.rule_id]=child.risk_level
            findings.append({'rule_id':rule.rule_id,'stage':getattr(child,'stage','').value if getattr(child,'stage',None) else '',
                'subject_ref':getattr(child,'subject_ref',''),'status':child.status.value,'risk_level':child.risk_level.value,
                'evidence':child.evidence,'blacklist':rule.source=='RISK_LIST'})
    for stage in audit.stage_results:
        if not stage.applicable:continue
        pending.update(stage.missing_rule_ids)
        if not stage.rule_results:pending.add('STAGE-NO-RULE:'+stage.stage.value)
        for child in stage.rule_results:
            if child.status in {RuleStatus.NOT_EVALUATED,RuleStatus.ERROR} or any(e.get('incomplete') for e in child.evidence):
                pending.add(child.rule_id)
    if not audit.rule_results:pending.add('NO-RULES')
    historical=not audit.stage_results
    if historical:pending.add('HISTORY-CHECKS')
    bucket=audit.risk_level
    if bucket==RiskLevel.NONE and (pending or audit.summary.missing_checks):bucket=RiskLevel.UNKNOWN
    return {'query_bucket':bucket,'verification_status':'HISTORY_UNKNOWN' if historical else 'PENDING' if pending or audit.summary.missing_checks or bucket==RiskLevel.UNKNOWN else 'COMPLETE',
        'pending_count':len(pending),'risk_counts':{level:sum(v==level for v in hits.values()) for level in ['HIGH','MEDIUM_HIGH','LOW']},
        'blacklist':bool(blacklist_keys(audit)),'findings':findings}


def initialize(connection, result_reader):
    connection.executescript('''
        CREATE TABLE IF NOT EXISTS application_review_events(
            event_id TEXT PRIMARY KEY,business_type TEXT NOT NULL,application_no TEXT NOT NULL,
            audit_id TEXT NOT NULL,created_at TEXT NOT NULL,state TEXT NOT NULL,risk_level TEXT,
            decision_json TEXT NOT NULL, FOREIGN KEY(audit_id) REFERENCES audit_results(audit_id));
        CREATE TABLE IF NOT EXISTS application_review_current(
            business_type TEXT NOT NULL,application_no TEXT NOT NULL,event_id TEXT NOT NULL,
            PRIMARY KEY(business_type,application_no),FOREIGN KEY(event_id) REFERENCES application_review_events(event_id));
        CREATE TABLE IF NOT EXISTS audit_policy_snapshots(
            snapshot_id TEXT PRIMARY KEY,matching_version TEXT NOT NULL,snapshot_json TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit_outcomes(
            audit_id TEXT PRIMARY KEY,computed_risk_level TEXT NOT NULL,query_bucket TEXT NOT NULL,
            verification_status TEXT NOT NULL,pending_count INTEGER NOT NULL,high_count INTEGER NOT NULL,
            medium_count INTEGER NOT NULL,low_count INTEGER NOT NULL,blacklist INTEGER NOT NULL,
            FOREIGN KEY(audit_id) REFERENCES audit_results(audit_id));
        CREATE TABLE IF NOT EXISTS audit_rule_findings(
            audit_id TEXT NOT NULL,ordinal INTEGER NOT NULL,rule_id TEXT NOT NULL,stage TEXT NOT NULL,
            subject_ref TEXT NOT NULL,status TEXT NOT NULL,risk_level TEXT NOT NULL,blacklist INTEGER NOT NULL,
            evidence_json TEXT NOT NULL,PRIMARY KEY(audit_id,ordinal),FOREIGN KEY(audit_id) REFERENCES audit_results(audit_id));
        CREATE INDEX IF NOT EXISTS idx_findings_filter ON audit_rule_findings(rule_id,stage,risk_level,status);
        CREATE INDEX IF NOT EXISTS idx_review_app ON application_review_events(business_type,application_no,created_at);
    ''')
    for row in connection.execute('SELECT * FROM audit_results WHERE audit_id NOT IN (SELECT audit_id FROM audit_outcomes)').fetchall():
        save_dimensions(connection,result_reader(row))


def save_dimensions(connection,audit):
    data=dimensions(audit); counts=data['risk_counts']
    connection.execute('INSERT OR IGNORE INTO audit_outcomes VALUES(?,?,?,?,?,?,?,?,?)',(
        audit.audit_id,audit.risk_level.value,data['query_bucket'].value,data['verification_status'],data['pending_count'],
        counts['HIGH'],counts['MEDIUM_HIGH'],counts['LOW'],int(data['blacklist'])))
    for i,f in enumerate(data['findings']):
        connection.execute('INSERT OR IGNORE INTO audit_rule_findings VALUES(?,?,?,?,?,?,?,?,?)',(
            audit.audit_id,i,f['rule_id'],f['stage'],f['subject_ref'],f['status'],f['risk_level'],int(f['blacklist']),json.dumps(f['evidence'],ensure_ascii=False)))


def project(audit,event=None):
    result=audit.model_copy(deep=True); data=dimensions(audit)
    result.computed_risk_level=audit.risk_level
    result.risk_level=data['query_bucket']
    result.verification_status=data['verification_status'];result.risk_counts=data['risk_counts']|{'pending':data['pending_count']}
    if event:
        manual=json.loads(event['decision_json'])
        active=event['state']=='ACTIVE'
        new_facts=active and (manual.get('material_fingerprint') != material_fingerprint(audit.application_snapshot)
            or bool(set(blacklist_keys(audit))-set(manual.get('blacklist_keys',[])))
            or bool(set(enterprise_risk_keys(audit))-set(manual.get('enterprise_risk_keys',[]))))
        result.human_review=manual|{'active':active,'event_id':event['event_id'],'new_facts':new_facts,
            'message':'出现新事实，保留人工结论，等待重新认定' if new_facts else ''}
        if active:
            result.risk_level=RiskLevel(event['risk_level'])
            result.summary.risk_summary=f"已人工复核：{manual['decision']}。"+(manual.get('comment') or '')
            result.summary.proposed_level=result.risk_level
    return result
