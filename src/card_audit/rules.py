from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Callable

from card_audit.associations import AssociationIndex
from card_audit.models import (
    ApplicationRecord,
    EnterpriseCheck,
    RiskLevel,
    RuleDefinition,
    RuleResult,
    RuleSet,
    RuleStatus,
)
from card_audit.normalization import address, failed_status, person_key, phone, region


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
        payload = json.loads(self.config_path.read_text(encoding="utf-8"))
        return RuleSet.model_validate(payload)

    def run(
        self,
        record: ApplicationRecord,
        index: AssociationIndex,
        enterprise_check: EnterpriseCheck,
    ) -> list[RuleResult]:
        results: list[RuleResult] = []
        for definition in self.rule_set.rules:
            if not definition.enabled:
                continue
            executor = self._executors.get(definition.executor)
            if not executor:
                results.append(
                    self._result(
                        definition,
                        RuleStatus.ERROR,
                        "规则执行器不存在",
                        required_data=[definition.executor],
                    )
                )
                continue
            try:
                results.append(executor(definition, record, index, enterprise_check))
            except Exception as exc:  # defensive isolation: one rule must not stop the audit
                results.append(
                    self._result(
                        definition,
                        RuleStatus.ERROR,
                        f"规则执行失败：{type(exc).__name__}",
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
    ) -> RuleResult:
        return RuleResult(
            rule_id=definition.id,
            rule_name=definition.name,
            status=status,
            risk_level=definition.priority,
            summary=summary,
            evidence=evidence or [],
            required_data=required_data or [],
            source=source,
            rule_version=self.rule_set.version,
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
        sorted_values = sorted(value for value in values if value)
        if len(sorted_values) >= threshold:
            return self._result(
                definition,
                RuleStatus.HIT,
                f"关联{noun}{len(sorted_values)}个",
                [{evidence_key: sorted_values}],
            )
        return self._result(definition, RuleStatus.NOT_HIT, f"未发现关联多个{noun}")

    def _rule_same_legal_person_multiple_companies(self, definition, record, index, enterprise):
        key = person_key(record.legal_person_id, record.legal_person_name)
        if not key:
            return self._result(definition, RuleStatus.NOT_EVALUATED, "缺少法人身份信息", required_data=["法人姓名或证件号"])
        return self._count_rule(definition, index.companies_by_legal[key], "company_count", "企业", "companies")

    def _rule_same_operator_multiple_companies(self, definition, record, index, enterprise):
        key = person_key(record.operator_id, record.operator_name)
        if not key:
            return self._result(definition, RuleStatus.NOT_EVALUATED, "缺少操作员身份信息", required_data=["操作员姓名或证件号"])
        records = index.records_by_operator.get(key, [])
        companies: dict[str, dict] = {}
        for item in records:
            company_key = item.unified_social_credit_code or item.company_name
            company = companies.setdefault(
                company_key,
                {
                    "company_name": item.company_name,
                    "credit_code": item.unified_social_credit_code,
                    "application_nos": [],
                },
            )
            company["application_nos"].append(item.application_no)
        threshold = int(definition.threshold.get("company_count", 2))
        if len(companies) >= threshold:
            associated_companies = sorted(
                (
                    {**company, "application_nos": sorted(set(company["application_nos"]))}
                    for company in companies.values()
                ),
                key=lambda item: (item["company_name"], item["credit_code"]),
            )
            return self._result(
                definition,
                RuleStatus.HIT,
                f"同一操作员在{len(companies)}家企业的历史申请中出现，存在代办、批量操作风险",
                [{"company_count": len(companies), "associated_companies": associated_companies}],
            )
        return self._result(definition, RuleStatus.NOT_HIT, "未发现同一操作员关联多家企业")

    def _rule_legal_operator_cross_roles(self, definition, record, index, enterprise):
        legal_key = person_key(record.legal_person_id, record.legal_person_name)
        operator_key = person_key(record.operator_id, record.operator_name)
        cross: list[dict] = []
        for key in {legal_key, operator_key} - {""}:
            roles = index.roles_by_person.get(key, set())
            companies = index.companies_by_person.get(key, set())
            if "法人" in roles and "操作员" in roles and len(companies) >= 2:
                cross.append({"person": index.person_label(key), "roles": sorted(roles), "companies": sorted(companies)})
        if cross:
            return self._result(definition, RuleStatus.HIT, "发现法人和操作员跨企业角色交叉", cross)
        return self._result(definition, RuleStatus.NOT_HIT, "未发现跨企业角色交叉")

    def _rule_same_operator_different_legal_people(self, definition, record, index, enterprise):
        key = person_key(record.operator_id, record.operator_name)
        if not key:
            return self._result(definition, RuleStatus.NOT_EVALUATED, "缺少操作员身份信息", required_data=["操作员姓名或证件号"])
        legal_people = index.legal_people_by_operator.get(key, set())
        threshold = int(definition.threshold.get("legal_person_count", 2))
        if len(legal_people) >= threshold:
            companies = index.companies_by_operator.get(key, set())
            return self._result(definition, RuleStatus.HIT, f"同一操作员关联{len(legal_people)}名法人", [{"legal_person_count": len(legal_people), "companies": sorted(companies)}])
        return self._result(definition, RuleStatus.NOT_HIT, "未发现操作员对应多个法人")

    def _rule_same_mailing_or_business_address(self, definition, record, index, enterprise):
        matches: list[dict] = []
        business = address(record.company_address)
        mailing = address(record.mailing_info)
        threshold = int(definition.threshold.get("company_count", 2))
        if business and len(index.companies_by_business_address[business]) >= threshold:
            matches.append({"type": "经营地址", "address": record.company_address, "companies": sorted(index.companies_by_business_address[business])})
        if mailing and len(index.companies_by_mailing_address[mailing]) >= threshold:
            matches.append({"type": "邮寄信息", "address": record.mailing_info, "companies": sorted(index.companies_by_mailing_address[mailing])})
        if matches:
            return self._result(definition, RuleStatus.HIT, "发现多家企业共用地址", matches)
        if not business and not mailing:
            return self._result(definition, RuleStatus.NOT_EVALUATED, "缺少经营地址和邮寄信息", required_data=["企业地址或邮寄信息"])
        return self._result(definition, RuleStatus.NOT_HIT, "未发现多家企业共用当前地址")

    def _rule_same_period_same_region(self, definition, record, index, enterprise):
        if not record.application_time or not record.company_address:
            return self._result(definition, RuleStatus.NOT_EVALUATED, "缺少申请时间或企业地址", required_data=["申请时间", "企业地址"])
        record_region = region(record.company_address)
        window = timedelta(minutes=int(definition.threshold.get("window_minutes", 60)))
        nearby = [
            item for item in index.records_by_region.get(record_region, [])
            if item.application_time and abs(item.application_time - record.application_time) <= window
        ]
        companies = {item.unified_social_credit_code or item.company_name for item in nearby}
        threshold = int(definition.threshold.get("company_count", 2))
        if len(companies) >= threshold:
            return self._result(definition, RuleStatus.HIT, f"{record_region}在{int(window.total_seconds() / 60)}分钟内有{len(companies)}家企业办理", [{"region": record_region, "companies": sorted(companies), "application_nos": sorted(item.application_no for item in nearby)}])
        return self._result(definition, RuleStatus.NOT_HIT, "未发现同区域同时段集中办理")

    def _rule_same_person_multiple_phones(self, definition, record, index, enterprise):
        findings: list[dict] = []
        for key in {
            person_key(record.agent_id, record.agent_name),
            person_key(record.legal_person_id, record.legal_person_name),
            person_key(record.operator_id, record.operator_name),
        } - {""}:
            phones = index.phones_by_person.get(key, set())
            if len(phones) >= int(definition.threshold.get("phone_count", 2)):
                findings.append({"person": index.person_label(key), "phones": sorted(phones)})
        if findings:
            return self._result(definition, RuleStatus.HIT, "发现同一人员使用多个号码", findings)
        return self._result(definition, RuleStatus.NOT_HIT, "未发现同一人员使用多个号码")

    def _rule_same_phone_multiple_people(self, definition, record, index, enterprise):
        findings: list[dict] = []
        for number in {phone(record.agent_phone), phone(record.legal_person_phone), phone(record.operator_phone)} - {""}:
            people = index.people_by_phone.get(number, set())
            if len(people) >= int(definition.threshold.get("person_count", 2)):
                findings.append({"phone": number, "people": sorted(index.person_label(key) for key in people)})
        if findings:
            return self._result(definition, RuleStatus.HIT, "发现同一号码对应多个人员", findings)
        return self._result(definition, RuleStatus.NOT_HIT, "未发现同一号码对应多个人员")

    def _rule_quick_registration_and_cancellation(self, definition, record, index, enterprise):
        if not enterprise.available:
            return self._result(definition, RuleStatus.NOT_EVALUATED, "企业生命周期接口不可用", required_data=["企业成立和注销时间"], source="ENTERPRISE_API")
        if not enterprise.established_at or not enterprise.cancelled_at:
            return self._result(definition, RuleStatus.NOT_HIT, "企业未提供完整的短期注销证据", source="ENTERPRISE_API")
        days = (enterprise.cancelled_at - enterprise.established_at).days
        threshold = int(definition.threshold.get("lifecycle_days", 180))
        if 0 <= days <= threshold:
            return self._result(definition, RuleStatus.HIT, f"企业成立后{days}天注销", [{"lifecycle_days": days}], source="ENTERPRISE_API")
        return self._result(definition, RuleStatus.NOT_HIT, f"企业生命周期{days}天，未达到预警阈值", source="ENTERPRISE_API")

    def _rule_repeated_registration_by_legal_person(self, definition, record, index, enterprise):
        if not enterprise.available or enterprise.repeated_registration_count is None:
            return self._result(definition, RuleStatus.NOT_EVALUATED, "缺少法人企业注册注销历史", required_data=["法人关联企业历史"], source="ENTERPRISE_API")
        threshold = int(definition.threshold.get("repeated_count", 2))
        if enterprise.repeated_registration_count >= threshold:
            return self._result(definition, RuleStatus.HIT, f"法人存在{enterprise.repeated_registration_count}次重复注销新办记录", [{"repeated_count": enterprise.repeated_registration_count}], source="ENTERPRISE_API")
        return self._result(definition, RuleStatus.NOT_HIT, "未发现法人重复注销新办", source="ENTERPRISE_API")

    def _rule_same_business_address(self, definition, record, index, enterprise):
        normalized = address(record.company_address)
        if not normalized:
            return self._result(definition, RuleStatus.NOT_EVALUATED, "缺少企业经营地址", required_data=["企业地址"])
        companies = index.companies_by_business_address.get(normalized, set())
        return self._count_rule(definition, companies, "company_count", "企业", "companies")

    def _status_rule(self, definition, value: str, label: str) -> RuleResult:
        state = failed_status(value)
        if state is None:
            return self._result(definition, RuleStatus.NOT_EVALUATED, f"缺少{label}结果", required_data=[label], source="MATERIAL_CHECK")
        if state:
            return self._result(definition, RuleStatus.HIT, f"{label}未通过", [{"raw_status": value}], source="MATERIAL_CHECK")
        return self._result(definition, RuleStatus.NOT_HIT, f"{label}通过", [{"raw_status": value}], source="MATERIAL_CHECK")

    def _rule_government_check_failed(self, definition, record, index, enterprise):
        return self._status_rule(definition, record.government_check_status, "政务平台核验")

    def _rule_face_check_failed(self, definition, record, index, enterprise):
        return self._status_rule(definition, record.face_check_status, "人脸识别核验")

    def _rule_seal_check_failed(self, definition, record, index, enterprise):
        return self._status_rule(definition, record.seal_check_status, "企业公章核验")

    def _rule_signature_check_failed(self, definition, record, index, enterprise):
        return self._status_rule(definition, record.signature_check_status, "字迹签名核验")
