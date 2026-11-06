"""The assistant must persist the selected message's manual review, never another audit's."""
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which('node') is None, reason='Node required')
SETUP = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({FormData});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(`
var original={audit_id:'older-message',application_no:'A1',business_type:'NEW',origin:'SINGLE',
 risk_level:'HIGH',computed_risk_level:'HIGH',rule_results:[],stage_results:[],summary:{risk_summary:'发现风险'}};
var saved={...original,risk_level:'LOW',human_review:{active:true,decision:'低风险',reviewer:'测试审核员',
 created_at:'2026-11-06T08:00:00Z',comment:'已核对'},summary:{risk_summary:'已人工复核：低风险。'}};
var requests=[],status={textContent:''},badge={classList:{remove(){},add(){}},querySelector(){return {textContent:''}}};
var elements={
 '.risk-selector select':{value:'低风险',disabled:false,dataset:{},closest(){return badge},addEventListener(){}},
 '.assistant-reviewer':{value:' 测试审核员 ',disabled:false},
 '.assistant-review-comment':{value:'已核对',disabled:false},
 '.assistant-review-save':{disabled:false,textContent:'保存人工结论'},
 '.assistant-review-status':status,
 '.assistant-review-form':{addEventListener(){}},
 '.assistant-view-detail':{addEventListener(){}},
};
var bubble={dataset:{auditId:'older-message',applicationNo:'A1',businessType:'NEW'},innerHTML:'',
 querySelector(selector){if(!elements[selector])throw Error('Unexpected selector '+selector);return elements[selector]}};
document={querySelectorAll:()=>[bubble]};
state.assistantAudit={...original,audit_id:'newer-message',application_no:'A2'};
state.audit={...original,audit_id:'unrelated-main',application_no:'A3'};
loadHistory=async()=>{};
fetch=async(url,options={})=>{
 requests.push({url,method:options.method||'GET',body:options.body&&JSON.parse(options.body)});
 return {ok:true,json:async()=>options.method==='POST'?{decision:'低风险'}:{result:saved,decisions:[],review_state:{}}};
};
`,context);
'''


def run_js(script):
    result = subprocess.run([shutil.which('node'), '-e', SETUP + script], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_assistant_renders_editable_risk_and_manual_review_fields():
    run_js(r'''
const html=vm.runInContext('assistantResultHtml(original)',context);
assert.match(html,/<select\b/,'The assistant risk badge must be editable');
for(const label of ['无明显风险','低风险','中风险','高风险','复核人员','保存人工结论'])assert.ok(html.includes(label),label);
const reviewed=vm.runInContext('assistantResultHtml(saved)',context);
assert.match(reviewed,/撤销人工结论/);
assert.match(reviewed,/测试审核员/);
assert.match(reviewed,/已核对/);
''')


def test_assistant_save_targets_its_message_and_reloads_saved_result():
    run_js(r'''
(async()=>{
await vm.runInContext('saveAssistantDecision(bubble,original)',context);
const requests=JSON.parse(vm.runInContext('JSON.stringify(requests)',context));
assert.deepEqual(requests[0],{url:'/api/audits/older-message/decision',method:'POST',
 body:{decision:'低风险',comment:'已核对',reviewer:'测试审核员'}});
assert.equal(requests[1].url,'/api/audits/older-message');
assert.equal(requests.filter(r=>r.method==='POST').length,1);
assert.match(vm.runInContext('bubble.innerHTML',context),/risk-LOW/);
assert.match(vm.runInContext('bubble.innerHTML',context),/撤销人工结论/);
assert.equal(vm.runInContext('state.assistantAudit.audit_id',context),'newer-message');
assert.equal(vm.runInContext('state.audit.audit_id',context),'unrelated-main');
})().catch(error=>{console.error(error);process.exitCode=1});
''')


def test_assistant_save_handles_validation_failure_and_double_submit():
    run_js(r'''
(async()=>{
vm.runInContext("elements['.risk-selector select'].value='';",context);
await vm.runInContext('saveAssistantDecision(bubble,original)',context);
assert.equal(vm.runInContext('requests.length',context),0);
assert.match(vm.runInContext('status.textContent',context),/请选择/);
vm.runInContext(`elements['.risk-selector select'].value='低风险';
 fetch=async()=>({ok:false,json:async()=>({detail:'测试保存失败'})});`,context);
await vm.runInContext('saveAssistantDecision(bubble,original)',context);
assert.match(vm.runInContext('status.textContent',context),/测试保存失败/);
assert.equal(vm.runInContext("elements['.assistant-review-save'].disabled",context),false);
assert.equal(vm.runInContext("elements['.risk-selector select'].value",context),'低风险');
vm.runInContext(`var releasePost;requests=[];fetch=(url,options={})=>{
 requests.push({url,method:options.method||'GET'});
 if(options.method==='POST')return new Promise(resolve=>{releasePost=()=>resolve({ok:true,json:async()=>({})})});
 return Promise.resolve({ok:true,json:async()=>({result:saved,decisions:[],review_state:{}})});
};`,context);
const first=vm.runInContext('saveAssistantDecision(bubble,original)',context);
assert.equal(vm.runInContext("elements['.assistant-review-save'].disabled",context),true);
await vm.runInContext('saveAssistantDecision(bubble,original)',context);
assert.equal(vm.runInContext('requests.length',context),1);
vm.runInContext('releasePost()',context);await first;
assert.equal(vm.runInContext("elements['.assistant-review-save'].disabled",context),false);
})().catch(error=>{console.error(error);process.exitCode=1});
''')


def test_assistant_review_refreshes_same_application_versions_only():
    run_js(r'''
vm.runInContext(`
var sibling={...bubble,dataset:{...bubble.dataset,auditId:'same-application-version'},innerHTML:''};
var unrelated={...bubble,dataset:{...bubble.dataset,auditId:'another-company',applicationNo:'A9'},innerHTML:'unchanged'};
document.querySelectorAll=()=>[bubble,sibling,unrelated];
fetch=async url=>{requests.push(url);return {ok:true,json:async()=>({result:{...saved,audit_id:url.split('/').pop()},review_state:{}})}};
`,context);
(async()=>{
await vm.runInContext('refreshAssistantReviews(original)',context);
assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(requests)',context)),
 ['/api/audits/older-message','/api/audits/same-application-version']);
assert.match(vm.runInContext('bubble.innerHTML',context),/risk-LOW/);
assert.match(vm.runInContext('sibling.innerHTML',context),/risk-LOW/);
assert.equal(vm.runInContext('unrelated.innerHTML',context),'unchanged');
})().catch(error=>{console.error(error);process.exitCode=1});
''')


def test_assistant_can_revoke_review_and_restore_computed_risk():
    run_js(r'''
vm.runInContext(`
elements['.risk-selector select'].value='撤销人工结论';
saved={...original,human_review:{active:false}};
`,context);
(async()=>{
await vm.runInContext('saveAssistantDecision(bubble,original)',context);
assert.equal(vm.runInContext('requests[0].body.decision',context),'撤销人工结论');
assert.match(vm.runInContext('bubble.innerHTML',context),/risk-HIGH/);
assert.doesNotMatch(vm.runInContext('bubble.innerHTML',context),/撤销人工结论/);
})().catch(error=>{console.error(error);process.exitCode=1});
''')


def test_assistant_does_not_report_save_failure_after_successful_post():
    run_js(r'''
vm.runInContext(`fetch=async(url,options={})=>{
 requests.push({url,method:options.method||'GET'});
 return {ok:options.method==='POST',json:async()=>({detail:'读取暂时失败'})};
};`,context);
(async()=>{
await vm.runInContext('saveAssistantDecision(bubble,original)',context);
assert.match(vm.runInContext('status.textContent',context),/已保存.*刷新失败/);
assert.equal(vm.runInContext("requests.filter(r=>r.method==='POST').length",context),1);
assert.equal(vm.runInContext("elements['.assistant-review-save'].disabled",context),false);
})().catch(error=>{console.error(error);process.exitCode=1});
''')
