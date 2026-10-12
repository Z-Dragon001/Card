from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook

from card_audit.config import Settings
from card_audit.main import create_app


ROOT = Path(__file__).resolve().parents[1]
HEADERS = [
    "申请单编号",
    "统一社会信用代码",
    "单位名称",
    "申请单类型",
    "申请单状态",
    "申请时间",
    "注销卡时间",
]


def _write_workbook(path: Path, rows: list[list], sheet_name: str) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_name
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    workbook.close()


def test_database_uses_pending_tables_and_cross_checks_new_history(tmp_path: Path):
    new_history = tmp_path / "A.xlsx"
    new_pending = tmp_path / "B.xlsx"
    cancel_history = tmp_path / "C.xlsx"
    cancel_pending = tmp_path / "D.xlsx"
    database_path = tmp_path / "business.db"
    credit_code = "913101010000000001"
    _write_workbook(
        new_history,
        [["N001", credit_code, "历史企业", "新办", "审核完成", datetime(2026, 1, 1), None]],
        "新办历史",
    )
    _write_workbook(
        new_pending,
        [["N002", "913101010000000002", "待审企业", "新办", "待审核", datetime(2026, 6, 1), None]],
        "新办待审",
    )
    _write_workbook(
        cancel_history,
        [["C001", "913101010000000003", "注销历史企业", "注销", "审核完成", datetime(2026, 3, 1), datetime(2026, 3, 1)]],
        "注销历史",
    )
    _write_workbook(
        cancel_pending,
        [["D001", credit_code, "历史企业", "注销", "待审核", datetime(2026, 4, 1), datetime(2026, 4, 1)]],
        "注销待审",
    )
    settings = Settings(
        data_source_type="database",
        business_db_path=database_path,
        new_history_excel_path=new_history,
        new_pending_excel_path=new_pending,
        cancel_history_excel_path=cancel_history,
        cancel_pending_excel_path=cancel_pending,
        system_db_path=tmp_path / "system.db",
        enterprise_cache_db_path=tmp_path / "enterprise.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
        llm_provider="disabled",
        enterprise_provider="disabled",
    )

    with TestClient(create_app(settings)) as client:
        new_items = client.get("/api/applications", params={"business_type": "NEW"})
        cancel_items = client.get(
            "/api/applications", params={"business_type": "CANCEL"}
        )
        audit = client.post(
            "/api/audits/single",
            json={
                "application_no": "D001",
                "business_type": "CANCEL",
                "include_enterprise_check": False,
                "include_llm_summary": False,
            },
        )

    assert [item["application_no"] for item in new_items.json()["items"]] == [
        "N002"
    ]
    assert [item["application_no"] for item in cancel_items.json()["items"]] == [
        "D001"
    ]
    assert audit.status_code == 200
    result = audit.json()
    by_rule = {item["rule_id"]: item for item in result["rule_results"]}
    assert by_rule["R009"]["status"] == "HIT"
    assert by_rule["R009"]["evidence"][0]["new_application_no"] == "N001"
    assert by_rule["R009"]["evidence"][0]["days_between"] == 90
    assert by_rule["R010"]["status"] == "NOT_EVALUATED"

    with sqlite3.connect(database_path) as connection:
        roles = dict(
            connection.execute(
                "SELECT dataset_role, COUNT(*) FROM business_records GROUP BY dataset_role"
            ).fetchall()
        )
    assert roles == {
        "NEW_HISTORY": 1,
        "NEW_PENDING": 1,
        "CANCEL_HISTORY": 1,
        "CANCEL_PENDING": 1,
    }
