from __future__ import annotations

import json
from typing import Protocol

import httpx

from card_audit.config import Settings
from card_audit.models import (
    ApplicationRecord,
    AuditSummary,
    EnterpriseCheck,
    RiskLevel,
    RuleModelAnalysis,
    RuleResult,
    RuleStatus,
)
from card_audit.normalization import mask


class LLMProvider(Protocol):
    def analyze_rule(
        self, record: ApplicationRecord, rule_result: RuleResult
    ) -> RuleModelAnalysis:
        ...

    def summarize(
        self,
        record: ApplicationRecord,
        rule_results: list[RuleResult],
        enterprise_check: EnterpriseCheck,
        risk_level: RiskLevel,
    ) -> AuditSummary:
        ...


def deterministic_summary(
    rule_results: list[RuleResult], risk_level: RiskLevel
) -> AuditSummary:
    risk_names = {
        RiskLevel.HIGH: "高风险",
        RiskLevel.MEDIUM_HIGH: "较高风险",
        RiskLevel.LOW: "低风险提醒",
        RiskLevel.NONE: "无明显风险",
        RiskLevel.UNKNOWN: "未核验或信息不足",
    }
    hits = [result for result in rule_results if result.status == RuleStatus.HIT]
    missing = [
        result.rule_name
        for result in rule_results
        if result.status in {RuleStatus.NOT_EVALUATED, RuleStatus.ERROR}
    ]
    if hits:
        risk_summary = f"命中{len(hits)}项风险规则，最高风险等级为{risk_names[risk_level]}。"
    elif missing:
        risk_summary = "已执行规则暂未发现异常，但存在未完成的核验项。"
    else:
        risk_summary = "已执行的审核规则暂未发现异常。"
    return AuditSummary(
        risk_summary=risk_summary,
        key_findings=[result.summary for result in hits[:8]],
        missing_checks=missing,
        suggested_actions=(
            ["逐项核对命中规则的原始证据", "对高风险申请进行人工复核"]
            if hits
            else (["补充未完成的核验数据"] if missing else ["由审核人员完成最终确认"])
        ),
        proposed_level=risk_level,
        generated_by="rules",
    )


class DisabledLLMProvider:
    def analyze_rule(self, record, rule_result):
        return deterministic_rule_analysis(rule_result)

    def summarize(self, record, rule_results, enterprise_check, risk_level):
        return deterministic_summary(rule_results, risk_level)


class OpenAICompatibleLLMProvider:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float,
        allow_raw_pii: bool,
        trust_env: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.allow_raw_pii = allow_raw_pii
        self.trust_env = trust_env

    def analyze_rule(self, record, rule_result):
        fallback = deterministic_rule_analysis(rule_result)
        if not self.base_url:
            fallback.generated_by = "rules:model_url_missing"
            return fallback
        application = self._application_payload(record)
        payload = {
            "application": application,
            "rule_result": self._safe_rule_payload(rule_result),
        }
        system_prompt = (
            "你是制卡辅助审核助手。仅分析当前一条规则及其证据，不得补造事实，"
            "不得改变规则引擎给出的status和risk_level。只返回JSON，字段为"
            "explanation、risk_points、suggested_actions。"
        )
        try:
            parsed = self._request_json(system_prompt, payload)
            analysis = RuleModelAnalysis.model_validate(parsed)
            analysis.generated_by = f"llm:{self.model}"
            return analysis
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
            fallback.generated_by = "rules:model_fallback"
            return fallback

    def _application_payload(self, record: ApplicationRecord) -> dict:
        application = {
            "application_no": record.application_no,
            "business_type": record.business_type.value,
            "company_name": record.company_name,
            "unified_social_credit_code": record.unified_social_credit_code,
            "agent_name": record.agent_name,
            "agent_id": record.agent_id,
            "agent_phone": record.agent_phone,
            "legal_person_name": record.legal_person_name,
            "legal_person_id": record.legal_person_id,
            "legal_person_phone": record.legal_person_phone,
            "operator_name": record.operator_name,
            "operator_id": record.operator_id,
            "operator_phone": record.operator_phone,
            "requested_card_types": [item.value for item in record.requested_card_types],
            "operator_request_state": record.operator_request_state.value,
            "operator_list_completeness": record.operator_list_completeness.value,
            "operators": [operator.model_dump(mode="json",exclude={'raw_data'}) for operator in record.operators],
            "company_address": record.company_address,
            "mailing_info": record.mailing_info,
        }
        if not self.allow_raw_pii:
            for key in (
                "agent_id",
                "agent_phone",
                "legal_person_id",
                "legal_person_phone",
                "operator_id",
                "operator_phone",
            ):
                application[key] = mask(application[key])
            for operator in application["operators"]:
                operator["person_id"] = mask(operator["person_id"])
                operator["phone"] = mask(operator["phone"])
        return application

    def _safe_rule_payload(self, rule_result: RuleResult) -> dict:
        payload = rule_result.model_dump(mode="json", exclude={"model_analysis","stage_findings"})

        def sanitize(value, key=""):
            if isinstance(value, dict):
                return {
                    child_key: sanitize(child, child_key)
                    for child_key, child in value.items()
                    if child_key not in {'raw_data','application_snapshot','match_key'}
                }
            if isinstance(value, list):
                sample=value[:25] if key in {'related_applications','related_subjects','values'} else value
                return [sanitize(child, key) for child in sample]
            if isinstance(value, str) and not self.allow_raw_pii and (
                "phone" in key.lower() or key.lower().endswith("_id") or key in {'identifier','values'}
            ):
                return mask(value)
            return value

        return sanitize(payload)

    def _request_json(self, system_prompt: str, payload: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        response = httpx.post(
            f"{self.base_url}/chat/completions",
            headers=headers,
            timeout=self.timeout,
            trust_env=self.trust_env,
            json={
                "model": self.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": json.dumps(payload, ensure_ascii=False),
                    },
                ],
            },
        )
        response.raise_for_status()
        return json.loads(response.json()["choices"][0]["message"]["content"])

    def summarize(self, record, rule_results, enterprise_check, risk_level):
        fallback = deterministic_summary(rule_results, risk_level)
        if not self.base_url:
            fallback.generated_by = "rules:model_url_missing"
            return fallback
        application = self._application_payload(record)
        payload = {
            "application": application,
            "rule_results": [
                self._safe_rule_payload(result) for result in rule_results
            ],
            "enterprise_check": enterprise_check.model_dump(mode="json"),
            "computed_risk_level": risk_level.value,
        }
        system_prompt = (
            "你是海关制卡辅助审核摘要助手。只能依据输入证据，不得补造事实；"
            "不得代替审核人员作出通过或拒绝决定；computed_risk_level 不得降低。"
            "请只返回JSON，字段为risk_summary、key_findings、missing_checks、"
            "suggested_actions、proposed_level。proposed_level必须是"
            "HIGH、MEDIUM_HIGH、LOW、NONE、UNKNOWN之一。"
        )
        try:
            parsed = self._request_json(system_prompt, payload)
            summary = AuditSummary.model_validate(parsed)
            summary.proposed_level = risk_level
            summary.generated_by = f"llm:{self.model}"
            return summary
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
            fallback.generated_by = "rules:model_fallback"
            return fallback


def deterministic_rule_analysis(rule_result: RuleResult) -> RuleModelAnalysis:
    actions = {
        RuleStatus.HIT: ["核对该规则证据对应的历史申请原始记录", "由审核人员确认是否存在合理业务解释"],
        RuleStatus.NOT_EVALUATED: ["补充规则所需数据后重新审核"],
        RuleStatus.ERROR: ["检查规则执行日志后重新审核"],
        RuleStatus.NOT_HIT: ["保留规则计算结果供审核人员确认"],
        RuleStatus.NOT_APPLICABLE: ["本规则对当前申请不适用，无需补充操作员信息"],
    }
    return RuleModelAnalysis(
        explanation=rule_result.summary,
        risk_points=[rule_result.summary]
        if rule_result.status == RuleStatus.HIT
        else [],
        suggested_actions=actions[rule_result.status],
        generated_by="rules",
    )


def build_llm_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "openai_compatible":
        return OpenAICompatibleLLMProvider(
            settings.llm_base_url,
            settings.llm_api_key,
            settings.llm_model,
            settings.llm_timeout_seconds,
            settings.llm_allow_raw_pii,
        )
    return DisabledLLMProvider()
