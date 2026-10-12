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
        assert len(single.json()["rule_results"]) == 11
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
        assert len(result["rule_results"]) == 11
        by_rule = {item["rule_id"]: item for item in result["rule_results"]}
        assert by_rule["R002"]["status"] == "HIT"
        assert by_rule["R002"]["evidence"][0]["company_count"] == 2
        assert len(by_rule["R002"]["evidence"][0]["associated_companies"]) == 2
        by_stage = {item["stage"]: item for item in result["stage_results"]}
        assert by_stage["AGENT"]["is_demo"] is False
        assert by_stage["COMPANY"]["is_demo"] is False
        assert by_stage["OPERATOR"]["is_demo"] is False
        assert by_stage["OPERATOR"]["hit_rule_ids"] == ["R002"]
        assert any(
            item["rule_id"] == "R007" for item in by_stage["AGENT"]["rule_results"]
        )
        assert any(
            item["rule_id"] == "R016" for item in by_stage["COMPANY"]["rule_results"]
        )
        assert any(
            item["rule_id"] == "R008" for item in by_stage["OPERATOR"]["rule_results"]
        )
        assert result["risk_level"] == "HIGH"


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
        assert result["audit_scope"] == "full_cancel_application"
        assert [item["stage"] for item in result["stage_results"]] == ["COMPANY"]
        assert {item["rule_id"] for item in result["rule_results"]} == {
            "R009",
            "R010",
        }
        assert all(
            item["status"] == "NOT_EVALUATED"
            for item in result["rule_results"]
        )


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
    assert events == [f"R{number:03d}" for number in range(1, 9)] + [
        "R011",
        "R016",
        "R017",
        "SUMMARY",
    ]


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
        assert "styles.css?v=20261012.1" in page.text
        assert "app.js?v=20261012.1" in page.text
        assert stylesheet.status_code == 200
        assert stylesheet.headers["cache-control"] == "no-cache, must-revalidate"
        assert script.status_code == 200
        assert "SINGLE_SHOWCASE" not in script.text
        assert "BATCH_SHOWCASE" not in script.text
        assert "renderSingleShowcase" not in script.text
        assert "renderBatchShowcase" not in script.text
        assert 'id="applicationDetail" class="hidden"' in page.text
        assert 'id="batchResultsPanel" class="panel batch-results-panel hidden"' in page.text
        assert "operator_demo" not in script.text
        assert 'id="singleBusinessType"' in page.text
        assert 'id="batchBusinessType"' in page.text
        assert 'item.status !== "NOT_HIT"' in script.text
        assert "新办业务规则" in script.text
        assert "注销业务规则" in script.text
        assert 'id="assistantLauncher"' in page.text
        assert 'data-assistant-business="NEW"' in page.text
        assert 'data-assistant-business="CANCEL"' in page.text
        assert "runAssistantAudit" in script.text
        assert "assistantStageHtml" in script.text
        assert "分阶段审核意见" in script.text
        assert "关联业务记录" in script.text
        assert '<details class="evidence-trace' in script.text
        assert "associationRuleIds" in script.text
        assert ".evidence-trace[open]" in stylesheet.text
        assert '$$("[data-risk-tab]").forEach' in script.text
        assert '\n  $("[data-risk-tab]").forEach' not in script.text
        assert "查看未通过、未核验规则和详细依据" not in script.text
        assert "JSON.stringify(item.stage_findings" not in script.text
        assert "assistant-stage-list" in stylesheet.text
        assert "enableAssistantDragging" in script.text
        assert 'addEventListener("pointermove", moveDrag)' in script.text
        assert "--assistant-offset-x" in stylesheet.text
        assert "touch-action: none" in stylesheet.text
        assert 'item.status !== "NOT_HIT"' in script.text
