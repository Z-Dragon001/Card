import shutil
import subprocess
from pathlib import Path
import pytest


@pytest.mark.skipif(shutil.which('node') is None, reason='Node required for rendering verification')
def test_enterprise_detail_four_sections_main_fields_and_escaping():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const html=vm.runInContext(`ruleEvidenceHtml({evidence:[{evidence_type:'enterprise_risk',incomplete:true,
 registration:{company_name:'<script>公司',credit_code:'914201000000000001',status:'注销',complete:true,hit:true},
 abnormal:{records:[{AddReason:'未公示年报',AddDate:'2026-01-01',DecisionOffice:'测试机关'}],complete:true,hit:true},
 dishonest:{records:[{Anno:'测试案号',Executegov:'测试法院',Executestatus:'全部未履行',ActionRemark:'失信行为',Amount:'100.01'}],complete:true,hit:true},
 enforcement:{records:[{Anno:'执行案号',ExecuteGov:'执行法院',Biaodi:'500.00',SuspectedApplicant:'测试申请人'}],complete:false,message:'尾页读取失败',hit:true}
}]})`,context);
for(const value of ['公司登记状态','公司名称','统一社会信用代码','登记状态','注销','经营异常','未公示年报','测试机关',
 '失信核查','全部未履行','100.01','被执行人核查','500.00','测试申请人','尾页读取失败']) assert.ok(html.includes(value),value);
assert.doesNotMatch(html,/<script>/);
assert.doesNotMatch(html,/RomoveReason|RemoveDate/);
assert.match(html,/未完成/);
const card=vm.runInContext(`renderRuleCard({id:'N-C08',name:'企业登记与经营司法风险',executor:'enterprise_risk',
 description:'登记注销等风险',fixed_risk:true,implemented:true,enabled:true})`,context);
assert.match(card,/企查查/);
assert.doesNotMatch(card,/黑名单|由风险名单/);
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=Path(__file__).resolve().parents[1],
                          capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr
