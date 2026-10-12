from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Callable

from card_audit.associations import AssociationIndex, operators_for
from card_audit.models import (
    ApplicationRecord,
    AuditStage,
    BusinessType,
    EnterpriseCheck,
    EvidenceSubject,
    RiskLevel,
    RuleDefinition,
    RuleEvidenceTrace,
    RuleResult,
    RuleSet,
    RuleStageFinding,
    RuleStatus,
    OperatorRequestState,
)
from card_audit.normalization import (
    address,
    failed_status,
    mailing_address,
    person_key,
    phone,
    region,
)


@dataclass
class RuleContext:
    record: ApplicationRecord
    all_index: AssociationIndex
    _indexes: dict[int, AssociationIndex] = field(default_factory=dict)

    def index(self, window_days: int) -> AssociationIndex | None:
        """Return history ending at the current application time (no future leakage)."""
        if not self.record.application_time:
            return None
        if window_days not in self._indexes:
            start = self.record.application_time - timedelta(days=window_days)
            records = [
                item
                for item in self.all_index.records
                if item.business_type == self.record.business_type
                and item.application_time is not None
                and start <= item.application_time <= self.record.application_time
            ]
            self._indexes[window_days] = AssociationIndex.build(records)
        return self._indexes[window_days]


class RuleEngine:
    def __init__(self, config_path: Path) -> None:
        self.config_path = Path(config_path)
        self.rule_set = self._load_rule_set()
        self._executors: dict[str, Callable[..., RuleResult]] = {
            name.removeprefix("_rule_"): getattr(self, name)
            for name in dir(self)
            if name.startswith("_rule_")
        }

    def _load_rule_set(self) -> RuleSet:
        return RuleSet.model_validate(
            json.loads(self.config_path.read_text(encoding="utf-8"))
        )

    def run(
        self,
        record: ApplicationRecord,
        index: AssociationIndex,
        enterprise_check: EnterpriseCheck,
    ) -> list[RuleResult]:
        context = RuleContext(record, index)
        results: list[RuleResult] = []
        for definition in self.rule_set.rules:
            if (
                not definition.enabled
                or record.business_type not in definition.business_types
            ):
                continue
            executor = self._executors.get(definition.executor)
            if not executor:
                results.append(self._result(definition, RuleStatus.ERROR, "规则执行器不存在"))
                continue
            try:
                results.append(executor(definition, record, context, enterprise_check))
            except Exception as exc:
                results.append(
                    self._result(
                        definition, RuleStatus.ERROR, f"规则执行失败：{type(exc).__name__}"
                    )
                )
        return results

    def _result(
        self,
        definition: RuleDefinition,
        status: RuleStatus,
        summary: str,
        evidence: list[dict] | None = None,
        required_data: list[str] | None = None,
        source: str = "EXCEL",
        risk_level: RiskLevel | None = None,
        stage_findings: list[RuleStageFinding] | None = None,
        trace: list[RuleEvidenceTrace] | None = None,
    ) -> RuleResult:
        return RuleResult(
            rule_id=definition.id,
            rule_name=definition.name,
            status=status,
            risk_level=risk_level or definition.priority,
            summary=summary,
            evidence=evidence or [],
            trace=trace or [],
            required_data=required_data or [],
            source=source,
            rule_version=self.rule_set.version,
            stage_findings=stage_findings or [],
        )

    def _history(
        self, definition: RuleDefinition, context: RuleContext
    ) -> AssociationIndex | None:
        return context.index(int(definition.threshold.get("window_days", 30)))

    def _missing_time(self, definition: RuleDefinition) -> RuleResult:
        return self._result(
            definition,
            RuleStatus.NOT_EVALUATED,
            "缺少当前申请时间，无法限定历史分析窗口",
            required_data=["申请时间"],
        )

    @staticmethod
    def _record_trace(
        evidence_type: str,
        trigger: dict,
        current: ApplicationRecord,
        records: list[ApplicationRecord],
        role: str = "企业",
    ) -> RuleEvidenceTrace:
        subjects: list[EvidenceSubject] = []
        current_subject = None
        seen: set[str] = set()
        for item in records:
            if item.record_id in seen:
                continue
            seen.add(item.record_id)
            subject = EvidenceSubject(
                relation="CURRENT" if item.record_id == current.record_id else "HISTORY",
                role=role,
                name=item.company_name,
                application_no=item.application_no,
                company_name=item.company_name,
                unified_social_credit_code=item.unified_social_credit_code,
                application_time=item.application_time,
                source_sheet=item.source_sheet,
                source_row=item.source_row,
            )
            subjects.append(subject)
            if subject.relation == "CURRENT":
                current_subject = subject
        return RuleEvidenceTrace(
            evidence_type=evidence_type,
            trigger=trigger,
            current_subject=current_subject,
            related_subjects=subjects,
        )

    @staticmethod
    def _person_trace(
        evidence_type: str,
        trigger: dict,
        current: ApplicationRecord,
        occurrences: list[EvidenceSubject],
        roles: set[str] | None = None,
    ) -> RuleEvidenceTrace:
        subjects = []
        current_subject = None
        for item in occurrences:
            if roles and item.role not in roles:
                continue
            item.relation = "CURRENT" if item.application_no == current.application_no else "HISTORY"
            subjects.append(item)
            if item.relation == "CURRENT" and current_subject is None:
                current_subject = item
        return RuleEvidenceTrace(
            evidence_type=evidence_type,
            trigger=trigger,
            current_subject=current_subject,
            related_subjects=subjects,
        )

    def _count_rule(
        self,
        definition: RuleDefinition,
        values: set[str],
        threshold_name: str,
        noun: str,
        evidence_key: str,
    ) -> RuleResult:
        threshold = int(definition.threshold.get(threshold_name, 2))
        values = {value for value in values if value}
        if len(values) >= threshold:
            return self._result(
                definition,
                RuleStatus.HIT,
                f"关联{noun}{len(values)}个",
                [{evidence_key: sorted(values)}],
            )
        return self._result(definition, RuleStatus.NOT_HIT, f"未发现关联多个{noun}")

    def _rule_same_legal_person_multiple_companies(
        self, definition, record, context, enterprise
    ):
        index = self._history(definition, context)
        if index is None:
            return self._missing_time(definition)
        key = person_key(record.legal_person_id, record.legal_person_name)
        if not key:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "缺少法人身份信息",
                required_data=["法人姓名或证件号"],
            )
        records = index.records_by_legal.get(key, [])
        companies = {item.unified_social_credit_code or item.company_name for item in records}
        threshold = int(definition.threshold.get("company_count", 2))
        if len(companies) >= threshold:
            trace = self._person_trace(
                "LEGAL_PERSON_MULTIPLE_COMPANIES",
                {"person": index.person_label(key), "company_count": len(companies)},
                record,
                index.person_occurrences_for_key(key),
                {"法人"},
            )
            return self._result(
                definition,
                RuleStatus.HIT,
                f"同一法人近期关联{len(companies)}家企业",
                [{"companies": sorted(companies)}],
                trace=[trace],
            )
        return self._result(definition, RuleStatus.NOT_HIT, "未发现同一法人关联多家企业")

    def _rule_same_operator_multiple_companies(
        self, definition, record, context, enterprise
    ):
        index = self._history(definition, context)
        if index is None:
            return self._missing_time(definition)
        operators = operators_for(record)
        if not operators:
            if record.operator_request_state == OperatorRequestState.NONE:
                return self._result(definition, RuleStatus.NOT_APPLICABLE, "本申请未申请操作员卡")
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "申请了操作员卡但缺少操作员身份信息",
                required_data=["操作员姓名或证件号"],
            )
        findings = []
        evidence = []
        for operator in operators:
            key = person_key(operator.person_id, operator.name)
            if not key:
                findings.append(RuleStageFinding(
                    stage=AuditStage.OPERATOR,
                    subject_role=f"操作员{operator.sequence}",
                    subject_ref=f"operator:{operator.sequence}",
                    status=RuleStatus.NOT_EVALUATED,
                    risk_level=definition.priority,
                    summary="缺少操作员身份信息",
                    required_data=["操作员姓名或证件号"],
                ))
                continue
            companies: dict[str, dict] = {}
            for item in index.records_by_operator.get(key, []):
                company_key = item.unified_social_credit_code or item.company_name
                company = companies.setdefault(company_key, {
                    "company_name": item.company_name,
                    "credit_code": item.unified_social_credit_code,
                    "application_nos": [],
                })
                company["application_nos"].append(item.application_no)
            if len(companies) >= int(definition.threshold.get("company_count", 2)):
                details = sorted(
                    ({**value, "application_nos": sorted(set(value["application_nos"]))} for value in companies.values()),
                    key=lambda item: (item["company_name"], item["credit_code"]),
                )
                evidence.append({
                    "operator": operator.name,
                    "company_count": len(companies),
                    "associated_companies": details,
                })
                trace = self._person_trace(
                    "OPERATOR_MULTIPLE_COMPANIES",
                    {"person": operator.name, "company_count": len(companies)},
                    record,
                    index.person_occurrences_for_key(key),
                    {"操作员"},
                )
                findings.append(RuleStageFinding(
                    stage=AuditStage.OPERATOR,
                    subject_role=f"操作员{operator.sequence}",
                    subject_ref=f"operator:{operator.sequence}",
                    status=RuleStatus.HIT,
                    risk_level=definition.priority,
                    summary=f"同一操作员在{len(companies)}家企业的近期申请中出现",
                    trace=[trace],
                ))
            else:
                findings.append(RuleStageFinding(
                    stage=AuditStage.OPERATOR,
                    subject_role=f"操作员{operator.sequence}",
                    subject_ref=f"operator:{operator.sequence}",
                    status=RuleStatus.NOT_HIT,
                    risk_level=definition.priority,
                    summary="未发现同一操作员关联多家企业",
                ))
        status = self._combine_stage_findings(findings)
        return self._result(
            definition,
            status,
            "发现操作员关联多家企业" if status == RuleStatus.HIT else "已完成操作员关联企业审核",
            evidence,
            stage_findings=findings,
        )

    def _rule_legal_operator_cross_roles(self, definition, record, context, enterprise):
        index = self._history(definition, context)
        if index is None:
            return self._missing_time(definition)
        operators = operators_for(record)
        if not operators:
            if record.operator_request_state == OperatorRequestState.NONE:
                return self._result(
                    definition,
                    RuleStatus.NOT_APPLICABLE,
                    "本申请未申请操作员卡",
                )
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "申请了操作员卡但缺少操作员身份信息",
                required_data=["操作员姓名或证件号"],
            )
        findings = []
        traces = []
        keys = {person_key(record.legal_person_id, record.legal_person_name)} - {""}
        keys.update(
            person_key(operator.person_id, operator.name)
            for operator in operators
            if person_key(operator.person_id, operator.name)
        )
        for key in keys:
            roles = index.roles_by_person.get(key, set())
            companies = index.companies_by_person.get(key, set())
            if "法人" in roles and "操作员" in roles and len(companies) >= 2:
                findings.append(
                    {
                        "person": index.person_label(key),
                        "roles": sorted(roles),
                        "companies": sorted(companies),
                    }
                )
                traces.append(
                    self._person_trace(
                        "PERSON_CROSS_ROLES",
                        {"person": index.person_label(key), "roles": sorted(roles)},
                        record,
                        index.person_occurrences_for_key(key),
                        {"法人", "操作员"},
                    )
                )
        if findings:
            return self._result(
                definition,
                RuleStatus.HIT,
                "发现法人和操作员跨企业角色交叉",
                findings,
                trace=traces,
            )
        return self._result(definition, RuleStatus.NOT_HIT, "未发现跨企业角色交叉")

    def _rule_same_operator_different_legal_people(
        self, definition, record, context, enterprise
    ):
        index = self._history(definition, context)
        if index is None:
            return self._missing_time(definition)
        operators = operators_for(record)
        if not operators:
            if record.operator_request_state == OperatorRequestState.NONE:
                return self._result(definition, RuleStatus.NOT_APPLICABLE, "本申请未申请操作员卡")
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "申请了操作员卡但缺少操作员身份信息",
                required_data=["操作员姓名或证件号"],
            )
        findings = []
        evidence = []
        for operator in operators:
            key = person_key(operator.person_id, operator.name)
            if not key:
                findings.append(RuleStageFinding(
                    stage=AuditStage.OPERATOR,
                    subject_role=f"操作员{operator.sequence}",
                    subject_ref=f"operator:{operator.sequence}",
                    status=RuleStatus.NOT_EVALUATED,
                    risk_level=definition.priority,
                    summary="缺少操作员身份信息",
                ))
                continue
            legal_people = index.legal_people_by_operator.get(key, set())
            if len(legal_people) >= int(definition.threshold.get("legal_person_count", 2)):
                evidence.append({
                    "operator": operator.name,
                    "legal_person_count": len(legal_people),
                    "companies": sorted(index.companies_by_operator.get(key, set())),
                })
                related_legal_people = []
                for related_record in index.records_by_operator.get(key, []):
                    related_legal_people.append(
                        EvidenceSubject(
                            relation="CURRENT" if related_record.record_id == record.record_id else "HISTORY",
                            role="法人",
                            name=related_record.legal_person_name,
                            person_id=related_record.legal_person_id,
                            phone=phone(related_record.legal_person_phone),
                            application_no=related_record.application_no,
                            company_name=related_record.company_name,
                            unified_social_credit_code=related_record.unified_social_credit_code,
                            application_time=related_record.application_time,
                            source_sheet=related_record.source_sheet,
                            source_row=related_record.source_row,
                        )
                    )
                trace = RuleEvidenceTrace(
                    evidence_type="OPERATOR_DIFFERENT_LEGAL_PEOPLE",
                    trigger={"person": operator.name, "legal_person_count": len(legal_people)},
                    related_subjects=related_legal_people,
                )
                findings.append(RuleStageFinding(
                    stage=AuditStage.OPERATOR,
                    subject_role=f"操作员{operator.sequence}",
                    subject_ref=f"operator:{operator.sequence}",
                    status=RuleStatus.HIT,
                    risk_level=definition.priority,
                    summary=f"同一操作员关联{len(legal_people)}名法人",
                    trace=[trace],
                ))
            else:
                findings.append(RuleStageFinding(
                    stage=AuditStage.OPERATOR,
                    subject_role=f"操作员{operator.sequence}",
                    subject_ref=f"operator:{operator.sequence}",
                    status=RuleStatus.NOT_HIT,
                    risk_level=definition.priority,
                    summary="未发现操作员对应多个法人",
                ))
        status = self._combine_stage_findings(findings)
        return self._result(definition, status, "发现操作员对应多个法人" if status == RuleStatus.HIT else "已完成操作员与法人的关联审核", evidence, stage_findings=findings)

    def _mailing(self, record: ApplicationRecord) -> str:
        return mailing_address(
            record.mailing_info,
            (
                record.agent_name,
                record.legal_person_name,
                *(operator.name for operator in operators_for(record)),
            ),
        )

    def _rule_same_mailing_address(self, definition, record, context, enterprise):
        if not record.mailing_info.strip():
            return self._result(definition, RuleStatus.NOT_HIT, "邮寄地址为空，按正常情形不触发本规则")
        index = self._history(definition, context)
        if index is None:
            return self._missing_time(definition)
        normalized = self._mailing(record)
        if not normalized:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "邮寄信息中未识别出有效地址",
                required_data=["可识别的邮寄地址"],
            )
        records = index.records_by_mailing_address.get(normalized, [])
        companies = {item.unified_social_credit_code or item.company_name for item in records}
        threshold = int(definition.threshold.get("company_count", 2))
        if len(companies) >= threshold:
            trace = self._record_trace(
                "MAILING_ADDRESS_REUSED",
                {"address": normalized, "company_count": len(companies)},
                record,
                records,
            )
            return self._result(
                definition,
                RuleStatus.HIT,
                f"同一邮寄地址关联{len(companies)}家企业",
                [{"companies": sorted(companies), "address": normalized}],
                trace=[trace],
            )
        return self._result(definition, RuleStatus.NOT_HIT, "未发现同一邮寄地址关联多家企业")

    def _rule_same_period_same_region(self, definition, record, context, enterprise):
        index = self._history(definition, context)
        if index is None:
            return self._missing_time(definition)
        if not record.company_address:
            return self._result(
                definition, RuleStatus.NOT_EVALUATED, "缺少企业地址", required_data=["企业地址"]
            )
        current_region = region(record.company_address)
        window = timedelta(minutes=int(definition.threshold.get("window_minutes", 60)))
        nearby = [
            item
            for item in index.records_by_region.get(current_region, [])
            if item.application_time
            and record.application_time
            and timedelta(0)
            <= record.application_time - item.application_time
            <= window
        ]
        companies = {
            item.unified_social_credit_code or item.company_name for item in nearby
        }
        if len(companies) >= int(definition.threshold.get("company_count", 2)):
            trace = self._record_trace(
                "SAME_REGION_TIME_WINDOW",
                {
                    "region": current_region,
                    "window_minutes": int(window.total_seconds() / 60),
                    "company_count": len(companies),
                },
                record,
                nearby,
            )
            return self._result(
                definition,
                RuleStatus.HIT,
                f"{current_region}在{int(window.total_seconds() / 60)}分钟内有{len(companies)}家企业办理",
                [
                    {
                        "region": current_region,
                        "companies": sorted(companies),
                        "application_nos": sorted(
                            {item.application_no for item in nearby}
                        ),
                    }
                ],
                trace=[trace],
            )
        return self._result(definition, RuleStatus.NOT_HIT, "未发现同区域同时段集中办理")

    @staticmethod
    def _combine_stage_findings(findings: list[RuleStageFinding]) -> RuleStatus:
        if not findings or all(item.status == RuleStatus.NOT_APPLICABLE for item in findings):
            return RuleStatus.NOT_APPLICABLE
        if any(item.status == RuleStatus.HIT for item in findings):
            return RuleStatus.HIT
        if any(
            item.status in {RuleStatus.NOT_EVALUATED, RuleStatus.ERROR}
            for item in findings
        ):
            return RuleStatus.NOT_EVALUATED
        return RuleStatus.NOT_HIT

    def _rule_same_person_multiple_phones(
        self, definition, record, context, enterprise
    ):
        index = self._history(definition, context)
        if index is None:
            findings = [
                RuleStageFinding(
                    stage=stage,
                    subject_role=role,
                    status=RuleStatus.NOT_EVALUATED,
                    risk_level=definition.priority,
                    summary="缺少当前申请时间，无法限定历史分析窗口",
                    required_data=["申请时间"],
                )
                for role, stage in (
                    ("经办人", AuditStage.AGENT),
                    ("法人", AuditStage.COMPANY),
                    ("操作员", AuditStage.OPERATOR),
                )
            ]
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "缺少当前申请时间，无法限定历史分析窗口",
                required_data=["申请时间"],
                stage_findings=findings,
            )
        threshold = int(definition.threshold.get("phone_count", 2))
        findings: list[RuleStageFinding] = []
        role_values = [
            ("经办人", AuditStage.AGENT, person_key(record.agent_id, record.agent_name), "agent"),
            ("法人", AuditStage.COMPANY, person_key(record.legal_person_id, record.legal_person_name), "legal"),
        ]
        operators = operators_for(record)
        if operators:
            role_values.extend(
                (f"操作员{operator.sequence}", AuditStage.OPERATOR, person_key(operator.person_id, operator.name), f"operator:{operator.sequence}")
                for operator in operators
            )
        elif record.operator_request_state != OperatorRequestState.NONE:
            role_values.append(("操作员", AuditStage.OPERATOR, "", "operator"))
        for role, stage, key, subject_ref in role_values:
            if not key:
                findings.append(
                    RuleStageFinding(
                        stage=stage,
                        subject_role=role,
                        subject_ref=subject_ref,
                        status=RuleStatus.NOT_EVALUATED,
                        risk_level=definition.priority,
                        summary=f"缺少{role}身份信息",
                        required_data=[f"{role}姓名或证件号"],
                    )
                )
                continue
            numbers = index.phones_by_person.get(key, set())
            hit = len(numbers) >= threshold
            trace = (
                self._person_trace(
                    "PERSON_MULTIPLE_PHONES",
                    {"person": index.person_label(key), "phones": sorted(numbers)},
                    record,
                    index.person_occurrences_for_key(key),
                )
                if hit
                else None
            )
            findings.append(
                RuleStageFinding(
                    stage=stage,
                    subject_role=role,
                    status=RuleStatus.HIT if hit else RuleStatus.NOT_HIT,
                    risk_level=definition.priority,
                    summary=f"{role}{'使用多个号码' if hit else '未发现使用多个号码'}",
                    evidence=[
                        {"person": index.person_label(key), "phones": sorted(numbers)}
                    ]
                    if hit
                    else [],
                    trace=[trace] if trace else [],
                )
            )
        status = self._combine_stage_findings(findings)
        return self._result(
            definition,
            status,
            "发现同一人员使用多个号码" if status == RuleStatus.HIT else "三类人员号码关系已完成审核",
            [item for finding in findings for item in finding.evidence],
            stage_findings=findings,
        )

    def _rule_same_phone_multiple_people(self, definition, record, context, enterprise):
        index = self._history(definition, context)
        if index is None:
            findings = [
                RuleStageFinding(
                    stage=stage,
                    subject_role=role,
                    status=RuleStatus.NOT_EVALUATED,
                    risk_level=definition.priority,
                    summary="缺少当前申请时间，无法限定历史分析窗口",
                    required_data=["申请时间"],
                )
                for role, stage in (
                    ("经办人", AuditStage.AGENT),
                    ("操作员", AuditStage.OPERATOR),
                )
            ]
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "缺少当前申请时间，无法限定历史分析窗口",
                required_data=["申请时间"],
                stage_findings=findings,
            )
        threshold = int(definition.threshold.get("person_count", 2))
        findings: list[RuleStageFinding] = []
        role_values = [
            (
                "经办人",
                AuditStage.AGENT,
                phone(record.agent_phone),
                "agent",
                record.agent_name,
                record.agent_id,
            )
        ]
        operators = operators_for(record)
        if operators:
            role_values.extend(
                (
                    f"操作员{operator.sequence}",
                    AuditStage.OPERATOR,
                    phone(operator.phone),
                    f"operator:{operator.sequence}",
                    operator.name,
                    operator.person_id,
                )
                for operator in operators
            )
        elif record.operator_request_state != OperatorRequestState.NONE:
            role_values.append(("操作员", AuditStage.OPERATOR, "", "operator", "", ""))
        for role, stage, number, subject_ref, subject_name, subject_id in role_values:
            if not number:
                findings.append(
                    RuleStageFinding(
                        stage=stage,
                        subject_role=role,
                        subject_ref=subject_ref,
                        status=RuleStatus.NOT_EVALUATED,
                        risk_level=definition.priority,
                        summary=f"缺少{role}电话号码",
                        required_data=[f"{role}电话号码"],
                    )
                )
                continue
            people = index.people_by_phone.get(number, set())
            hit = len(people) >= threshold
            trace = (
                self._phone_trace(
                    index,
                    record,
                    number,
                    role,
                    subject_name,
                    subject_id,
                )
                if hit
                else None
            )
            evidence = [trace.model_dump(mode="json")] if trace else []
            findings.append(
                RuleStageFinding(
                    stage=stage,
                    subject_role=role,
                    status=RuleStatus.HIT if hit else RuleStatus.NOT_HIT,
                    risk_level=definition.priority,
                    summary=f"{role}号码{'对应多个人员' if hit else '未发现对应多个人员'}",
                    evidence=evidence,
                    trace=[trace] if trace else [],
                )
            )
        status = self._combine_stage_findings(findings)
        return self._result(
            definition,
            status,
            "发现同一号码对应多个人员" if status == RuleStatus.HIT else "经办人和操作员号码关系已完成审核",
            [item for finding in findings for item in finding.evidence],
            stage_findings=findings,
        )

    @staticmethod
    def _phone_trace(
        index: AssociationIndex,
        record: ApplicationRecord,
        number: str,
        role: str,
        subject_name: str,
        subject_id: str,
    ) -> RuleEvidenceTrace:
        base_role = "操作员" if role.startswith("操作员") else role
        occurrences = index.person_occurrences_for_phone(number)
        current_subject = None
        for item in occurrences:
            is_current = (
                item.application_no == record.application_no
                and item.role == base_role
                and (not subject_id or item.person_id == subject_id)
                and (not subject_name or item.name == subject_name)
            )
            item.relation = "CURRENT" if is_current else "HISTORY"
            if is_current and current_subject is None:
                current_subject = item
        return RuleEvidenceTrace(
            evidence_type="PHONE_REUSED_BY_MULTIPLE_PEOPLE",
            trigger={"phone": number},
            current_subject=current_subject,
            related_subjects=occurrences,
        )

    def _rule_quick_registration_and_cancellation(
        self, definition, record, context, enterprise
    ):
        cancellation_time = record.cancellation_time or record.application_time
        if not record.unified_social_credit_code:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "缺少统一社会信用代码，无法关联表A制卡记录",
                required_data=["统一社会信用代码"],
                source="BUSINESS_DATABASE",
            )
        if not cancellation_time:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "缺少注销卡时间",
                required_data=["注销卡时间"],
                source="BUSINESS_DATABASE",
            )
        candidates = [
            item
            for item in context.all_index.records
            if item.business_type == BusinessType.NEW
            and item.unified_social_credit_code == record.unified_social_credit_code
            and item.application_time is not None
            and item.application_time <= cancellation_time
        ]
        if not candidates:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "表A中未找到该统一社会信用代码对应的制卡记录",
                required_data=["表A申请制卡时间"],
                source="BUSINESS_DATABASE",
            )
        new_record = max(candidates, key=lambda item: item.application_time)
        days = (cancellation_time - new_record.application_time).days
        threshold = int(definition.threshold.get("cancellation_days", 180))
        hit = 0 <= days <= threshold
        trace = self._record_trace(
            "NEW_TO_CANCELLATION",
            {"days_between": days, "threshold_days": threshold},
            record,
            [new_record, record],
            role="业务申请",
        )
        return self._result(
            definition,
            RuleStatus.HIT if hit else RuleStatus.NOT_HIT,
            (
                f"制卡后{days}天申请注销，短于或等于{threshold}天"
                if hit
                else f"制卡后{days}天申请注销，未达到短期注销条件"
            ),
            [
                {
                    "credit_code": record.unified_social_credit_code,
                    "new_application_no": new_record.application_no,
                    "new_application_time": new_record.application_time.isoformat(),
                    "cancellation_time": cancellation_time.isoformat(),
                    "days_between": days,
                    "threshold_days": threshold,
                }
            ],
            source="BUSINESS_DATABASE",
            trace=[trace] if hit else [],
        )

    def _rule_company_cancellation_status(
        self, definition, record, context, enterprise
    ):
        if not enterprise.available:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "企查查企业状态数据不可用",
                required_data=["企查查企业工商状态"],
                source="ENTERPRISE_API",
            )
        company_status = enterprise.company_status.strip()
        if not company_status:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "企查查未返回企业工商状态",
                required_data=["企业工商状态"],
                source="ENTERPRISE_API",
            )
        is_cancelled = "注销" in company_status and "未注销" not in company_status
        return self._result(
            definition,
            RuleStatus.NOT_HIT if is_cancelled else RuleStatus.HIT,
            (
                f"企查查企业状态为“{company_status}”，与公司注销相符"
                if is_cancelled
                else f"企查查企业状态为“{company_status}”，未核验到公司已注销"
            ),
            [{"company_status": company_status}],
            source="ENTERPRISE_API",
        )

    def _rule_same_business_address(self, definition, record, context, enterprise):
        index = self._history(definition, context)
        if index is None:
            return self._missing_time(definition)
        normalized = address(record.company_address)
        if not normalized:
            return self._result(
                definition, RuleStatus.NOT_EVALUATED, "缺少企业经营地址", required_data=["企业地址"]
            )
        records = index.records_by_business_address.get(normalized, [])
        companies = {item.unified_social_credit_code or item.company_name for item in records}
        threshold = int(definition.threshold.get("company_count", 2))
        if len(companies) >= threshold:
            trace = self._record_trace(
                "BUSINESS_ADDRESS_REUSED",
                {"address": normalized, "company_count": len(companies)},
                record,
                records,
            )
            return self._result(
                definition,
                RuleStatus.HIT,
                f"同一经营地址关联{len(companies)}家企业",
                [{"companies": sorted(companies), "address": normalized}],
                trace=[trace],
            )
        return self._result(definition, RuleStatus.NOT_HIT, "未发现同一经营地址关联多家企业")

    def _rule_new_company_short_term_application(
        self, definition, record, context, enterprise
    ):
        established_at = record.established_at or enterprise.established_at
        if not established_at:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "缺少企业成立日期",
                required_data=["企业成立日期"],
                source="EXCEL_OR_ENTERPRISE_API",
            )
        if not record.application_time:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "缺少申请时间",
                required_data=["申请时间"],
                source="EXCEL_OR_ENTERPRISE_API",
            )
        days = (record.application_time.date() - established_at.date()).days
        threshold = int(definition.threshold.get("establishment_days", 10))
        if days < 0:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "企业成立日期晚于申请日期",
                evidence=[{"days_since_establishment": days}],
                source="EXCEL_OR_ENTERPRISE_API",
            )
        return self._result(
            definition,
            RuleStatus.HIT if days <= threshold else RuleStatus.NOT_HIT,
            f"企业成立后{days}天申请制卡" + ("，达到预警条件" if days <= threshold else "，未达到预警条件"),
            [{"days_since_establishment": days, "threshold_days": threshold}],
            source="EXCEL_OR_ENTERPRISE_API",
        )

    def _rule_business_mailing_address_mismatch(
        self, definition, record, context, enterprise
    ):
        if not record.mailing_info.strip():
            return self._result(definition, RuleStatus.NOT_HIT, "邮寄地址为空，按正常情形不触发本规则")
        business = address(record.company_address)
        mailing = self._mailing(record)
        if not business:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "缺少企业经营地址",
                required_data=["企业经营地址"],
            )
        if not mailing:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                "邮寄信息中未识别出有效地址",
                required_data=["可识别的邮寄地址"],
            )
        if business != mailing:
            same_region = region(record.company_address) == region(record.mailing_info)
            level = RiskLevel.LOW if same_region else definition.priority
            return self._result(
                definition,
                RuleStatus.HIT,
                "经营地址与邮寄地址不一致",
                [
                    {
                        "business_address": record.company_address,
                        "mailing_info": record.mailing_info,
                        "same_region": same_region,
                    }
                ],
                risk_level=level,
            )
        return self._result(definition, RuleStatus.NOT_HIT, "经营地址与邮寄地址一致")

    def _status_rule(self, definition, value: str, label: str) -> RuleResult:
        state = failed_status(value)
        if state is None:
            return self._result(
                definition,
                RuleStatus.NOT_EVALUATED,
                f"缺少{label}结果",
                required_data=[label],
                source="MATERIAL_CHECK",
            )
        return self._result(
            definition,
            RuleStatus.HIT if state else RuleStatus.NOT_HIT,
            f"{label}{'未通过' if state else '通过'}",
            [{"raw_status": value}],
            source="MATERIAL_CHECK",
        )

    def _rule_government_check_failed(self, definition, record, context, enterprise):
        return self._status_rule(definition, record.government_check_status, "政务平台核验")

    def _rule_face_check_failed(self, definition, record, context, enterprise):
        return self._status_rule(definition, record.face_check_status, "人脸识别核验")

    def _rule_seal_check_failed(self, definition, record, context, enterprise):
        return self._status_rule(definition, record.seal_check_status, "企业公章核验")

    def _rule_signature_check_failed(self, definition, record, context, enterprise):
        return self._status_rule(definition, record.signature_check_status, "字迹签名核验")
