"""Presentation wording must preserve the evidence and incomplete-audit state."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_audit_presentation_preserves_pending_operators_and_cross_company_counts():
    script = r'''
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const context = vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
const pending = vm.runInContext("stageOpinionText({operator_results:[{risk_level:'UNKNOWN'}]})",context);
assert.ok(pending.includes('待') && !pending.includes('未发现'), 'An unverified operator cannot be described as clear');
const crossed = vm.runInContext("ruleConclusionHtml({rule_id:'N-O03',status:'HIT',evidence:[{count:1,company_count:1,threshold:1}]})",context);
assert.ok(!crossed.includes('含本申请单'), 'Cross-role count refers only to the other enterprise');
const skipped = vm.runInContext("stageOpinionText({applicable:false,opinion:'本申请未申请操作员卡',operator_results:[{risk_level:'UNKNOWN'}]})",context);
assert.equal(skipped,'本申请未申请操作员卡');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_rule_row_discloses_evidence_from_its_header_without_a_second_toggle():
    script = r'''
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const context = vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const html=vm.runInContext(`renderStageRuleItem({rule_id:'N-C02',rule_name:'多家公司对应同一邮寄地址',
    status:'HIT',risk_level:'HIGH',summary:'关联2家企业',evidence:[{count:2,company_count:2,threshold:2,
    related_count:1,related_applications:[{application_no:'H1',company_name:'测试关联企业',operators:[]}]}]})`,context);
const header=html.match(/<summary\b[^>]*>([\s\S]*?)<\/summary>/)[1];
assert.ok(header.indexOf('命中')<header.indexOf('N-C02'),'Hit status belongs before the rule code');
assert.ok(header.indexOf('详情')>header.indexOf('高风险'),'The details control follows the risk badge');
assert.equal((html.match(/<details\b/g)||[]).length,1,'One header should disclose all evidence');
assert.doesNotMatch(html,/<details\b[^>]*\bopen\b/,'Evidence is collapsed initially');
assert.ok(!header.includes('H1') && html.includes('H1'),'Related records stay in the disclosure body');
assert.ok(!html.includes('关联申请单'),'Do not render a separate application-count strip');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_history_detail_uses_source_sequence_and_requests_only_source_versions():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(`
var testReview={audit_id:'B1',application_no:'A',business_type:'NEW',origin:'BATCH',origin_sequence:1,
    audit_count:99,risk_level:'HIGH',rule_results:[],stage_results:[],summary:{risk_summary:'结果',generated_by:'rules'}};
var testHeader=auditContentHtml(testReview);
`,context);
assert.ok(vm.runInContext("testHeader.includes('批量第 1 次') && !testHeader.includes('99')",context));
vm.runInContext(`
var requestedUrl='',testVersionTarget={innerHTML:'',dataset:{}};
api=async url=>{requestedUrl=url;return {items:[],total:0};};
document={querySelector:()=>testVersionTarget};
`,context);
(async()=>{
    await vm.runInContext('loadAuditVersions(testReview)',context);
    assert.ok(vm.runInContext("requestedUrl.includes('origin=BATCH')",context));
})().catch(error=>{process.stderr.write(error.stack);process.exitCode=1;});
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend query checks')
def test_batch_result_filters_and_export_do_not_change_the_left_history_scope():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({URLSearchParams});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(`
var testElements=new Map(),requestedUrls=[];
document={querySelector:selector=>{
    if(!testElements.has(selector))testElements.set(selector,{value:'',innerHTML:'',textContent:'',disabled:false,
        setAttribute(){},removeAttribute(){}});
    return testElements.get(selector);
},querySelectorAll:()=>[]};
window={location:{href:''}};
api=async url=>{requestedUrls.push(url);return {items:[],total:0};};
toast=message=>{throw new Error(message);};
$('#batchHistoryQuery').value='左侧公司';
$('#batchResultQuery').value='右侧申请';
$('#riskBusinessType').value='NEW';
$('#riskApplicationStatus').value='已处理';
$('#riskDateFrom').value='2026-09-01';$('#riskDateTo').value='2026-09-30';
$('#batchReviewedFrom').value='2026-10-01';$('#batchReviewedTo').value='2026-10-28';
$('#batchHistoryRisk').value='HIGH';batchHistoryJob='job-1';
`,context);
(async()=>{
    await vm.runInContext('loadBatchHistory()',context);
    const left=new URL(vm.runInContext('requestedUrls.at(-1)',context),'http://localhost').searchParams;
    assert.equal(left.get('query'),'左侧公司');
    assert.equal(left.get('risk_level'),null,'Right risk selection must not hide left history');
    assert.equal(left.get('job_id'),null,'Right batch selection must not restrict left history');
    assert.equal(left.get('business_type'),null);
    await vm.runInContext('loadBatchResults()',context);
    const right=new URL(vm.runInContext('requestedUrls.at(-1)',context),'http://localhost').searchParams;
    for(const [key,value] of Object.entries({query:'右侧申请',business_type:'NEW',application_status:'已处理',
        date_from:'2026-09-01',date_to:'2026-09-30',reviewed_from:'2026-10-01',reviewed_to:'2026-10-28',
        risk_level:'HIGH',job_id:'job-1'}))assert.equal(right.get(key),value,key);
    vm.runInContext('exportBatchHistoryResults()',context);
    const exported=new URL(vm.runInContext('window.location.href',context),'http://localhost');
    assert.equal(exported.pathname,'/api/batch-history/export');
    right.delete('page');right.delete('page_size');
    assert.equal(exported.searchParams.toString(),right.toString(),'Export must preserve every right-side filter');
    vm.runInContext("$('#batchHistoryRisk').value='RISK'",context);
    await vm.runInContext('loadBatchResults()',context);
    const riskOnly=new URL(vm.runInContext('requestedUrls.at(-1)',context),'http://localhost').searchParams;
    assert.equal(riskOnly.get('risk_only'),'true');assert.equal(riskOnly.get('risk_level'),null);
})().catch(error=>{process.stderr.write(error.stack);process.exitCode=1;});
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr
