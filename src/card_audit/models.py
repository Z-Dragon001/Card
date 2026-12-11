from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class RiskLevel(StrEnum):
    HIGH = "HIGH"
    MEDIUM_HIGH = "MEDIUM_HIGH"
    LOW = "LOW"
    NONE = "NONE"
    UNKNOWN = "UNKNOWN"


class RuleStatus(StrEnum):
    HIT = "HIT"
    NOT_HIT = "NOT_HIT"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    NOT_EVALUATED = "NOT_EVALUATED"
    ERROR = "ERROR"


class AuditStage(StrEnum):
    AGENT = "AGENT"
    COMPANY = "COMPANY"
    OPERATOR = "OPERATOR"


class BusinessType(StrEnum):
    NEW = "NEW"
    REPLACE = "REPLACE"
    CANCEL = "CANCEL"
    CHANGE = "CHANGE"


class RequestedCardType(StrEnum):
    LEGAL = "LEGAL"
    OPERATOR = "OPERATOR"


class OperatorRequestState(StrEnum):
    NONE = "NONE"
    REQUESTED = "REQUESTED"
    UNKNOWN = "UNKNOWN"


class OperatorListCompleteness(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"


class OperatorApplicant(BaseModel):
    sequence: int
    name: str = ""
    person_id: str = ""
    phone: str = ""
    card_no: str = ""
    document_type: str = ""
    raw_data: dict[str, Any] = Field(default_factory=dict)
    source_sheet: str = ""
    source_row: int | None = None


class ApplicationRecord(BaseModel):
    record_id: str
    application_no: str
    business_type: BusinessType = BusinessType.NEW
    unified_social_credit_code: str = ""
    company_name: str = ""
    application_type: str = ""
    card_type: str = ""
    data_source: str = ""
    application_status: str = ""
    application_time: datetime | None = None
    cancellation_time: datetime | None = None
    established_at: datetime | None = None
    issuing_agency: str = ""
    legal_card_no: str = ""
    operator_card_no: str = ""
    agent_name: str = ""
    agent_id: str = ""
    agent_phone: str = ""
    company_address: str = ""
    company_address_region: str = ""
    source_file: str = ""
    legal_person_name: str = ""
    legal_person_id: str = ""
    legal_person_phone: str = ""
    operator_name: str = ""
    operator_id: str = ""
    operator_phone: str = ""
    requested_card_types: list[RequestedCardType] = Field(default_factory=list)
    operator_request_state: OperatorRequestState = OperatorRequestState.UNKNOWN
    operator_list_completeness: OperatorListCompleteness = OperatorListCompleteness.UNKNOWN
    operators: list[OperatorApplicant] = Field(default_factory=list)
    mailing_info: str = ""
    government_check_status: str = ""
    face_check_status: str = ""
    seal_check_status: str = ""
    signature_check_status: str = ""
    source_row: int
    source_sheet: str = ""
    source_version: str
    raw_data: dict[str, Any] = Field(default_factory=dict)
    data_warnings: list[str] = Field(default_factory=list)
    sync_metadata: dict[str, Any] = Field(default_factory=dict)


class DataSourceInfo(BaseModel):
    available: bool
    path: str
    source_version: str = ""
    modified_at: datetime | None = None
    record_count: int = 0
    duplicate_application_nos: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    business_type: BusinessType | None = None


class RuleModelAnalysis(BaseModel):
    explanation: str
    risk_points: list[str] = Field(default_factory=list)
    suggested_actions: list[str] = Field(default_factory=list)
    generated_by: str = "rules"


class EvidenceSubject(BaseModel):
    """A traceable person occurrence linked to an application record."""

    relation: str = "HISTORY"
    role: str = ""
    name: str = ""
    person_id: str = ""
    phone: str = ""
    application_no: str = ""
    company_name: str = ""
    unified_social_credit_code: str = ""
    application_time: datetime | None = None
    source_sheet: str = ""
    source_row: int | None = None


class RuleEvidenceTrace(BaseModel):
    """Structured evidence for a rule hit, suitable for UI rendering."""

    evidence_type: str
    trigger: dict[str, Any] = Field(default_factory=dict)
    current_subject: EvidenceSubject | None = None
    related_subjects: list[EvidenceSubject] = Field(default_factory=list)


class RuleStageFinding(BaseModel):
    stage: AuditStage
    subject_role: str
    status: RuleStatus
    risk_level: RiskLevel
    summary: str
    subject_ref: str = ""
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    trace: list[RuleEvidenceTrace] = Field(default_factory=list)
    required_data: list[str] = Field(default_factory=list)
    model_analysis: RuleModelAnalysis | None = None


class RuleResult(BaseModel):
    rule_id: str
    rule_name: str
    status: RuleStatus
    risk_level: RiskLevel
    summary: str
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    trace: list[RuleEvidenceTrace] = Field(default_factory=list)
    required_data: list[str] = Field(default_factory=list)
    source: str = "EXCEL"
    rule_version: str = "1.0.0"
    stage_findings: list[RuleStageFinding] = Field(default_factory=list)
    model_analysis: RuleModelAnalysis | None = None


class EnterpriseCheck(BaseModel):
    available: bool = False
    provider: str = "disabled"
    company_status: str = ""
    established_at: datetime | None = None
    cancelled_at: datetime | None = None
    legal_person_company_count: int | None = None
    repeated_registration_count: int | None = None
    raw: dict[str, Any] = Field(default_factory=dict)
    message: str = "企业信息接口未启用"


class AuditSummary(BaseModel):
    risk_summary: str
    key_findings: list[str] = Field(default_factory=list)
    missing_checks: list[str] = Field(default_factory=list)
    suggested_actions: list[str] = Field(default_factory=list)
    proposed_level: RiskLevel
    generated_by: str = "rules"


class AuditStageResult(BaseModel):
    stage: AuditStage
    stage_name: str
    risk_level: RiskLevel
    opinion: str
    applicable: bool = True
    applicability_reason: str = ""
    is_demo: bool = False
    rule_ids: list[str] = Field(default_factory=list)
    hit_rule_ids: list[str] = Field(default_factory=list)
    missing_rule_ids: list[str] = Field(default_factory=list)
    rule_results: list["AuditStageRuleResult"] = Field(default_factory=list)
    operator_results: list["OperatorAuditResult"] = Field(default_factory=list)


class OperatorAuditResult(BaseModel):
    sequence: int
    name: str = ""
    person_id: str = ""
    risk_level: RiskLevel
    opinion: str
    rule_results: list["AuditStageRuleResult"] = Field(default_factory=list)


class AuditStageRuleResult(BaseModel):
    rule_id: str
    rule_name: str
    status: RuleStatus
    risk_level: RiskLevel
    summary: str
    subject_role: str = ""
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    trace: list[RuleEvidenceTrace] = Field(default_factory=list)
    subject_ref: str = ""
    model_analysis: RuleModelAnalysis | None = None


class AuditResult(BaseModel):
    integration_versions: dict[str, Any] = Field(default_factory=dict)
    audit_id: str
    application_no: str
    business_type: BusinessType = BusinessType.NEW
    company_name: str = ""
    unified_social_credit_code: str = ""
    application_time: datetime | None = None
    application_status: str = ""
    record_id: str
    source_version: str
    source_row: int
    source_sheet: str = ""
    requested_card_types: list[RequestedCardType] = Field(default_factory=list)
    operator_request_state: OperatorRequestState = OperatorRequestState.UNKNOWN
    operator_list_completeness: OperatorListCompleteness = OperatorListCompleteness.UNKNOWN
    operators: list[OperatorApplicant] = Field(default_factory=list)
    risk_level: RiskLevel
    rule_results: list[RuleResult]
    enterprise_check: EnterpriseCheck
    summary: AuditSummary
    stage_results: list[AuditStageResult] = Field(default_factory=list)
    audit_scope: str = "full"
    created_at: datetime
    rule_set_version: str
    origin: str = "SINGLE"
    job_id: str = ""
    audit_count: int = 1
    origin_sequence: int = 1
    execution_status: str = "COMPLETED"
    application_fingerprint: str = ""
    reference_version: str = ""
    sync_context: dict[str, Any] = Field(default_factory=dict)
    application_snapshot: dict[str, Any] = Field(default_factory=dict)
    computed_risk_level: RiskLevel | None = None
    human_review: dict[str, Any] = Field(default_factory=dict)
    verification_status: str = "COMPLETE"
    risk_counts: dict[str, int] = Field(default_factory=dict)
    policy_snapshot_id: str = ""
    generation_human_review: dict[str, Any] = Field(default_factory=dict)
    freshness: dict[str, Any] = Field(default_factory=dict)


class SingleAuditRequest(BaseModel):
    application_no: str
    business_type: BusinessType = BusinessType.NEW
    include_enterprise_check: bool = True
    include_llm_summary: bool = True


class BatchAuditRequest(BaseModel):
    application_nos: list[str] = Field(default_factory=list)
    business_type: BusinessType = BusinessType.NEW
    include_enterprise_check: bool = True
    include_llm_summary: bool = True
    application_status: str = ""
    date_from: date | None = None
    date_to: date | None = None
    query: str = ""


class BatchJob(BaseModel):
    integration_versions: dict[str, Any] = Field(default_factory=dict)
    job_id: str
    status: str
    total: int
    business_type: BusinessType = BusinessType.NEW
    completed: int = 0
    failed: int = 0
    high_risk: int = 0
    created_at: datetime
    updated_at: datetime
    audit_ids: list[str] = Field(default_factory=list)
    errors: list[dict[str, str]] = Field(default_factory=list)
    filters: dict[str, Any] = Field(default_factory=dict)
    application_nos: list[str] = Field(default_factory=list)
    policy_snapshot: dict[str, Any] = Field(default_factory=dict)
    # Resumable bulk runs. Old stored jobs lack these fields and load with the defaults (nothing to resume).
    include_enterprise_check: bool = False
    include_llm_summary: bool = False
    pending_nos: list[str] = Field(default_factory=list)       # not started yet
    unverified_nos: list[str] = Field(default_factory=list)    # audited, but Qichacha could not answer (account problem): redo on resume
    pause_reason: str = ""                                      # quota / not_purchased / permission / rate_limited / not_configured
    pause_message: str = ""
    resume_count: int = 0

    @property
    def resumable(self) -> bool:
        return self.status in {'PAUSED_ACCOUNT', 'INTERRUPTED'} and bool(self.pending_nos or self.unverified_nos)


class HumanDecisionRequest(BaseModel):
    decision: str
    comment: str = ""
    reviewer: str = "海关审核人员"


class HumanDecision(BaseModel):
    audit_id: str
    decision: str
    comment: str
    reviewer: str
    created_at: datetime


class RuleDefinition(BaseModel):
    id: str
    name: str
    priority: RiskLevel
    enabled: bool = True
    executor: str
    description: str = ""
    required_fields: list[str] = Field(default_factory=list)
    threshold: dict[str, Any] = Field(default_factory=dict)
    stage: AuditStage = AuditStage.COMPANY
    order: int = 0
    implemented: bool = True
    fixed_risk: bool = False
    business_types: list[BusinessType] = Field(
        default_factory=lambda: [BusinessType.NEW, BusinessType.CANCEL]
    )


class RuleSet(BaseModel):
    version: str
    rules: list[RuleDefinition]
