"""Presentation wording must preserve the evidence and incomplete-audit state."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_rule_list_switches_to_replace_and_change_without_claiming_rules_exist():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(`
var tabs=['NEW','CANCEL','REPLACE','CHANGE'].map(type=>({dataset:{rulesBusiness:type},
  classList:{toggle(name,value){this.active=value}},setAttribute(name,value){this[name]=value},
  addEventListener(name,fn){this.click=fn}}));
var panels=['NEW','CANCEL','REPLACE','CHANGE'].map(type=>({dataset:{ruleBusinessPanel:type},hidden:type!=='NEW'}));
var elements={'#rulesGrid':{innerHTML:''},'#statRules':{textContent:''}};
document={querySelector:s=>elements[s],querySelectorAll:s=>s==='[data-rules-business]'?tabs:s==='[data-rule-business-panel]'?panels:[]};
api=async()=>({version:'1',rules:[{id:'T-NEW',name:'新办测试',description:'',stage:'AGENT',business_types:['NEW'],enabled:false,implemented:false,fixed_risk:false}]});
`,context);
(async()=>{
await vm.runInContext('loadRules()',context);
const html=vm.runInContext("elements['#rulesGrid'].innerHTML",context);
for(const type of ['NEW','CANCEL','REPLACE','CHANGE']) assert.match(html,new RegExp('data-rules-business="'+type+'"'));
for(const [type,label] of [['REPLACE','补办'],['CHANGE','变更']]){
  const panel=html.match(new RegExp('<section id="rulesBusiness'+type+'"[\\s\\S]*?</section>'))?.[0] || '';
  assert.ok(panel.includes(label+'业务'));
  assert.match(panel,/暂无|待完善/,'Unspecified business rules must not be represented as active');
  assert.doesNotMatch(panel,/T-NEW/,'New-business rules must not be copied');
}
vm.runInContext('tabs[2].click()',context);
assert.equal(vm.runInContext('state.ruleBusinessType',context),'REPLACE');
assert.equal(vm.runInContext('panels[2].hidden',context),false);
assert.equal(vm.runInContext('panels[0].hidden',context),true);
vm.runInContext('tabs[3].click()',context);
assert.equal(vm.runInContext('panels[3].hidden',context),false);
assert.equal(vm.runInContext('tabs[3]["aria-pressed"]',context),'true');
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr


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
def test_batch_job_selection_scopes_results_and_export_without_hiding_other_batches():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({URLSearchParams});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(`
var testElements=new Map(),requestedUrls=[],jobButtonClick;
var jobButton={dataset:{jobId:'job-1'},addEventListener:(name,handler)=>{if(name==='click')jobButtonClick=handler}};
document={querySelector:selector=>{
    if(!testElements.has(selector))testElements.set(selector,{value:'',innerHTML:'',textContent:'',disabled:false,
        classList:{toggle(){}},setAttribute(){},removeAttribute(){},reset(){}});
    return testElements.get(selector);
},querySelectorAll:selector=>selector==='[data-job-id]'?[jobButton]:[]};
window={location:{href:''}};
api=async url=>{requestedUrls.push(url);return url.startsWith('/api/audit-jobs')
    ? {items:[{job_id:'job-1',business_type:'NEW',total:3,completed:3,failed:0,high_risk:1,
        status:'COMPLETED',created_at:'2026-09-01T00:00:00Z',filters:{},errors:[]}],total:41,page:1}
    : {items:[],total:0};};
toast=message=>{throw new Error(message);};
`,context);
(async()=>{
    await vm.runInContext('loadJobs()',context);
    const jobParams=new URL(vm.runInContext('requestedUrls.at(-1)',context),'http://localhost').searchParams;
    assert.equal(jobParams.get('page'),'1','The left batch list supports paging');
    assert.equal(jobParams.get('limit'),'20');
    assert.ok(vm.runInContext("$('#batchJobCount').textContent.includes('41')",context),'Count shows all batches, not just this page');
    assert.ok(vm.runInContext("$('#batchJobs').innerHTML.includes('job-1')",context));
    for(const status of ['COMPLETED','COMPLETED_WITH_ERRORS','INTERRUPTED']){
        vm.runInContext(`state.jobs[0].status='${status}';renderBatchJobs()`,context);
        assert.ok(!vm.runInContext("$('#batchJobs').innerHTML.includes('role=\"progressbar\"')",context),`${status} hides progress`);
        assert.ok(vm.runInContext("$('#batchJobs').innerHTML.includes('3 / 3 已完成')",context),'Completion count remains visible');
    }
    for(const status of ['PENDING','RUNNING']){
        vm.runInContext(`state.jobs[0].status='${status}';renderBatchJobs()`,context);
        assert.ok(vm.runInContext("$('#batchJobs').innerHTML.includes('role=\"progressbar\"')",context),`${status} shows progress`);
    }
    vm.runInContext("state.jobs[0].status='COMPLETED';renderBatchJobs()",context);
    vm.runInContext(`$('#batchResultQuery').value='旧筛选';$('#batchHistoryRisk').value='HIGH';
        $('#batchResultFilters').reset=()=>{$('#batchResultQuery').value='';$('#batchHistoryRisk').value='';};`,context);
    await vm.runInContext('jobButtonClick()',context);
    assert.ok(vm.runInContext("$('#batchJobs').innerHTML.includes('selected')",context));
    const selected=new URL(vm.runInContext('requestedUrls.at(-1)',context),'http://localhost').searchParams;
    assert.equal(selected.get('job_id'),'job-1','Clicking a batch restricts the right-hand results');
    assert.equal(selected.get('query'),null,'Switching batches clears prior result filters');
    assert.equal(selected.get('risk_level'),null);
    vm.runInContext(`
$('#batchResultQuery').value='右侧申请';
$('#riskBusinessType').value='NEW';
$('#riskApplicationStatus').value='已处理';
$('#riskDateFrom').value='2026-09-01';$('#riskDateTo').value='2026-09-30';
$('#batchReviewedFrom').value='2026-10-01';$('#batchReviewedTo').value='2026-10-28';
$('#batchHistoryRisk').value='HIGH';
`,context);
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
    assert.ok(vm.runInContext("$('#batchJobs').innerHTML.includes('job-1')",context),'Right-side filters do not hide the batch list');
})().catch(error=>{process.stderr.write(error.stack);process.exitCode=1;});
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_tiered_and_human_outcome_rendering():
    result=subprocess.run([shutil.which('node'),'tests/frontend_outcomes.cjs'],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_batch_result_shows_saved_hit_rule_names_and_effective_risk():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const html=vm.runInContext(`batchResultRowHtml({audit_id:'a1',application_no:'G123',company_name:'测试企业',
    business_type:'NEW',application_time:'2026-09-01T10:00:00',created_at:'2026-11-02T10:00:00',
    origin_sequence:2,audit_count:5,risk_level:'MEDIUM_HIGH',verification_status:'COMPLETE',
    stage_results:[{rule_results:[{rule_id:'N-A01',rule_name:'经办人·一人多号',status:'HIT'},
        {rule_id:'N-A02',rule_name:'经办人·一号多人',status:'NOT_HIT'}]},
        {rule_results:[{rule_id:'N-O01',rule_name:'操作员·一人多企',status:'HIT'},
        {rule_id:'N-O01',rule_name:'操作员·一人多企',status:'HIT'}]}]})`,context);
const meta=html.match(/<div class="history-result-meta">([\s\S]*?)<\/div>/)[1];
for(const part of ['G123','申请','审核','5 次']) assert.ok(meta.includes(part),part);
assert.ok(html.includes('经办人·一人多号') && html.includes('操作员·一人多企'));
assert.ok(!html.includes('经办人·一号多人'),'Non-hit rules must not appear as hits');
assert.equal((html.match(/操作员·一人多企/g)||[]).length,1,'Repeated operator findings are deduplicated');
assert.match(html,/审核意见[\s\S]*中风险/);
const reviewed=vm.runInContext(`batchResultRowHtml({audit_id:'a2',application_no:'G456',risk_level:'NONE',
    human_review:{active:true},verification_status:'COMPLETE',stage_results:[{stage:'OPERATOR',rule_results:[],
    operator_results:[{rule_results:[{rule_id:'N-O04',rule_name:'操作员·一人多号',status:'HIT'}]}]}]})`,context);
assert.ok(reviewed.includes('操作员·一人多号') && reviewed.includes('已人工复核'));
assert.match(reviewed,/审核意见[\s\S]*无明显风险/,'Manual decision determines displayed risk');
const old=vm.runInContext(`batchResultRowHtml({audit_id:'old',application_no:'G0',risk_level:'UNKNOWN',
    verification_status:'HISTORY_UNKNOWN',stage_results:[]})`,context);
assert.ok(old.includes('历史记录未提供规则明细'),'Missing historical data is not called clear');
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_rule_cards_share_one_compact_parameter_row_without_explanatory_copy():
    """Fixed and tiered rules must scan as one compact family of cards."""
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const fixed=vm.runInContext(`renderRuleCard({id:'B-A01',name:'经办人·黑名单用户',description:'经办人黑名单用户',
    enabled:true,implemented:true,fixed_risk:true,threshold:null})`,context);
const company=vm.runInContext(`renderRuleCard({id:'B-C02',name:'企业·黑名单公司',description:'企业黑名单公司',
    enabled:true,implemented:true,fixed_risk:true,threshold:null})`,context);
const area=vm.runInContext(`renderRuleCard({id:'B-C03',name:'企业地址·黑名单地区',description:'企业地址黑名单地区',
    enabled:true,implemented:true,fixed_risk:true,threshold:null})`,context);
const tiered=vm.runInContext(`renderRuleCard({id:'N-A01',name:'经办人·一人多号',description:'计数包含当前申请单',
    enabled:true,implemented:true,fixed_risk:false,threshold:{low:3,medium:5,high:10}})`,context);
for(const html of [fixed,tiered]){
    assert.ok(html.includes('rule-card-body'),'Every rule uses the same content body');
    assert.ok(html.includes('rule-parameter-row'),'Every rule uses the same parameter row');
    assert.ok(html.includes('rule-card-actions'),'Every rule uses the same aligned footer');
}
assert.ok(fixed.includes('该用户在黑名单中。') && fixed.includes('高风险'));
assert.ok(company.includes('该企业在黑名单中。'));
assert.ok(area.includes('该地区在黑名单中。'));
assert.doesNotMatch(fixed,/有效名单命中|判定为/);
assert.equal((tiered.match(/data-threshold-key=/g)||[]).length,3,'Tiered rules expose three inline values');
assert.ok(tiered.includes('保存'));
assert.doesNotMatch(tiered,/分级阈值|达到数量即进入对应风险档位|低、中、高三个阈值须依次增大/);
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_manual_risk_selector_is_at_the_result_heading_and_rule_change_is_not_a_review_prompt():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const html=vm.runInContext(`auditContentHtml({business_type:'NEW',origin:'BATCH',risk_level:'HIGH',
    rule_results:[],stage_results:[],summary:{risk_summary:'风险提示',generated_by:'rules'}},[],true,'batch')`,context);
assert.match(html,/<select id="batchDecisionSelect"/);
assert.ok(html.indexOf('batchDecisionSelect') < html.indexOf('综合辅助意见'));
assert.ok(html.indexOf('batchSaveDecision') > html.indexOf('综合辅助意见'),'Manual details belong after the result');
assert.match(html,/<label class="risk-indicator risk-HIGH risk-selector"/);
assert.doesNotMatch(html,/人工复核风险<select/);
assert.ok(html.includes('value="无异常">无明显风险</option>'));
assert.equal(vm.runInContext("reviewStateNotice({status:'RULES_CHANGED',needs_reaudit:true,message:'规则或阈值已更新'})",context),'');
const reviewed=vm.runInContext(`auditContentHtml({business_type:'NEW',origin:'SINGLE',risk_level:'NONE',computed_risk_level:'HIGH',
    human_review:{active:true,decision:'无异常',reviewer:'审核员',created_at:'2026-11-02T10:00:00Z'},
    rule_results:[],stage_results:[],summary:{risk_summary:'人工审核',generated_by:'rules'}},[],true)`,context);
assert.match(reviewed,/<section class="overall-opinion human-reviewed-opinion">/);
assert.ok(reviewed.includes('已人工复核') && reviewed.includes('审核员') && reviewed.includes('2026/11/2'));
assert.doesNotMatch(reviewed,/human-review-banner/,'Manual review and overall opinion are shown together');
assert.ok(reviewed.indexOf('human-reviewed-opinion') < reviewed.indexOf('saveDecision'),'Human review summary remains near the decision form');
vm.runInContext(`
var testClasses=new Set(['risk-HIGH']), testText={textContent:'高风险'}, changed;
var testBadge={classList:{remove:(...items)=>items.forEach(x=>testClasses.delete(x)),add:(...items)=>items.forEach(x=>testClasses.add(x))},
    querySelector:()=>testText};
var testSelect={value:'无异常',dataset:{revokeRisk:'HIGH'},selectedOptions:[{textContent:'无明显风险'}],
    closest:()=>testBadge,addEventListener:(name,handler)=>{changed=handler}};
document={querySelector:()=>testSelect};
bindRiskSelector('#batchDecisionSelect');changed();
`,context);
assert.equal(vm.runInContext('testText.textContent',context),'无明显风险');
assert.ok(vm.runInContext("testClasses.has('risk-NONE') && testClasses.has('is-pending') && !testClasses.has('risk-HIGH')",context));
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_industry_chart_uses_real_application_counts_and_shows_missing_coverage():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/charts.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const html=vm.runInContext(`industryChartHtml({industries:[{name:'制造业',applications:3,companies:2,success:2,share:75}],
  industry_coverage:{applications:4,known_applications:3,unknown_applications:1,coverage_rate:75,companies:3,unknown_companies:1}})`,context);
assert.match(html,/制造业/);
assert.match(html,/3\s*单/);
assert.match(html,/75\.00%/);
const sparse=vm.runInContext(`industryChartHtml({industries:[{name:'制造业',applications:1,companies:1,success:1}],
  industry_coverage:{applications:3294,known_applications:1,unknown_applications:3293,coverage_rate:0.03}})`,context);
assert.match(sparse,/0\.03%/,'A real but small coverage must not be displayed as zero');
assert.match(html,/待补齐/);
assert.match(html,/2\s*家/);
assert.doesNotMatch(html,/模拟|演示|制卡数量/);
const empty=vm.runInContext('industryChartHtml({industries:[],industry_coverage:{applications:0}})',context);
assert.match(empty,/暂无/);
assert.doesNotMatch(empty,/NaN|Infinity/);
const escaped=vm.runInContext(`industryChartHtml({industries:[{name:'<script>',applications:1,companies:1,success:1,share:100}],industry_coverage:{applications:1}})`,context);
assert.doesNotMatch(escaped,/<script>/);
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_industry_tab_loads_local_statistics_and_preserves_time_business_filters():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const page=fs.readFileSync('src/card_audit/static/index.html','utf8');
assert.match(page,/data-trend-mode="industry"/,'Industry is a trend tab');
assert.doesNotMatch(page,/id="industryAnalysisChart"/,'No separate industry panel remains');
const context=vm.createContext({URLSearchParams});
vm.runInContext(fs.readFileSync('src/card_audit/static/charts.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(`
var calls=0, elements={}, tabs=['time','region','industry'].map(mode=>({dataset:{trendMode:mode},
  classList:{active:mode==='time',toggle(name,active){this.active=active}},
  addEventListener(name,fn){this.click=fn}}));
for (const id of ['statsBusinessType','statsDateFrom','statsDateTo','refreshStats','generateStatsSummary','trendFilters','trendSubtitle','businessTrendChart'])
  elements['#'+id]={value:'',hidden:false,innerHTML:'',addEventListener(){}};
document={querySelector:s=>elements[s],querySelectorAll:s=>s==='[data-trend-mode]'?tabs:[]};
api=()=>{calls++;return new Promise(()=>{})};
bindChartsEvents();tabs[2].click();
`,context);
assert.equal(vm.runInContext('calls',context),1,'Industry reads the local analytics API');
assert.equal(vm.runInContext("elements['#trendFilters'].hidden",context),false);
assert.equal(vm.runInContext('tabs[2].classList.active',context),true);
for (const id of ['statsKpis','businessMixChart','statsReviewCoverage','downloadStatsPdf'])
  vm.runInContext(`elements['#${id}']={innerHTML:'',classList:{add(){}}}`,context);
vm.runInContext(`api=async()=>({overview:[],composition:[],trend:[],industries:[],industry_coverage:{applications:0},totals:{applications:0,success:0},
  review_coverage:{audited:0,applications:0,unaudited:0,unverified:0},filters:{date_from:'',date_to:''}})`,context);
(async()=>{
await vm.runInContext('renderBusinessStats()',context);
assert.match(vm.runInContext("elements['#businessTrendChart'].innerHTML",context),/暂无/,'Refreshing analytics preserves the selected industry view');
assert.doesNotMatch(vm.runInContext("elements['#businessTrendChart'].innerHTML",context),/模拟/);
vm.runInContext('tabs[0].click()',context);
assert.equal(vm.runInContext("elements['#trendFilters'].hidden",context),false);
assert.equal(vm.runInContext('tabs[0].classList.active',context),true);
})().catch(error=>{console.error(error);process.exitCode=1});
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr
