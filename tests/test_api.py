from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from card_audit.config import Settings
from card_audit.main import create_app
from card_audit.models import RuleModelAnalysis
from card_audit.providers.llm import deterministic_summary


ROOT = Path(__file__).resolve().parents[1]


def test_single_and_batch_audit_api(workbook_path, tmp_path):
    settings = Settings(
        data_source_type="excel",
        excel_path=workbook_path,
        new_excel_path=workbook_path,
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
        assert len(single.json()["rule_results"]) == 20
        assert next(r for r in single.json()['rule_results'] if r['rule_id']=='N-C08')['status']=='NOT_EVALUATED'
        assert single.json()["business_type"] == "NEW"
        assert all(item["model_analysis"] for item in single.json()["rule_results"])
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


def test_full_new_audit_populates_three_real_stages(workbook_path, tmp_path):
    settings = Settings(
        data_source_type="excel",
        excel_path=workbook_path,
        new_excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
        llm_provider="disabled",
        enterprise_provider="disabled",
    )
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/audits/single",
            json={"application_no": "A002", "business_type": "NEW"},
        )

        assert response.status_code == 200
        result = response.json()
        assert result["audit_scope"] == "full_new_application"
        assert len(result["rule_results"]) == 20
        by_rule = {item["rule_id"]: item for item in result["rule_results"]}
        assert by_rule["N-O01"]["status"] == "NOT_HIT"
        assert by_rule["N-O01"]["evidence"][0]["count"] == 2
        assert {r["application_no"] for r in by_rule["N-O01"]["evidence"][0]["related_applications"]} == {"A002","A001"}
        by_stage = {item["stage"]: item for item in result["stage_results"]}
        assert "N-O06" in by_stage["OPERATOR"]["hit_rule_ids"]
        assert all(item["rule_id"].startswith(("B-A","N-A")) for item in by_stage["AGENT"]["rule_results"])
        assert all(item["rule_id"].startswith(("B-C","N-C")) for item in by_stage["COMPANY"]["rule_results"])
        assert by_stage["OPERATOR"]["operator_results"][0]["sequence"] == 1
        assert result["risk_level"] == "LOW"


def test_cancel_audit_runs_cancel_specific_rules(workbook_path, tmp_path):
    settings = Settings(
        data_source_type="excel",
        excel_path=workbook_path,
        new_excel_path=workbook_path,
        cancel_excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        enterprise_cache_db_path=tmp_path / "enterprise.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
    )
    with TestClient(create_app(settings)) as client:
        applications = client.get(
            "/api/applications", params={"business_type": "CANCEL"}
        )
        audit = client.post(
            "/api/audits/single",
            json={"application_no": "A001", "business_type": "CANCEL"},
        )

        assert applications.status_code == 200
        assert applications.json()["items"][0]["business_type"] == "CANCEL"
        assert audit.status_code == 200
        result = audit.json()
        assert result["business_type"] == "CANCEL"
        assert result["audit_scope"] == "pending_business_rules"
        assert [item["stage"] for item in result["stage_results"]] == ["COMPANY"]
        assert result["risk_level"] == "UNKNOWN"
        assert all(item["status"] == "NOT_EVALUATED" for item in result["rule_results"])


def test_model_analysis_runs_once_per_rule_before_summary(workbook_path, tmp_path):
    settings = Settings(
        data_source_type="excel",
        excel_path=workbook_path,
        new_excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        enterprise_cache_db_path=tmp_path / "enterprise.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
    )
    events = []

    class TrackingProvider:
        def analyze_rule(self, record, rule_result):
            events.append(rule_result.rule_id)
            return RuleModelAnalysis(explanation=rule_result.summary)

        def summarize(self, record, rule_results, enterprise_check, risk_level):
            events.append("SUMMARY")
            return deterministic_summary(rule_results, risk_level)

    app = create_app(settings)
    app.state.audit_service.llm_provider = TrackingProvider()
    with TestClient(app) as client:
        response = client.post(
            "/api/audits/single",
            json={"application_no": "A002", "include_llm_summary": True},
        )

    assert response.status_code == 200
    assert events == ["B-A01","N-A01","N-A02","N-A03",
        "B-C01","B-C02","B-C03","N-C01","N-C02","N-C04","N-C05","N-C06","N-C07","N-C08",
        "B-O01","N-O01","N-O04","N-O05","N-O06","N-O07","SUMMARY"]


def test_human_decision_is_audited(workbook_path, tmp_path):
    settings = Settings(
        data_source_type="excel",
        excel_path=workbook_path,
        new_excel_path=workbook_path,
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
        data_source_type="excel",
        excel_path=workbook_path,
        new_excel_path=workbook_path,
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
        data_source_type="excel",
        excel_path=workbook_path,
        new_excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
    )
    with TestClient(create_app(settings)) as client:
        filtered = client.get(
            "/api/applications",
            params={
                "application_status": "已处理",
                "date_from": "2026-06-17",
                "date_to": "2026-06-18",
            },
        )

        assert filtered.status_code == 200
        assert filtered.json()["total"] == 1
        assert filtered.json()["items"][0]["application_no"] == "A003"


def test_frontend_assets_revalidate_after_upgrade(workbook_path, tmp_path):
    settings = Settings(
        data_source_type="excel",
        excel_path=workbook_path,
        new_excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
    )
    with TestClient(create_app(settings)) as client:
        page = client.get("/")
        stylesheet = client.get("/assets/styles.css?v=20261012.1")
        script = client.get("/assets/app.js?v=20261012.1")

        assert page.status_code == 200
        assert page.headers["cache-control"] == "no-store"
        assert stylesheet.status_code == 200
        assert stylesheet.headers["cache-control"] == "no-cache, must-revalidate"
        assert script.status_code == 200
        assert script.headers["cache-control"] == "no-cache, must-revalidate"
        # Browser behavior is checked separately against the running app.
        import re
        for src in re.findall(r'<script src="([^"]+)"', page.text):
            assert client.get(src).status_code == 200


def test_single_history_search_supports_review_and_risk_preset_filters(workbook_path, tmp_path):
    settings = Settings(
        data_source_type="excel",
        excel_path=workbook_path,
        new_excel_path=workbook_path,
        system_db_path=tmp_path / "system.db",
        snapshot_dir=tmp_path / "snapshots",
        rule_config_path=ROOT / "config" / "rules.json",
        llm_provider="disabled",
        enterprise_provider="disabled",
    )
    with TestClient(create_app(settings)) as client:
        login = client.post("/api/auth/login", json={"username": "root", "password": "123456"})
        assert login.status_code == 200
        audit = client.post("/api/audits/single", json={"application_no": "A001", "include_llm_summary": False})
        assert audit.status_code == 200

        unreviewed = client.get("/api/audits/history/search", params={"manual_status": "UNREVIEWED"}).json()
        reviewed = client.get("/api/audits/history/search", params={"manual_status": "ACTIVE"}).json()
        mid_plus = client.get("/api/audits/history/search", params={"risk_preset": "MID_PLUS", "manual_status": "UNREVIEWED"})
        invalid = client.get("/api/audits/history/search", params={"manual_status": "BOGUS"})

        assert unreviewed["total"] == 1
        assert reviewed["total"] == 0
        assert mid_plus.status_code == 200
        assert invalid.status_code == 422
