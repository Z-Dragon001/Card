from __future__ import annotations

from pathlib import Path

from card_audit.associations import AssociationIndex
from card_audit.data_sources.excel import ExcelApplicationDataSource
from card_audit.models import EnterpriseCheck, RuleStatus
from card_audit.rules import RuleEngine


ROOT = Path(__file__).resolve().parents[1]


def test_cross_record_rules_and_material_checks(workbook_path):
    source = ExcelApplicationDataSource(workbook_path)
    source.refresh()
    record = source.get_application("A002")
    index = AssociationIndex.build(source.get_all_for_analysis())
    engine = RuleEngine(ROOT / "config" / "rules.json")

    results = engine.run(record, index, EnterpriseCheck())
    by_id = {result.rule_id: result for result in results}

    assert len(results) == 15
    assert by_id["R001"].status == RuleStatus.HIT
    assert by_id["R002"].status == RuleStatus.HIT
    assert by_id["R006"].status == RuleStatus.HIT
    assert by_id["R011"].status == RuleStatus.HIT
    assert by_id["R013"].status == RuleStatus.HIT
    assert by_id["R009"].status == RuleStatus.NOT_EVALUATED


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

