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
        assert batch.status_code == 202

        job = client.get(f"/api/audit-jobs/{batch.json()['job_id']}")
        assert job.status_code == 200
        assert job.json()["job"]["status"] == "COMPLETED"
        assert job.json()["job"]["completed"] == 2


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
