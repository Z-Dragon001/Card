from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "browser_extension"


def test_browser_extension_is_scoped_to_chinaport_and_local_api():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    worker = (EXTENSION / "service_worker.js").read_text(encoding="utf-8")
    content = (EXTENSION / "content.js").read_text(encoding="utf-8")
    styles = (EXTENSION / "content.css").read_text(encoding="utf-8")

    assert manifest["manifest_version"] == 3
    assert manifest["version"] == "0.1.2"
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


def render_extension_stage(evidence, *, status="HIT"):
    if not shutil.which("node"):
        pytest.skip("Node required")
    stage = {"stage_name": "公司审核", "risk_level": "HIGH", "opinion": "请核对证据",
             "rule_results": [{"rule_id": "N-C08", "rule_name": "企业登记与经营司法风险",
                               "status": status, "summary": "核查结果", "evidence": evidence}]}
    script = r'''
const fs = require('node:fs'), vm = require('node:vm');
const element = {setAttribute(){}, append(){}, addEventListener(){},
  querySelector(){return this}, querySelectorAll(){return []},
  classList:{add(){},contains(){return false}}, style:{setProperty(){}}};
const context = vm.createContext({
  document:{getElementById(){return null},createElement(){return element},documentElement:element},
  window:{addEventListener(){}},
  chrome:{runtime:{sendMessage(message,callback){callback({ok:true,data:{}})}}}
});
const code=fs.readFileSync('browser_extension/content.js','utf8')
  .replace(/\}\)\(\);\s*$/, 'globalThis.renderStageForTest = stageHtml;})();');
vm.runInContext(code,context);
process.stdout.write(context.renderStageForTest(JSON.parse(fs.readFileSync(0,'utf8'))));
'''
    result = subprocess.run([shutil.which("node"), "-e", script], input=json.dumps(stage),
                            cwd=ROOT, capture_output=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return result.stdout


def company_evidence():
    return {"evidence_type": "enterprise_risk", "queried_at": "2026-11-06T08:00:00Z",
            "registration": {"complete": True, "hit": False, "company_name": "测试公司",
                             "credit_code": "TEST-CREDIT", "status": "存续"},
            "abnormal": {"complete": True, "hit": True, "records": [
                {"AddReason": "未公示年报", "AddDate": "2026-01-10", "DecisionOffice": "测试市监局"}]},
            "dishonest": {"complete": True, "hit": True, "records": [
                {"Anno": "（2026）测试执123号", "Liandate": "2026-02-01", "Executegov": "测试法院",
                 "Executestatus": "全部未履行", "ActionRemark": "违反财产报告制度", "Amount": "70791.57",
                 "Publicdate": "2026-05-09", "Executeno": "（2026）测试行审8号"}]},
            "enforcement": {"complete": True, "hit": True, "records": [
                {"Anno": "（2026）测试执456号", "Liandate": "2026-03-01", "ExecuteGov": "测试法院",
                 "Biaodi": "179848.00", "SuspectedApplicant": "测试申请人"}]}}


def test_extension_company_rule_details_show_enterprise_evidence_not_empty_phone_trace():
    html = render_extension_stage([company_evidence()])
    assert '<details class="card-audit-rule-detail"' in html
    assert "详情" in html
    assert "公司登记状态" in html
    assert "TEST-CREDIT" in html
    assert "存续" in html
    assert html.count("<table") == 3
    for label in ["经营异常", "失信核查", "被执行人核查", "申请执行人", "涉案金额（元）", "执行依据文号"]:
        assert label in html
    for value in ["未公示年报", "全部未履行", "70791.57", "179848.00", "测试申请人"]:
        assert value in html
    assert "暂无关联记录" not in html
    assert "触发号码" not in html


def test_extension_incomplete_company_checks_do_not_claim_clear_results():
    evidence = company_evidence()
    evidence["dishonest"] = {"complete": False, "message": "查询超时", "records": []}
    evidence["enforcement"] = {"complete": True, "hit": False, "records": []}
    html = render_extension_stage([evidence], status="NOT_EVALUATED")
    assert "未完成核验：查询超时" in html
    assert "暂无已确认记录，不能据此认定无风险" in html
    assert "未发现相关记录" in html
    assert "暂无关联记录" not in html


def test_extension_details_escape_data_and_preserve_existing_evidence_types():
    evidence = company_evidence()
    evidence["registration"]["company_name"] = '<img src=x onerror="alert(1)">'
    html = render_extension_stage([evidence,
        {"blacklist_matches": [{"subject": "名单公司", "reason": "测试原因"}]},
        {"related_applications": [{"application_no": "APP-RELATED", "company_name": "关联公司"}],
         "related_count": 1, "count": 2},
        {"trigger": {"phone": "13800138000"}, "related_subjects": [{"name": "测试人员"}]},
        {"evidence_type": "unknown"}])
    assert "<img" not in html
    assert "&lt;img" in html
    assert "名单公司" in html and "APP-RELATED" in html
    assert "138****8000" in html and "测试人员" in html
    assert "暂无关联记录" not in html
