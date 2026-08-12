from __future__ import annotations

from card_audit.data_sources.excel import ExcelApplicationDataSource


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

