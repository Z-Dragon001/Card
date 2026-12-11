from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime

from card_audit.associations import AssociationIndex
from card_audit.models import (AuditStage, AuditStageResult, AuditStageRuleResult, AuditResult, BatchJob,
    BusinessType, EnterpriseCheck, RiskLevel, RuleResult, RuleStatus, SingleAuditRequest, OperatorAuditResult,
    OperatorRequestState, OperatorListCompleteness, RuleModelAnalysis)
from card_audit.providers.llm import deterministic_summary

RISK_ORDER={RiskLevel.UNKNOWN:-1,RiskLevel.NONE:0,RiskLevel.LOW:1,RiskLevel.MEDIUM_HIGH:2,RiskLevel.HIGH:3}
STAGE_NAMES={AuditStage.AGENT:'经办人审核',AuditStage.COMPANY:'公司审核',AuditStage.OPERATOR:'操作员审核'}


class AuditService:
    def __init__(self,data_source,rule_engine,enterprise_provider,llm_provider,store,batch_max_workers=2,enterprise_risk_service=None):
        self.data_source=data_source;self.rule_engine=rule_engine;self.enterprise_provider=enterprise_provider
        self.llm_provider=llm_provider;self.store=store;self.batch_max_workers=batch_max_workers
        self.enterprise_risk_service=enterprise_risk_service
        self.integration_service=None;self._provider_snapshots={}
        self._index_lock=threading.RLock();self._indexes={}
        self._batch_lock=threading.Lock();self._running_batches=set()

    def _association_index(self,business_type):
        info=self.data_source.info(business_type)
        with self._index_lock:
            cached=self._indexes.get(business_type)
            if not cached or cached[0]!=info.source_version:
                self._indexes[business_type]=(info.source_version,AssociationIndex.build(self.data_source.get_all_for_analysis(business_type)))
            return self._indexes[business_type][1]

    def invalidate_index(self):
        with self._index_lock:self._indexes.clear()

    def _providers(self):
        return self.integration_service.snapshot(self.llm_provider,self.enterprise_risk_service) if self.integration_service else None

    def audit_single(self,request,job_id='',policy=None,providers=None):
        providers=providers or self._providers()
        llm=providers.llm if providers else self.llm_provider
        enterprise_service=providers.enterprise if providers else self.enterprise_risk_service
        policy=policy or self.rule_engine.policy_snapshot()
        policy_id=self.store.save_policy(policy)
        context={}
        if hasattr(self.data_source,'read_snapshot'):
            from card_audit.normalization import identifier
            records,state=self.data_source.read_snapshot()
            record=next((r for r in records if r.business_type==request.business_type and r.application_no==identifier(request.application_no)),None)
            if record is None:raise KeyError(f'申请单不存在：{request.application_no}')
            index=AssociationIndex.build([r for r in records if r.business_type==request.business_type])
            context=state.get('sync_context',{})
        else:
            record=self.data_source.get_application(request.application_no,request.business_type)
            index=self._association_index(request.business_type)
        enterprise=EnterpriseCheck(provider='not_required',message='未启用企业外部核验规则')
        needs_enterprise=record.business_type==BusinessType.NEW and any(
            r['executor']=='enterprise_risk' and r['enabled'] and record.business_type.value in r['business_types']
            for r in policy['rule_set']['rules'])
        if needs_enterprise:
            if request.include_enterprise_check and enterprise_service:
                enterprise=enterprise_service.check(record)
            else:
                from card_audit.enterprise_risk import unverified_evidence
                message='本次未执行企业外部核验，请重新审核并启用企业核验'
                enterprise=EnterpriseCheck(provider='qichacha',message=message,raw=unverified_evidence(record,message))
        rules=self.rule_engine.run(record,index,enterprise,policy)
        from card_audit.data_sync.quality import quality_rules
        rules.extend(quality_rules(record,context))
        if request.include_llm_summary:
            for rule in rules:
                if len(rule.stage_findings)>1:
                    analyses=[]
                    for finding in rule.stage_findings:
                        scoped=rule.model_copy(update={'summary':finding.summary,'status':finding.status,
                            'risk_level':finding.risk_level,'evidence':finding.evidence,'stage_findings':[finding]})
                        finding.model_analysis=llm.analyze_rule(record,scoped)
                        analyses.append(finding.model_analysis)
                    rule.model_analysis=RuleModelAnalysis(explanation='；'.join(a.explanation for a in analyses),
                        generated_by=analyses[0].generated_by)
                else:
                    rule.model_analysis=llm.analyze_rule(record,rule)
                    for finding in rule.stage_findings:finding.model_analysis=rule.model_analysis
        risk=self._risk_level(rules)
        stages=self._stage_results(rules,record)
        incomplete=[s for s in stages if s.applicable and (s.missing_rule_ids or s.risk_level==RiskLevel.UNKNOWN)]
        if incomplete and risk==RiskLevel.NONE:risk=RiskLevel.UNKNOWN
        summary=llm.summarize(record,rules,enterprise,risk) if request.include_llm_summary else deterministic_summary(rules,risk)
        summary.proposed_level=risk
        summary.missing_checks=list(dict.fromkeys([*summary.missing_checks,*[s.stage_name for s in incomplete]]))
        if risk==RiskLevel.UNKNOWN:
            if not summary.missing_checks:summary.missing_checks=['操作员明细不完整或未启用可执行规则']
            summary.risk_summary='存在尚未完成的核验项，请补充信息或启用规则后重新审核。'
        result=AuditResult(audit_id=str(uuid.uuid4()),application_no=record.application_no,business_type=record.business_type,
            company_name=record.company_name,unified_social_credit_code=record.unified_social_credit_code,
            application_time=record.application_time,application_status=record.application_status,record_id=record.record_id,
            source_version=record.source_version,source_row=record.source_row,source_sheet=record.source_sheet,
            requested_card_types=record.requested_card_types,operator_request_state=record.operator_request_state,
            operator_list_completeness=record.operator_list_completeness,operators=record.operators,
            risk_level=risk,rule_results=rules,enterprise_check=enterprise,summary=summary,stage_results=stages,
            audit_scope='full_new_application' if record.business_type==BusinessType.NEW else 'pending_business_rules',
            created_at=datetime.now(UTC),rule_set_version=policy['rule_set']['version'],policy_snapshot_id=policy_id,
            origin='BATCH' if job_id else 'SINGLE',job_id=job_id,application_snapshot=record.model_dump(mode='json'),
            reference_version=context.get('reference_version',''),sync_context=context,
            integration_versions=providers.versions if providers else {})
        self.store.save_audit(result)
        return self.store.get_audit(result.audit_id)

    @staticmethod
    def _risk_level(results):
        hits=[r.risk_level for r in results if r.status==RuleStatus.HIT]
        if hits:return max(hits,key=RISK_ORDER.get)
        if not results or any(r.status in {RuleStatus.NOT_EVALUATED,RuleStatus.ERROR} for r in results):return RiskLevel.UNKNOWN
        return RiskLevel.NONE

    @classmethod
    def _opinion(cls,rows):
        hits=[r for r in rows if r.status==RuleStatus.HIT]
        missing=[r for r in rows if r.status in {RuleStatus.NOT_EVALUATED,RuleStatus.ERROR}]
        if hits:
            descriptions=[r.model_analysis.explanation if r.model_analysis else r.summary for r in hits]
            return '命中'+str(len(hits))+'项风险：'+'；'.join(descriptions)+'。建议核对关联证据。'
        if missing:return '尚有'+str(len(missing))+'项未完成核验：'+'；'.join(r.summary for r in missing)
        if not rows:return '本阶段未启用审核规则，尚未完成核验。'
        return '已执行的审核规则未发现明显风险。'

    @classmethod
    def _stage_results(cls,results,record):
        stages=[]
        for stage in ([AuditStage.AGENT,AuditStage.COMPANY,AuditStage.OPERATOR] if record.business_type==BusinessType.NEW else [AuditStage.COMPANY]):
            rows=[]
            for rule in results:
                for finding in rule.stage_findings:
                    if finding.stage==stage:
                        rows.append(AuditStageRuleResult(rule_id=rule.rule_id,rule_name=rule.rule_name,
                            status=finding.status,risk_level=finding.risk_level,summary=finding.summary,
                            subject_role=finding.subject_role,subject_ref=finding.subject_ref,evidence=finding.evidence,
                            trace=finding.trace,model_analysis=finding.model_analysis))
                if rule.rule_id=='PENDING' and stage==AuditStage.COMPANY:
                    rows.append(AuditStageRuleResult(**rule.model_dump(exclude={'stage_findings','source','rule_version','required_data'})))
            applicable=not(stage==AuditStage.OPERATOR and record.operator_request_state==OperatorRequestState.NONE)
            if stage==AuditStage.OPERATOR and applicable and record.operator_list_completeness != OperatorListCompleteness.COMPLETE:
                rows.append(AuditStageRuleResult(rule_id='OP-DATA',rule_name='操作员明细完整性',status=RuleStatus.NOT_EVALUATED,
                    risk_level=RiskLevel.UNKNOWN,summary='操作员名单尚未完整核验，请核对申请人数及明细。'))
            operators=[]
            if stage==AuditStage.OPERATOR and applicable:
                for o in record.operators:
                    scoped=[row for row in rows if row.subject_ref==f'operator:{o.sequence}']
                    operators.append(OperatorAuditResult(sequence=o.sequence,name=o.name,person_id=o.person_id,
                        risk_level=cls._risk_level(scoped),opinion=cls._opinion(scoped),rule_results=scoped))
            stages.append(AuditStageResult(stage=stage,stage_name=STAGE_NAMES[stage],applicable=applicable,
                applicability_reason='' if applicable else '本申请未申请操作员卡',
                risk_level=cls._risk_level(rows) if applicable else RiskLevel.NONE,
                opinion=cls._opinion(rows) if applicable else '本申请未申请操作员卡，跳过本阶段。',
                rule_ids=list(dict.fromkeys(r.rule_id for r in rows)),
                hit_rule_ids=list(dict.fromkeys(r.rule_id for r in rows if r.status==RuleStatus.HIT)),
                missing_rule_ids=list(dict.fromkeys(r.rule_id for r in rows if r.status in {RuleStatus.NOT_EVALUATED,RuleStatus.ERROR}
                    or any(e.get('incomplete') for e in r.evidence))),
                rule_results=rows,operator_results=operators))
        return stages

    def resolve_batch(self,request,maximum=5000):
        if request.date_from and request.date_to and request.date_from>request.date_to:
            raise ValueError('开始日期不能晚于结束日期')
        if not request.application_nos:
            records,total=self.data_source.list_applications(query=request.query,page=1,page_size=maximum+1,
                application_status=request.application_status,date_from=request.date_from,date_to=request.date_to,
                business_type=request.business_type)
            if total>maximum:raise ValueError(f'单次批量审核最多{maximum}条，请缩小筛选范围')
            request.application_nos=[r.application_no for r in records]
        request.application_nos=list(dict.fromkeys(n.strip() for n in request.application_nos if n.strip()))
        if not request.application_nos:raise ValueError('筛选范围没有申请单')
        if len(request.application_nos)>maximum:raise ValueError(f'单次批量审核最多{maximum}条')
        return request

    def create_batch(self,request):
        now=datetime.now(UTC)
        job=BatchJob(job_id=str(uuid.uuid4()),status='PENDING',total=len(request.application_nos),business_type=request.business_type,
            created_at=now,updated_at=now,application_nos=request.application_nos,pending_nos=list(request.application_nos),
            include_enterprise_check=request.include_enterprise_check,include_llm_summary=request.include_llm_summary,
            filters=request.model_dump(mode='json',exclude={'application_nos'}),policy_snapshot=self.rule_engine.policy_snapshot())
        providers=self._providers()
        self._provider_snapshots[job.job_id]=providers
        job.integration_versions=providers.versions if providers else {}
        self.store.save_batch(job);return job

    def run_batch(self,job_id,request=None):
        """Audit every application still pending. Stops (PAUSED_ACCOUNT) the moment Qichacha reports an account problem, so a
        job never keeps paying for calls that are certain to fail; ``resume_batch`` later continues from exactly where it stopped."""
        job=self.store.get_batch(job_id)
        if not job:return
        with self._batch_lock:
            if job_id in self._running_batches:return
            self._running_batches.add(job_id)
        try:self._run_batch(job)
        finally:
            with self._batch_lock:self._running_batches.discard(job_id)

    def _run_batch(self,job):
        # A job created before resumable batches existed has no pending list: derive it from what was never audited.
        if not job.pending_nos and not job.unverified_nos and job.status=='PENDING' and not job.audit_ids:
            job.pending_nos=list(job.application_nos)
        job.status='RUNNING';job.pause_reason='';job.pause_message='';job.updated_at=datetime.now(UTC);self.store.save_batch(job)
        providers=self._provider_snapshots.pop(job.job_id,None) or self._providers()
        queue=list(dict.fromkeys([*job.unverified_nos,*job.pending_nos]))
        job.unverified_nos=[]
        halt=threading.Event();lock=threading.Lock();gate=threading.Lock()
        def run(number):
            # Checked and set under one lock: the application that sees the account problem closes the gate for every later one
            # *before* it returns, so no further application starts a (possibly billed) call after that.
            with gate:
                if halt.is_set():return number,None,'skipped'
            try:
                result=self.audit_single(SingleAuditRequest(application_no=number,business_type=job.business_type,
                    include_enterprise_check=job.include_enterprise_check,include_llm_summary=job.include_llm_summary),job.job_id,job.policy_snapshot or None,providers)
            except Exception as exc:
                return number,None,f'{type(exc).__name__}: {exc}'
            if job.include_enterprise_check and self._account_issue(result):
                with gate:halt.set()
            return number,result,None
        with ThreadPoolExecutor(max_workers=self.batch_max_workers) as executor:
            futures={executor.submit(run,n):n for n in queue}
            for future in as_completed(futures):
                number,result,error=future.result()
                with lock:
                    if error=='skipped':continue                      # stays in pending_nos for the resume
                    if number in job.pending_nos:job.pending_nos.remove(number)
                    if result is None:
                        job.failed+=1;job.errors.append({'application_no':number,'error':error})
                    else:
                        job.audit_ids.append(result.audit_id)
                        job.high_risk+=int(result.computed_risk_level==RiskLevel.HIGH)
                        issue=self._account_issue(result) if job.include_enterprise_check else None
                        if issue:
                            # The audit was saved (as 待核验, never as "no risk"); it is redone on resume, once the account works again.
                            job.unverified_nos.append(number)
                            if not job.pause_reason:
                                job.pause_reason,job.pause_message=issue
                            halt.set()
                    job.completed=job.total-len(job.pending_nos)-len(job.unverified_nos)
                    job.updated_at=datetime.now(UTC);self.store.save_batch(job)
        with lock:
            job.completed=job.total-len(job.pending_nos)-len(job.unverified_nos)
            if job.pause_reason:
                job.status='PAUSED_ACCOUNT'
            else:
                job.status='COMPLETED_WITH_ERRORS' if job.failed else 'COMPLETED'
            job.updated_at=datetime.now(UTC);self.store.save_batch(job)

    @staticmethod
    def _account_issue(result):
        from card_audit.enterprise_risk import enterprise_failure
        failure=enterprise_failure(result.enterprise_check.raw or {})
        # "No key configured" is not something that resumes by itself and never worked in this installation: such a job keeps
        # running exactly as before (every enterprise check shows as pending). Only a configured account that fails pauses it.
        return (failure[1],failure[2]) if failure and failure[0]=='account' and failure[1]!='not_configured' else None

    def resume_batch(self,job_id):
        """Continue a paused or interrupted job. Only what is left is audited; finished applications are never repeated."""
        job=self.store.get_batch(job_id)
        if job is None:raise KeyError(job_id)
        if job.status in {'PENDING','RUNNING'}:raise ValueError('任务正在运行')
        if not job.resumable:raise ValueError('该任务没有需要继续的申请单')
        if job.include_enterprise_check:
            enterprise=(self._providers().enterprise if self._providers() else self.enterprise_risk_service)
            client=getattr(enterprise,'client',None)
            if client is None or not (getattr(client,'_api_key','x') and getattr(client,'_secret_key','x')):
                raise PermissionError('企查查 Key 或 SecretKey 未配置，请先到「设置」里配置')
        job.resume_count+=1;job.status='PENDING';job.updated_at=datetime.now(UTC);self.store.save_batch(job)
        return job
