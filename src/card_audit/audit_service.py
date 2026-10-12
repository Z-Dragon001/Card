from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime

from card_audit.associations import AssociationIndex
from card_audit.data_sources.base import ApplicationDataSource
from card_audit.models import (
    AuditStage,
    AuditStageResult,
    AuditStageRuleResult,
    AuditResult,
    BatchAuditRequest,
    BatchJob,
    BusinessType,
    EnterpriseCheck,
    RiskLevel,
    RuleResult,
    RuleStatus,
    SingleAuditRequest,
    OperatorRequestState,
)
from card_audit.providers.enterprise import EnterpriseInfoProvider
from card_audit.providers.llm import LLMProvider
from card_audit.rules import RuleEngine
from card_audit.store import AuditStore


RISK_ORDER = {
    RiskLevel.UNKNOWN: -1,
    RiskLevel.NONE: 0,
    RiskLevel.LOW: 1,
    RiskLevel.MEDIUM_HIGH: 2,
    RiskLevel.HIGH: 3,
}


STAGE_RULES = {
    AuditStage.AGENT: set(),
    AuditStage.COMPANY: {
        "R001", "R005", "R006", "R009", "R010", "R011", "R016", "R017"
    },
    AuditStage.OPERATOR: {"R002", "R003", "R004"},
}

STAGE_NAMES = {
    AuditStage.AGENT: "经办人审核",
    AuditStage.COMPANY: "公司审核",
    AuditStage.OPERATOR: "操作员审核",
}


class AuditService:
    def __init__(
        self,
        data_source: ApplicationDataSource,
        rule_engine: RuleEngine,
        enterprise_provider: EnterpriseInfoProvider,
        llm_provider: LLMProvider,
        store: AuditStore,
        batch_max_workers: int = 2,
    ) -> None:
        self.data_source = data_source
        self.rule_engine = rule_engine
        self.enterprise_provider = enterprise_provider
        self.llm_provider = llm_provider
        self.store = store
        self.batch_max_workers = batch_max_workers
        self._index_lock = threading.RLock()
        self._indexes: dict[BusinessType, tuple[str, AssociationIndex]] = {}

    def _association_index(self, business_type: BusinessType) -> AssociationIndex:
        info = self.data_source.info(business_type)
        with self._index_lock:
            cached = self._indexes.get(business_type)
            if cached is None or cached[0] != info.source_version:
                index = AssociationIndex.build(
                    self.data_source.get_all_for_analysis(business_type)
                )
                self._indexes[business_type] = (info.source_version, index)
            return self._indexes[business_type][1]

    def invalidate_index(self) -> None:
        with self._index_lock:
            self._indexes.clear()

    def audit_single(self, request: SingleAuditRequest) -> AuditResult:
        record = self.data_source.get_application(
            request.application_no, request.business_type
        )
        enterprise_check = (
            self.enterprise_provider.check(record)
            if request.include_enterprise_check
            else EnterpriseCheck(
                available=False,
                provider="skipped",
                message="本次审核未请求企业信息核验",
            )
        )
        rule_results = self.rule_engine.run(
            record, self._association_index(request.business_type), enterprise_check
        )
        if request.include_llm_summary:
            for rule_result in rule_results:
                rule_result.model_analysis = self.llm_provider.analyze_rule(
                    record, rule_result
                )
        risk_level = self._risk_level(rule_results)
        stage_results = self._stage_results(rule_results, record)
        summary = (
            self.llm_provider.summarize(
                record, rule_results, enterprise_check, risk_level
            )
            if request.include_llm_summary
            else self._rule_only_summary(
                record, rule_results, enterprise_check, risk_level
            )
        )
        result = AuditResult(
            audit_id=str(uuid.uuid4()),
            application_no=record.application_no,
            business_type=record.business_type,
            company_name=record.company_name,
            unified_social_credit_code=record.unified_social_credit_code,
            application_time=record.application_time,
            application_status=record.application_status,
            record_id=record.record_id,
            source_version=record.source_version,
            source_row=record.source_row,
            source_sheet=record.source_sheet,
            requested_card_types=record.requested_card_types,
            operator_request_state=record.operator_request_state,
            operator_list_completeness=record.operator_list_completeness,
            operators=record.operators,
            risk_level=risk_level,
            rule_results=rule_results,
            enterprise_check=enterprise_check,
            summary=summary,
            stage_results=stage_results,
            audit_scope=(
                "full_new_application"
                if record.business_type == BusinessType.NEW
                else "full_cancel_application"
            ),
            created_at=datetime.now(UTC),
            rule_set_version=self.rule_engine.rule_set.version,
        )
        self.store.save_audit(result)
        return result

    @classmethod
    def _stage_results(
        cls, results: list[RuleResult], record
    ) -> list[AuditStageResult]:
        business_type = record.business_type
        stage_results: list[AuditStageResult] = []
        stages = (
            (AuditStage.AGENT, AuditStage.COMPANY, AuditStage.OPERATOR)
            if business_type == BusinessType.NEW
            else (AuditStage.COMPANY,)
        )
        for stage in stages:
            scoped = [item for item in results if item.rule_id in STAGE_RULES[stage]]
            finding_rows = [
                (item, finding)
                for item in results
                for finding in item.stage_findings
                if finding.stage == stage
            ]
            hits = [item for item in scoped if item.status == RuleStatus.HIT]
            hit_findings = [
                (item, finding)
                for item, finding in finding_rows
                if finding.status == RuleStatus.HIT
            ]
            missing = [
                item
                for item in scoped
                if item.status in {RuleStatus.NOT_EVALUATED, RuleStatus.ERROR}
            ]
            missing_findings = [
                (item, finding)
                for item, finding in finding_rows
                if finding.status in {RuleStatus.NOT_EVALUATED, RuleStatus.ERROR}
            ]
            applicable = not (
                stage == AuditStage.OPERATOR
                and record.operator_request_state == OperatorRequestState.NONE
            )
            applicability_reason = "本申请未申请操作员卡" if not applicable else ""
            levels = [item.risk_level for item in hits] + [
                finding.risk_level for _, finding in hit_findings
            ]
            risk_level = (
                RiskLevel.NONE
                if not applicable
                else max(levels, key=RISK_ORDER.get)
                if levels
                else (
                    RiskLevel.UNKNOWN if missing or missing_findings else RiskLevel.NONE
                )
            )
            if not applicable:
                opinion = "本申请未申请操作员卡，本阶段不参与风险计算。"
            elif hits:
                evidence = [item.summary for item in hits[:3]]
                evidence.extend(finding.summary for _, finding in hit_findings[:3])
                opinion = f"命中{len(hits) + len(hit_findings)}项风险检查：{'；'.join(evidence)}。建议人工重点核查。"
            elif hit_findings:
                opinion = f"命中{len(hit_findings)}项风险检查：{'；'.join(finding.summary for _, finding in hit_findings[:3])}。建议人工重点核查。"
            elif missing or missing_findings:
                names = [item.rule_name for item in missing]
                names.extend(
                    f"{item.rule_name}（{finding.subject_role}）"
                    for item, finding in missing_findings
                )
                opinion = f"已执行规则未发现异常，但有{len(names)}项尚未完成核验：{'、'.join(names[:3])}。"
            else:
                opinion = "本环节已执行的审核规则暂未发现明显风险。"
            rule_ids = list(
                dict.fromkeys(
                    [item.rule_id for item in scoped]
                    + [item.rule_id for item, _ in finding_rows]
                )
            )
            displayed_rules = [
                AuditStageRuleResult(
                    rule_id=item.rule_id,
                    rule_name=item.rule_name,
                    status=item.status,
                    risk_level=item.risk_level,
                    summary=item.summary,
                    evidence=item.evidence,
                    trace=item.trace,
                )
                for item in scoped
            ]
            displayed_rules.extend(
                AuditStageRuleResult(
                    rule_id=item.rule_id,
                    rule_name=item.rule_name,
                    status=finding.status,
                    risk_level=finding.risk_level,
                    summary=finding.summary,
                    subject_role=finding.subject_role,
                    evidence=finding.evidence,
                    trace=finding.trace,
                )
                for item, finding in finding_rows
            )
            stage_results.append(
                AuditStageResult(
                    stage=stage,
                    stage_name=STAGE_NAMES[stage],
                    risk_level=risk_level,
                    opinion=opinion,
                    applicable=applicable,
                    applicability_reason=applicability_reason,
                    rule_ids=rule_ids,
                    hit_rule_ids=list(
                        dict.fromkeys(
                            [item.rule_id for item in hits]
                            + [item.rule_id for item, _ in hit_findings]
                        )
                    ),
                    missing_rule_ids=list(
                        dict.fromkeys(
                            [item.rule_id for item in missing]
                            + [item.rule_id for item, _ in missing_findings]
                        )
                    ),
                    rule_results=displayed_rules,
                )
            )
        return stage_results

    def _rule_only_summary(self, record, rule_results, enterprise_check, risk_level):
        from card_audit.providers.llm import deterministic_summary

        return deterministic_summary(rule_results, risk_level)

    @staticmethod
    def _risk_level(results: list[RuleResult]) -> RiskLevel:
        hits = [
            result.risk_level for result in results if result.status == RuleStatus.HIT
        ]
        if hits:
            return max(hits, key=RISK_ORDER.get)
        if any(
            result.status in {RuleStatus.NOT_EVALUATED, RuleStatus.ERROR}
            for result in results
        ):
            return RiskLevel.UNKNOWN
        return RiskLevel.NONE

    def create_batch(self, request: BatchAuditRequest) -> BatchJob:
        now = datetime.now(UTC)
        job = BatchJob(
            job_id=str(uuid.uuid4()),
            status="PENDING",
            total=len(request.application_nos),
            business_type=request.business_type,
            created_at=now,
            updated_at=now,
        )
        self.store.save_batch(job)
        return job

    def run_batch(self, job_id: str, request: BatchAuditRequest) -> None:
        job = self.store.get_batch(job_id)
        if not job:
            return
        job.status = "RUNNING"
        job.updated_at = datetime.now(UTC)
        self.store.save_batch(job)

        def run(application_no: str) -> AuditResult:
            return self.audit_single(
                SingleAuditRequest(
                    application_no=application_no,
                    business_type=request.business_type,
                    include_enterprise_check=request.include_enterprise_check,
                    include_llm_summary=request.include_llm_summary,
                )
            )

        with ThreadPoolExecutor(max_workers=self.batch_max_workers) as executor:
            futures = {
                executor.submit(run, application_no): application_no
                for application_no in request.application_nos
            }
            for future in as_completed(futures):
                application_no = futures[future]
                try:
                    result = future.result()
                    job.audit_ids.append(result.audit_id)
                    if result.risk_level == RiskLevel.HIGH:
                        job.high_risk += 1
                except Exception as exc:
                    job.failed += 1
                    job.errors.append(
                        {
                            "application_no": application_no,
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )
                finally:
                    job.completed += 1
                    job.updated_at = datetime.now(UTC)
                    self.store.save_batch(job)
        job.status = "COMPLETED_WITH_ERRORS" if job.failed else "COMPLETED"
        job.updated_at = datetime.now(UTC)
        self.store.save_batch(job)
