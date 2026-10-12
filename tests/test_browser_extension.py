from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "browser_extension"


def test_browser_extension_is_scoped_to_chinaport_and_local_api():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    worker = (EXTENSION / "service_worker.js").read_text(encoding="utf-8")
    content = (EXTENSION / "content.js").read_text(encoding="utf-8")
    styles = (EXTENSION / "content.css").read_text(encoding="utf-8")

    assert manifest["manifest_version"] == 3
    assert manifest["version"] == "0.1.1"
    assert manifest["content_scripts"][0]["matches"] == [
        "https://i.chinaport.gov.cn/*"
    ]
    assert manifest["host_permissions"] == ["http://127.0.0.1:8010/*"]
    assert "<all_urls>" not in json.dumps(manifest)
    assert 'const API_BASE_URL = "http://127.0.0.1:8010"' in worker
    assert 'type: "audit"' in content
    assert "fetch(" not in content
    assert "enableDragging" in content
    assert "stageHtml" in content
    assert "分阶段审核意见" in content
    assert "card-audit-stage-list" in styles
    assert 'addEventListener("pointermove", moveDrag)' in content
    assert "--card-audit-offset-x" in styles
    assert "touch-action: none" in styles
