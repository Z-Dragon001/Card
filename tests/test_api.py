from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from card_audit.config import Settings
from card_audit.main import create_app


ROOT = Path(__file__).resolve().parents[1]


def test_single_and_batch_audit_api(workbook_path, tmp_path):
    settings = Settings(
        excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
        llm_provider="disabled",
        enterprise_provider="disabled",
        batch_max_workers=1,
    )
    with TestClient(create_app(settings)) as client:
        health = client.get("/api/health")
        applications = client.get("/api/applications")
        single = client.post(
            "/api/audits/single",
            json={"application_no": "A001", "include_llm_summary": True},
        )
        batch = client.post(
            "/api/audits/batch",
            json={
                "application_nos": ["A001", "A002"],
                "include_enterprise_check": False,
                "include_llm_summary": False,
            },
        )

        assert health.status_code == 200
        assert health.json()["data_source"]["record_count"] == 3
        assert applications.status_code == 200
        assert applications.json()["total"] == 3
        assert single.status_code == 200
        assert len(single.json()["rule_results"]) == 15
        assert [item["stage"] for item in single.json()["stage_results"]] == [
            "AGENT",
            "COMPANY",
            "OPERATOR",
        ]
        assert all(item["opinion"] for item in single.json()["stage_results"])
        assert batch.status_code == 202

        job = client.get(f"/api/audit-jobs/{batch.json()['job_id']}")
        assert job.status_code == 200
        assert job.json()["job"]["status"] == "COMPLETED"
        assert job.json()["job"]["completed"] == 2


def test_operator_demo_uses_history_and_marks_other_stages_as_samples(
    workbook_path, tmp_path
):
    settings = Settings(
        excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
        llm_provider="disabled",
        enterprise_provider="disabled",
    )
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/audits/single",
            json={"application_no": "A001", "operator_demo": True},
        )

        assert response.status_code == 200
        result = response.json()
        assert result["audit_scope"] == "operator_demo"
        assert {item["rule_id"] for item in result["rule_results"]} == {
            "R002", "R003", "R004", "R015"
        }
        by_rule = {item["rule_id"]: item for item in result["rule_results"]}
        assert by_rule["R002"]["status"] == "HIT"
        assert by_rule["R002"]["evidence"][0]["company_count"] == 2
        assert len(by_rule["R002"]["evidence"][0]["associated_companies"]) == 2
        by_stage = {item["stage"]: item for item in result["stage_results"]}
        assert by_stage["AGENT"]["is_demo"] is True
        assert by_stage["COMPANY"]["is_demo"] is True
        assert by_stage["OPERATOR"]["is_demo"] is False
        assert by_stage["OPERATOR"]["hit_rule_ids"] == ["R002"]
        assert result["risk_level"] == "HIGH"


def test_human_decision_is_audited(workbook_path, tmp_path):
    settings = Settings(
        excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
    )
    with TestClient(create_app(settings)) as client:
        audit = client.post(
            "/api/audits/single", json={"application_no": "A001"}
        ).json()
        response = client.post(
            f"/api/audits/{audit['audit_id']}/decision",
            json={
                "decision": "进一步核查",
                "comment": "核对关联企业",
                "reviewer": "测试审核员",
            },
        )
        detail = client.get(f"/api/audits/{audit['audit_id']}")

        assert response.status_code == 200
        assert detail.json()["decisions"][0]["reviewer"] == "测试审核员"


def test_audit_history_search_and_versions(workbook_path, tmp_path):
    settings = Settings(
        excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
    )
    with TestClient(create_app(settings)) as client:
        first = client.post("/api/audits/single", json={"application_no": "A001"})
        second = client.post("/api/audits/single", json={"application_no": "A001"})
        client.post("/api/audits/single", json={"application_no": "A002"})

        by_number = client.get("/api/audits/history/search", params={"query": "A001"})
        by_company = client.get(
            "/api/audits/history/search", params={"query": "华东测试科技"}
        )
        versions = client.get("/api/audits/by-application/A001")

        assert first.status_code == 200
        assert second.status_code == 200
        assert by_number.status_code == 200
        assert by_number.json()["total"] == 1
        assert by_number.json()["items"][0]["company_name"] == "华东测试科技有限公司"
        assert len(by_number.json()["items"][0]["stage_results"]) == 3
        assert by_company.json()["total"] == 1
        assert versions.json()["total"] == 2


def test_application_date_and_status_filters(workbook_path, tmp_path):
    settings = Settings(
        excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
    )
    with TestClient(create_app(settings)) as client:
        filtered = client.get(
            "/api/applications",
            params={
                "application_status": "待审核",
                "date_from": "2026-06-17",
                "date_to": "2026-06-18",
            },
        )

        assert filtered.status_code == 200
        assert filtered.json()["total"] == 1
        assert filtered.json()["items"][0]["application_no"] == "A003"


def test_frontend_assets_revalidate_after_upgrade(workbook_path, tmp_path):
    settings = Settings(
        excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
    )
    with TestClient(create_app(settings)) as client:
        page = client.get("/")
        stylesheet = client.get("/assets/styles.css?v=20260911.1")
        script = client.get("/assets/app.js?v=20260911.1")

        assert page.status_code == 200
        assert page.headers["cache-control"] == "no-store"
        assert "styles.css?v=20260911.1" in page.text
        assert "app.js?v=20260911.1" in page.text
        assert stylesheet.status_code == 200
        assert stylesheet.headers["cache-control"] == "no-cache, must-revalidate"
        assert script.status_code == 200
        assert "以下内容为虚构演示数据" in script.text
        assert "展示样例 · 非真实结果" in script.text
        assert "operator_demo: true" in script.text
        assert "操作员审核使用当前 Excel 历史数据真实计算" in script.text
