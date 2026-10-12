from __future__ import annotations

from openpyxl import load_workbook

from card_audit.data_sources.excel import ExcelApplicationDataSource
from card_audit.models import OperatorListCompleteness, OperatorRequestState, RequestedCardType


def test_excel_is_read_only_and_searchable(workbook_path, tmp_path):
    before = workbook_path.read_bytes()
    source = ExcelApplicationDataSource(workbook_path, tmp_path / "snapshots")

    info = source.refresh()
    items, total = source.list_applications("华东")
    record = source.get_application("A001")

    assert info.available is True
    assert info.record_count == 3
    assert total == 2
    assert len(items) == 2
    assert record.source_row == 2
    assert record.company_name == "华东测试科技有限公司"
    assert workbook_path.read_bytes() == before
    assert (tmp_path / "snapshots" / f"{info.source_version}.xlsx").exists()


def test_missing_source_returns_diagnostic(tmp_path):
    source = ExcelApplicationDataSource(tmp_path / "missing.xlsx")
    info = source.refresh()

    assert info.available is False
    assert info.record_count == 0
    assert info.warnings


def test_excel_reads_all_business_sheets(workbook_path):
    workbook = load_workbook(workbook_path)
    first = workbook.active
    second = workbook.create_sheet("次月")
    second.append([cell.value for cell in first[1]])
    values = [cell.value for cell in first[2]]
    values[0] = "A004"
    values[2] = "跨工作表测试企业"
    second.append(values)
    workbook.save(workbook_path)
    workbook.close()

    source = ExcelApplicationDataSource(workbook_path)
    info = source.refresh()
    record = source.get_application("A004")

    assert info.record_count == 4
    assert record.source_sheet == "次月"
    assert record.source_row == 2


def test_same_application_rows_are_merged_into_operator_list(workbook_path):
    workbook = load_workbook(workbook_path)
    sheet = workbook.active
    values = [cell.value for cell in sheet[2]]
    values[10] = "OP001-B"
    values[18] = "第二操作员"
    values[19] = "110101199901010019"
    values[20] = "13800000009"
    sheet.append(values)
    workbook.save(workbook_path)
    workbook.close()

    source = ExcelApplicationDataSource(workbook_path)
    info = source.refresh()
    record = source.get_application("A001")

    assert info.record_count == 3
    assert [operator.name for operator in record.operators] == ["王操作", "第二操作员"]
    assert record.requested_card_types == [RequestedCardType.OPERATOR]
    assert record.operator_request_state == OperatorRequestState.REQUESTED
    assert record.operator_list_completeness == OperatorListCompleteness.PARTIAL
    assert record.operator_name == "王操作"
