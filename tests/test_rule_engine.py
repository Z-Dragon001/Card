from __future__ import annotations

from pathlib import Path

from card_audit.associations import AssociationIndex
from card_audit.data_sources.excel import ExcelApplicationDataSource
from card_audit.models import (
    ApplicationRecord,
    AuditStage,
    BusinessType,
    EnterpriseCheck,
    OperatorRequestState,
    RuleStatus,
)
from card_audit.rules import RuleEngine


ROOT = Path(__file__).resolve().parents[1]


def test_new_application_rules_use_scoped_history(workbook_path):
    source = ExcelApplicationDataSource(workbook_path)
    source.refresh()
    record = source.get_application("A002")
    index = AssociationIndex.build(source.get_all_for_analysis())
    engine = RuleEngine(ROOT / "config" / "rules.json")

    results = engine.run(record, index, EnterpriseCheck())
    by_id = {result.rule_id: result for result in results}

    assert len(results) == 11
    assert by_id["R001"].status == RuleStatus.HIT
    assert by_id["R002"].status == RuleStatus.HIT
    assert by_id["R006"].status == RuleStatus.HIT
    assert by_id["R011"].status == RuleStatus.HIT
    assert by_id["R005"].status == RuleStatus.HIT
    assert by_id["R016"].status == RuleStatus.NOT_HIT
    assert by_id["R017"].status == RuleStatus.NOT_HIT
    assert "R009" not in by_id
    assert "R013" not in by_id
    assert {item.stage for item in by_id["R007"].stage_findings} == {
        AuditStage.AGENT,
        AuditStage.COMPANY,
        AuditStage.OPERATOR,
    }
    assert {item.stage for item in by_id["R008"].stage_findings} == {
        AuditStage.AGENT,
        AuditStage.OPERATOR,
    }
    assert by_id["R001"].trace[0].evidence_type == "LEGAL_PERSON_MULTIPLE_COMPANIES"
    assert {item.application_no for item in by_id["R001"].trace[0].related_subjects} == {"A001", "A002"}
    operator_hit = next(item for item in by_id["R002"].stage_findings if item.status == RuleStatus.HIT)
    assert operator_hit.trace[0].evidence_type == "OPERATOR_MULTIPLE_COMPANIES"
    assert {item.application_no for item in operator_hit.trace[0].related_subjects} == {"A001", "A002"}
    for rule_id in ("R005", "R006", "R011"):
        assert by_id[rule_id].trace
        assert {item.application_no for item in by_id[rule_id].trace[0].related_subjects} == {"A001", "A002"}


def test_history_window_does_not_use_future_rows(workbook_path):
    source = ExcelApplicationDataSource(workbook_path)
    source.refresh()
    record = source.get_application("A001")
    results = RuleEngine(ROOT / "config" / "rules.json").run(
        record, AssociationIndex.build(source.get_all_for_analysis()), EnterpriseCheck()
    )
    by_id = {result.rule_id: result for result in results}

    assert by_id["R001"].status == RuleStatus.NOT_HIT
    assert by_id["R002"].status == RuleStatus.NOT_HIT
    assert by_id["R016"].status == RuleStatus.HIT


def test_phone_to_multiple_people_rule(workbook_path):
    source = ExcelApplicationDataSource(workbook_path)
    source.refresh()
    record = source.get_application("A003")
    engine = RuleEngine(ROOT / "config" / "rules.json")
    results = engine.run(
        record,
        AssociationIndex.build(source.get_all_for_analysis()),
        EnterpriseCheck(),
    )
    by_id = {result.rule_id: result for result in results}

    assert by_id["R008"].status == RuleStatus.HIT
    agent_finding = next(
        item for item in by_id["R008"].stage_findings
        if item.stage == AuditStage.AGENT and item.status == RuleStatus.HIT
    )
    assert agent_finding.trace
    trace = agent_finding.trace[0]
    assert trace.trigger["phone"] == "13800000003"
    assert trace.current_subject.application_no == "A003"
    assert {item.application_no for item in trace.related_subjects} >= {"A001", "A002", "A003"}
    assert {item.company_name for item in trace.related_subjects} >= {
        "华东测试科技有限公司",
        "华东示例供应链有限公司",
        "江南演示贸易有限公司",
    }


def test_legal_only_application_skips_operator_rules(workbook_path):
    source = ExcelApplicationDataSource(workbook_path)
    source.refresh()
    record = source.get_application("A003")
    assert record.operator_request_state.value == "UNKNOWN"

    record.card_type = "法人卡"
    record.operator_name = ""
    record.operator_id = ""
    record.operator_phone = ""
    record.operators = []
    record.operator_request_state = OperatorRequestState.NONE
    results = RuleEngine(ROOT / "config" / "rules.json").run(
        record,
        AssociationIndex.build(
            [record if item.application_no == "A003" else item for item in source.get_all_for_analysis()]
        ),
        EnterpriseCheck(),
    )
    by_id = {item.rule_id: item for item in results}

    assert by_id["R002"].status == RuleStatus.NOT_APPLICABLE
    assert by_id["R003"].status == RuleStatus.NOT_APPLICABLE
    assert by_id["R004"].status == RuleStatus.NOT_APPLICABLE


def test_blank_mailing_is_normal_and_mismatch_is_separate(workbook_path):
    source = ExcelApplicationDataSource(workbook_path)
    source.refresh()
    engine = RuleEngine(ROOT / "config" / "rules.json")

    blank = source.get_application("A002")
    blank.mailing_info = ""
    blank_records = [
        blank if item.application_no == "A002" else item
        for item in source.get_all_for_analysis()
    ]
    blank_results = engine.run(
        blank, AssociationIndex.build(blank_records), EnterpriseCheck()
    )
    blank_by_id = {result.rule_id: result for result in blank_results}
    assert blank_by_id["R005"].status == RuleStatus.NOT_HIT
    assert blank_by_id["R017"].status == RuleStatus.NOT_HIT

    mismatch = source.get_application("A002")
    mismatch.mailing_info = "北京市朝阳区演示路8号"
    mismatch_records = [
        mismatch if item.application_no == "A002" else item
        for item in source.get_all_for_analysis()
    ]
    mismatch_results = engine.run(
        mismatch, AssociationIndex.build(mismatch_records), EnterpriseCheck()
    )
    assert {item.rule_id: item for item in mismatch_results}[
        "R017"
    ].status == RuleStatus.HIT


def test_company_cancellation_status_uses_enterprise_data():
    record = ApplicationRecord(
        record_id="cancel:D001",
        application_no="D001",
        business_type=BusinessType.CANCEL,
        unified_social_credit_code="913101010000000001",
        company_name="测试企业",
        source_row=2,
        source_version="test",
    )
    engine = RuleEngine(ROOT / "config" / "rules.json")
    index = AssociationIndex.build([record])

    active = engine.run(
        record,
        index,
        EnterpriseCheck(available=True, company_status="存续"),
    )
    cancelled = engine.run(
        record,
        index,
        EnterpriseCheck(available=True, company_status="已注销"),
    )

    assert {item.rule_id: item for item in active}["R010"].status == RuleStatus.HIT
    assert (
        {item.rule_id: item for item in cancelled}["R010"].status
        == RuleStatus.NOT_HIT
    )
