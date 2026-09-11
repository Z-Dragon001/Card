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
    AuditResult,
    BatchAuditRequest,
    BatchJob,
    EnterpriseCheck,
    RiskLevel,
    RuleResult,
    RuleStatus,
    SingleAuditRequest,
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
    AuditStage.AGENT: {"R007", "R008", "R013"},
    AuditStage.COMPANY: {
        "R001", "R005", "R006", "R009", "R010", "R011", "R012", "R014"
    },
    AuditStage.OPERATOR: {"R002", "R003", "R004", "R015"},
}

STAGE_NAMES = {
    AuditStage.AGENT: "经办人审核",
    AuditStage.COMPANY: "公司审核",
    AuditStage.OPERATOR: "操作员审核",
}

OPERATOR_DEMO_RULES = STAGE_RULES[AuditStage.OPERATOR]

OPERATOR_DEMO_STAGES = {
    AuditStage.AGENT: AuditStageResult(
        stage=AuditStage.AGENT,
        stage_name=STAGE_NAMES[AuditStage.AGENT],
        risk_level=RiskLevel.LOW,
        opinion=(
            "联系电话在近期申请中出现重复使用线索，暂未发现跨企业集中代办，"
            "建议结合原始材料人工确认。"
        ),
        is_demo=True,
    ),
    AuditStage.COMPANY: AuditStageResult(
        stage=AuditStage.COMPANY,
        stage_name=STAGE_NAMES[AuditStage.COMPANY],
        risk_level=RiskLevel.HIGH,
        opinion=(
            "企业成立时间较短且注册地址存在多企业共用线索；"
            "企查查接口接入后应进一步核验登记状态和历史变更。"
        ),
        is_demo=True,
    ),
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
        self._index_version = ""
        self._index: AssociationIndex | None = None

    def _association_index(self) -> AssociationIndex:
        info = self.data_source.info()
        with self._index_lock:
            if self._index is None or self._index_version != info.source_version:
                self._index = AssociationIndex.build(
                    self.data_source.get_all_for_analysis()
                )
                self._index_version = info.source_version
            return self._index

    def invalidate_index(self) -> None:
        with self._index_lock:
            self._index = None
            self._index_version = ""

    def audit_single(self, request: SingleAuditRequest) -> AuditResult:
        record = self.data_source.get_application(request.application_no)
        enterprise_check = (
            self.enterprise_provider.check(record)
            if request.include_enterprise_check and not request.operator_demo
            else EnterpriseCheck(
                available=False,
                provider="skipped",
                message=(
                    "操作员演示模式不请求企业信息核验"
                    if request.operator_demo
                    else "本次审核未请求企业信息核验"
                ),
            )
        )
        rule_results = self.rule_engine.run(
            record, self._association_index(), enterprise_check
        )
        if request.operator_demo:
            rule_results = [
                item for item in rule_results if item.rule_id in OPERATOR_DEMO_RULES
            ]
        risk_level = self._risk_level(rule_results)
        stage_results = (
            self._operator_demo_stage_results(rule_results)
            if request.operator_demo
            else self._stage_results(rule_results)
        )
        if request.operator_demo:
            summary = self._rule_only_summary(
                record, rule_results, enterprise_check, risk_level
            )
            summary.risk_summary = (
                f"本次演示仅对操作员环节执行真实审核。{summary.risk_summary}"
                "经办人和公司审核为演示样例。"
            )
            summary.generated_by = "rules:operator-demo"
        else:
            summary = self.llm_provider.summarize(
                record, rule_results, enterprise_check, risk_level
            ) if request.include_llm_summary else self._rule_only_summary(
                record, rule_results, enterprise_check, risk_level
            )
        result = AuditResult(
            audit_id=str(uuid.uuid4()),
            application_no=record.application_no,
            company_name=record.company_name,
            unified_social_credit_code=record.unified_social_credit_code,
            application_time=record.application_time,
            application_status=record.application_status,
            record_id=record.record_id,
            source_version=record.source_version,
            source_row=record.source_row,
            risk_level=risk_level,
            rule_results=rule_results,
            enterprise_check=enterprise_check,
            summary=summary,
            stage_results=stage_results,
            audit_scope="operator_demo" if request.operator_demo else "full",
            created_at=datetime.now(UTC),
            rule_set_version=self.rule_engine.rule_set.version,
        )
        self.store.save_audit(result)
        return result

    @classmethod
    def _operator_demo_stage_results(
        cls, results: list[RuleResult]
    ) -> list[AuditStageResult]:
        actual_operator = next(
            item
            for item in cls._stage_results(results)
            if item.stage == AuditStage.OPERATOR
        )
        return [
            OPERATOR_DEMO_STAGES[AuditStage.AGENT].model_copy(deep=True),
            OPERATOR_DEMO_STAGES[AuditStage.COMPANY].model_copy(deep=True),
            actual_operator,
        ]

    @classmethod
    def _stage_results(cls, results: list[RuleResult]) -> list[AuditStageResult]:
        stage_results: list[AuditStageResult] = []
        for stage in (AuditStage.AGENT, AuditStage.COMPANY, AuditStage.OPERATOR):
            scoped = [item for item in results if item.rule_id in STAGE_RULES[stage]]
            hits = [item for item in scoped if item.status == RuleStatus.HIT]
            missing = [
                item
                for item in scoped
                if item.status in {RuleStatus.NOT_EVALUATED, RuleStatus.ERROR}
            ]
            risk_level = cls._risk_level(scoped)
            if hits:
                evidence = "；".join(item.summary for item in hits[:3])
                opinion = f"命中{len(hits)}项风险规则：{evidence}。建议人工重点核查。"
            elif missing:
                names = "、".join(item.rule_name for item in missing[:3])
                opinion = f"已执行规则未发现异常，但有{len(missing)}项尚未完成核验：{names}。"
            else:
                opinion = "本环节已执行的审核规则暂未发现明显风险。"
            stage_results.append(
                AuditStageResult(
                    stage=stage,
                    stage_name=STAGE_NAMES[stage],
                    risk_level=risk_level,
                    opinion=opinion,
                    rule_ids=[item.rule_id for item in scoped],
                    hit_rule_ids=[item.rule_id for item in hits],
                    missing_rule_ids=[item.rule_id for item in missing],
                )
            )
        return stage_results

    def _rule_only_summary(self, record, rule_results, enterprise_check, risk_level):
        from card_audit.providers.llm import deterministic_summary

        return deterministic_summary(rule_results, risk_level)

    @staticmethod
    def _risk_level(results: list[RuleResult]) -> RiskLevel:
        hits = [result.risk_level for result in results if result.status == RuleStatus.HIT]
        if hits:
            return max(hits, key=RISK_ORDER.get)
        if any(result.status in {RuleStatus.NOT_EVALUATED, RuleStatus.ERROR} for result in results):
            return RiskLevel.UNKNOWN
        return RiskLevel.NONE

    def create_batch(self, request: BatchAuditRequest) -> BatchJob:
        now = datetime.now(UTC)
        job = BatchJob(
            job_id=str(uuid.uuid4()),
            status="PENDING",
            total=len(request.application_nos),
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
