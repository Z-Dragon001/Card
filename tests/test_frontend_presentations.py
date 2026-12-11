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
assert.ok(html.startsWith('<tr'),'Results render as table rows');
for(const part of ['G123','测试企业','data-audit-detail="a1"','data-select-batch-audit="a1"']) assert.ok(html.includes(part),part);
assert.ok(html.includes('待人工复核'),'Medium risk without manual review waits for review');
assert.ok(html.includes('经办人·一人多号') && html.includes('操作员·一人多企'));
assert.ok(!html.includes('经办人·一号多人'),'Non-hit rules must not appear as hits');
assert.equal((html.match(/操作员·一人多企/g)||[]).length,2,'Deduplicated finding appears once in the tooltip and once for screen readers');
assert.match(html,/审核意见：中风险/);
assert.ok(html.includes('+1'),'Extra hit rules collapse into a counter');
const reviewed=vm.runInContext(`batchResultRowHtml({audit_id:'a2',application_no:'G456',risk_level:'NONE',
    human_review:{active:true},verification_status:'COMPLETE',stage_results:[{stage:'OPERATOR',rule_results:[],
    operator_results:[{rule_results:[{rule_id:'N-O04',rule_name:'操作员·一人多号',status:'HIT'}]}]}]})`,context);
assert.ok(reviewed.includes('操作员·一人多号') && reviewed.includes('已人工复核'));
assert.match(reviewed,/审核意见：无明显风险/,'Manual decision determines displayed risk');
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
const html=vm.runInContext(`industryChartHtml({industries:[{name:'制造业',applications:3,companies:2,processed:2,share:75}],
  industry_coverage:{applications:4,known_applications:3,unknown_applications:1,coverage_rate:75,companies:3,unknown_companies:1}})`,context);
assert.match(html,/制造业/);
assert.match(html,/3\s*单/);
assert.match(html,/75\.00%/);
const sparse=vm.runInContext(`industryChartHtml({industries:[{name:'制造业',applications:1,companies:1,processed:1}],
  industry_coverage:{applications:3294,known_applications:1,unknown_applications:3293,coverage_rate:0.03}})`,context);
assert.match(sparse,/0\.03%/,'A real but small coverage must not be displayed as zero');
assert.match(html,/待补齐/);
assert.match(html,/2\s*家/);
assert.doesNotMatch(html,/模拟|演示|制卡数量/);
const empty=vm.runInContext('industryChartHtml({industries:[],industry_coverage:{applications:0}})',context);
assert.match(empty,/暂无/);
assert.doesNotMatch(empty,/NaN|Infinity/);
const escaped=vm.runInContext(`industryChartHtml({industries:[{name:'<script>',applications:1,companies:1,processed:1,share:100}],industry_coverage:{applications:1}})`,context);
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
for (const id of ['bizTabs','bizFilters','bizBody','generateStatsSummary']) assert.match(page,new RegExp('id="'+id+'"'),id);
assert.doesNotMatch(page,/id="statsKpis"|id="businessMixChart"|data-trend-mode/,'The old stacked layout is gone');
const context=vm.createContext({URLSearchParams});
vm.runInContext(fs.readFileSync('src/card_audit/static/charts.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(`
var calls=[], elements={};
for (const id of ['#bizTabs','#bizFilters','#bizBody','#generateStatsSummary','#riskDrawer'])
  elements[id]={innerHTML:'',hidden:false,addEventListener(){}};
document={querySelector:s=>elements[s],querySelectorAll:()=>[]};
api=async url=>{calls.push(url);return {overview:[],trend:[],regions:[],industries:[],industry_coverage:{applications:0},other_provinces:{applications:0},
  unresolved_region:{applications:0},totals:{applications:0,processed:0},filters:{date_from:'2025-12-08',date_to:'2026-12-08',business_type:null}}};
`,context);
(async()=>{
await vm.runInContext('renderBusinessStats()',context);
assert.equal(vm.runInContext('calls.length',context),1,'The page reads the local analytics API');
assert.equal(vm.runInContext("elements['#bizFilters'].hidden",context),true,'Overview has no filter bar');
vm.runInContext("bizState.tab='industry';bizDraw()",context);
assert.equal(vm.runInContext("elements['#bizFilters'].hidden",context),false,'Industry keeps the business and date filters');
assert.match(vm.runInContext("elements['#bizFilters'].innerHTML",context),/data-biz-type="NEW"[\s\S]*data-biz-range="365"[\s\S]*value="2025-12-08"/);
assert.match(vm.runInContext("elements['#bizBody'].innerHTML",context),/暂无/,'Industry view renders from the same response');
vm.runInContext("bizState.type='NEW';bizState.from='2026-11-01';bizState.to='2026-12-08'",context);
assert.match(vm.runInContext('statsFilters().toString()',context),/business_type=NEW&date_from=2026-11-01&date_to=2026-12-08/);
})().catch(error=>{console.error(error);process.exitCode=1});
'''
    result=subprocess.run([shutil.which('node'),'-e',script],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr


SINGLE_RESULT_FIXTURE = r'''
const related=(n,cur)=>Array.from({length:n},(_,i)=>({application_no:i===0?'XB001':'XB00'+(i+1),application_status:'已处理',
    application_time:'2026-11-01T10:00:00',company_name:'公司'+i,unified_social_credit_code:'USC'+i,company_address:'地址'+i,
    agent_name:'王建国',agent_id:'4205',agent_phone:'138',legal_person_name:'陈海涛',legal_person_id:'4201',legal_person_phone:'139',
    operators:[{name:'张敏',person_id:'4205',phone:'136'}],is_current:i===0}));
const hitA03={rule_id:'N-A03',rule_name:'经办人·一人多企',status:'HIT',risk_level:'HIGH',summary:'经办人关联多家企业',
    evidence:[{count:11,company_count:11,threshold:10,thresholds:{low:3,medium:5,high:10},related_applications:related(3)}]};
const missA01={rule_id:'N-A01',rule_name:'经办人·一人多号',status:'NOT_HIT',risk_level:'NONE',summary:'未命中',evidence:[]};
const opHit={rule_id:'N-O01',rule_name:'操作员·一人多企',status:'HIT',risk_level:'MEDIUM_HIGH',summary:'操作员关联多家企业',subject_ref:'operator:1',
    evidence:[{count:6,company_count:6,threshold:5,related_applications:related(2)}]};
const result={audit_id:'a1',application_no:'XB001',business_type:'NEW',origin:'SINGLE',risk_level:'HIGH',
    summary:{risk_summary:'需重点核查经办人关联企业',generated_by:'rule'},
    stage_results:[
      {stage:'AGENT',stage_name:'经办人审核',applicable:true,risk_level:'HIGH',opinion:'',rule_results:[hitA03,missA01],operator_results:[]},
      {stage:'COMPANY',stage_name:'公司审核',applicable:true,risk_level:'NONE',opinion:'',rule_results:[{rule_id:'N-C01',rule_name:'法人·一人多企',status:'NOT_HIT',risk_level:'NONE',summary:'',evidence:[]}],operator_results:[]},
      {stage:'OPERATOR',stage_name:'操作员审核',applicable:true,risk_level:'MEDIUM_HIGH',opinion:'',rule_results:[opHit],
       operator_results:[{sequence:1,name:'张敏',person_id:'4205',risk_level:'MEDIUM_HIGH',opinion:'',rule_results:[opHit]}]}]};
'''


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_single_review_lists_only_hit_rules_by_stage_with_related_details():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
''' + SINGLE_RESULT_FIXTURE + r'''
context.result=result;
const html=vm.runInContext('singleResultHtml(result,[],null)',context);
assert.ok(html.includes('经办人审核') && html.includes('操作员审核'),'Stages with hits are listed');
assert.ok(!html.includes('<h3>公司审核'),'Stages without hits are not listed');
assert.ok(!html.includes('N-A01') && !html.includes('N-C01'),'Non-hit rules never appear');
assert.equal((html.match(/class="hit-rule"/g)||[]).length,2,'One expandable row per hit rule');
assert.ok(html.includes('命中 1 项'));
assert.ok(html.includes('操作员1 · 张敏'),'Operator rules are grouped under the operator');
assert.ok(html.includes('关联企业 <b>11</b> 家 · 阈值 ≥ 10'),'Row shows count and threshold');
assert.ok(html.includes('查看关联详情'));
assert.ok(html.includes('current-evidence-row') && html.includes('XB001'),'Related applications mark the current one');
assert.ok(html.includes('concl-HIGH') && html.includes('高风险'),'Conclusion card shows effective risk');
assert.ok(!html.includes('已执行的审核规则未命中任何风险'));
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_single_review_never_calls_unfinished_checks_clear():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
context.pending={business_type:'NEW',risk_level:'UNKNOWN',summary:{risk_summary:'尚有核验未完成'},stage_results:[
  {stage:'COMPANY',stage_name:'公司审核',applicable:true,risk_level:'UNKNOWN',opinion:'',operator_results:[],
   rule_results:[{rule_id:'N-C08',rule_name:'企业登记与经营司法风险',status:'NOT_EVALUATED',risk_level:'UNKNOWN',summary:'本次未执行企业核验',evidence:[]}]}]};
context.clear={business_type:'NEW',risk_level:'NONE',summary:{risk_summary:'无异常'},stage_results:[
  {stage:'AGENT',stage_name:'经办人审核',applicable:true,risk_level:'NONE',opinion:'',operator_results:[],
   rule_results:[{rule_id:'N-A01',rule_name:'x',status:'NOT_HIT',risk_level:'NONE',summary:'',evidence:[]}]}]};
const pending=vm.runInContext('singleResultHtml(pending,[],null)',context);
assert.ok(pending.includes('待核验') && pending.includes('本次未执行企业核验'));
assert.ok(!pending.includes('已执行的审核规则未命中任何风险'),'Unfinished checks are not described as clear');
const clear=vm.runInContext('singleResultHtml(clear,[],null)',context);
assert.ok(clear.includes('已执行的审核规则未命中任何风险') && !clear.includes('hit-rule'));
const human=vm.runInContext(`singleResultHtml({...clear,risk_level:'LOW',human_review:{active:true,decision:'低风险',reviewer:'张三',created_at:'2026-12-04T10:00:00',comment:'已核实'}},[],null)`,context);
assert.ok(human.includes('已人工复核') && human.includes('已核实') && human.includes('人工结论'));
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_single_review_shows_a_short_labelled_summary_inside_the_conclusion_card():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const hit={rule_id:'N-A03',rule_name:'经办人·一人多企',status:'HIT',risk_level:'HIGH',summary:'s',evidence:[]};
const base={business_type:'NEW',risk_level:'HIGH',stage_results:[{stage:'AGENT',stage_name:'经办人审核',applicable:true,rule_results:[hit],operator_results:[]}]};
context.llm={...base,summary:{risk_summary:'模型认为需核查经办人',key_findings:['不应展示的长列表'],suggested_actions:['不应展示'],generated_by:'llm:qwen'}};
context.rules={...base,summary:{risk_summary:'命中1项风险规则',generated_by:'rules'}};
context.fallback={...base,summary:{risk_summary:'命中1项风险规则',generated_by:'rules:model_fallback'}};
context.none={...base,summary:{risk_summary:'',generated_by:'rules'}};
context.manual={...base,human_review:{active:true,decision:'低风险',reviewer:'张三',created_at:'2026-12-04T10:00:00',comment:''},summary:{risk_summary:'模型摘要',generated_by:'llm:qwen'}};
const llm=vm.runInContext('singleResultHtml(llm,[],null)',context);
assert.ok(llm.indexOf('class="ai-bar') > llm.indexOf('class="concl ') && llm.indexOf('class="ai-bar') < llm.indexOf('hit-group'),'Summary sits inside the conclusion card, above the rule groups');
assert.ok(llm.includes('<em>AI 摘要</em>') && llm.includes('模型认为需核查经办人'));
assert.ok(!llm.includes('不应展示'),'Only the one-line summary is shown');
const rules=vm.runInContext('singleResultHtml(rules,[],null)',context);
assert.ok(rules.includes('<em>审核摘要</em>') && !rules.includes('AI 摘要'),'Rule text is never labelled as AI');
assert.ok(vm.runInContext('singleResultHtml(fallback,[],null)',context).includes('模型调用失败'),'Fallback reason is available as a tooltip');
assert.ok(!vm.runInContext('singleResultHtml(none,[],null)',context).includes('ai-bar'));
assert.ok(!vm.runInContext('singleResultHtml(manual,[],null)',context).includes('ai-bar'),'A human conclusion replaces the machine summary');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_batch_detail_dialog_uses_review_layout_with_navigation_and_decision_bar():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
''' + SINGLE_RESULT_FIXTURE + r'''
context.result={...result,origin:'BATCH',company_name:'测试公司',application_status:'已处理',created_at:'2026-12-04T10:00:00'};
vm.runInContext("batchVisibleRows=[{audit_id:'x0'},{audit_id:'a1'},{audit_id:'x2'}]",context);
const head=vm.runInContext("auditDialogHeadHtml(result,true,auditDialogNav('a1'))",context);
assert.ok(head.includes('XB001') && head.includes('测试公司') && head.includes('历史批量审核'));
assert.ok(head.includes('modalAuditVersionSelect') && head.includes('2 / 3'),'Shows position inside the current page');
assert.ok(!/id="auditDialogPrev"[^>]*disabled/.test(head) && !/id="auditDialogNext"[^>]*disabled/.test(head),'Middle row can go both ways');
const first=vm.runInContext("auditDialogHeadHtml(result,true,auditDialogNav('x0'))",context);
assert.ok(/id="auditDialogPrev"[^>]*disabled/.test(first),'First row has no previous');
const last=vm.runInContext("auditDialogHeadHtml(result,true,auditDialogNav('x2'))",context);
assert.ok(/id="auditDialogNext"[^>]*disabled/.test(last),'Last row has no next');
const stray=vm.runInContext("auditDialogHeadHtml(result,true,auditDialogNav('missing'))",context);
assert.ok(!stray.includes('audit-dialog-pos'),'No position shown for a record that is not on this page');
const single=vm.runInContext("auditDialogHeadHtml({...result,origin:'SINGLE'},false,auditDialogNav('a1'))",context);
assert.ok(single.includes('实时辅助审核') && !single.includes('auditDialogPrev'),'Real-time records are read-only with no list navigation');
const bar=vm.runInContext("auditDialogDecisionHtml(result)",context);
for(const id of ['batchDecisionSelect','batchDecisionComment','batchDecisionReviewer','batchSaveDecision','batchSaveDecisionNext'])assert.ok(bar.includes(id),id);
assert.ok(!bar.includes('撤销人工结论'),'Revoke is only offered after a human conclusion exists');
assert.ok(vm.runInContext("auditDialogDecisionHtml({...result,human_review:{active:true}})",context).includes('撤销人工结论'));
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_rule_card_shows_units_dirty_state_and_threshold_problems():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const rule="{id:'N-A03',name:'经办人·一人多企',description:'同一经办人办理多家企业',enabled:true,implemented:true,fixed_risk:false,threshold:{low:3,medium:5,high:10}}";
const clean=vm.runInContext(`renderRuleCard(${rule})`,context);
assert.ok(clean.indexOf('rule-code')<clean.indexOf('<h4')&&clean.indexOf('<h4')<clean.indexOf('data-rule-toggle'),'Code, title and switch share one row');
assert.ok(clean.includes('<em>家</em>'),'One-person-many-companies counts companies');
assert.ok(/data-save-threshold="N-A03"[^>]*hidden/.test(clean),'Save stays hidden until something changes');
assert.ok(!clean.includes('rule-invalid'));
assert.ok(vm.runInContext("renderRuleCard({...("+rule+"),id:'N-A01'})",context).includes('<em>个</em>'));
assert.ok(vm.runInContext("renderRuleCard({...("+rule+"),id:'N-A02'})",context).includes('<em>人</em>'));
vm.runInContext("ruleDrafts.set('N-A03',{low:3,medium:6,high:12})",context);
const dirty=vm.runInContext(`renderRuleCard(${rule})`,context);
assert.ok(dirty.includes('rule-save-state dirty')&&dirty.includes('未保存'));
assert.ok(!/data-save-threshold="N-A03"[^>]*hidden/.test(dirty)&&!/data-save-threshold="N-A03"[^>]*disabled/.test(dirty),'Valid edits can be saved');
vm.runInContext("ruleDrafts.set('N-A03',{low:5,medium:5,high:10})",context);
const bad=vm.runInContext(`renderRuleCard(${rule})`,context);
assert.ok(bad.includes('rule-invalid')&&bad.includes('须满足'),'Invalid thresholds are flagged with the reason');
assert.ok(/data-save-threshold="N-A03"[^>]*disabled/.test(bad),'Invalid thresholds cannot be saved');
vm.runInContext("ruleDrafts.clear()",context);
const fixed=vm.runInContext("renderRuleCard({id:'B-A01',name:'经办人·黑名单用户',description:'x',enabled:true,implemented:true,fixed_risk:true,threshold:null})",context);
assert.ok(fixed.includes('固定高风险')&&fixed.includes('由风险名单自动判定')&&!fixed.includes('data-save-threshold'));
const ext=vm.runInContext("renderRuleCard({id:'N-C08',name:'企业登记与经营司法风险',executor:'enterprise_risk',description:'x',fixed_risk:true,implemented:true,enabled:true})",context);
assert.ok(ext.includes('审核时查询企查查，任一风险命中'));
const pending=vm.runInContext("renderRuleCard({id:'C-01',name:'制卡后短期内申请注销',description:'x',enabled:false,implemented:false,fixed_risk:false})",context);
assert.ok(pending.includes('待完善')&&pending.includes('当前暂不参与审核')&&/data-rule-toggle="C-01"[^>]*disabled/.test(pending));
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_risk_list_renders_rows_empty_states_and_escapes_data():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const row="{id:'r1',subject:'<b>张三</b>',category:'经办人',identifier:'4201',reason:'因虚假申报被列入',enabled:true,updated_at:'2026-12-04T13:49:00'}";
const html=vm.runInContext(`riskRowHtml(${row})`,context);
assert.ok(!html.includes('<b>张三</b>')&&html.includes('&lt;b&gt;'),'Subject is escaped');
assert.ok(html.includes('data-risk-toggle="r1"')&&html.includes('checked')&&html.includes('data-edit-risk="r1"')&&html.includes('data-delete-risk="r1"'));
assert.ok(html.includes('12-04 13:49')&&html.includes('risk-category'));
const off=vm.runInContext(`riskRowHtml({...${row},enabled:false,category:'',reason:''})`,context);
assert.ok(off.includes('risk-row-off')&&!/data-risk-toggle="r1"[^>]*checked/.test(off),'Disabled entries are dimmed and unchecked');
assert.ok(off.includes('risk-muted'),'Missing category shows a quiet dash');
const meta="riskTabMeta.USER";
const table=vm.runInContext(`riskTableHtml({all_count:1,items:[${row}]},${meta})`,context);
assert.ok(table.includes('<table class="risk-table">')&&table.includes('证件号（支持护照）'));
const empty=vm.runInContext(`riskTableHtml({all_count:0,items:[]},${meta})`,context);
assert.ok(empty.includes('用户黑名单还是空的')&&empty.includes('data-risk-action="add"')&&empty.includes('data-risk-action="upload"'));
const filtered=vm.runInContext(`riskTableHtml({all_count:3,items:[]},${meta})`,context);
assert.ok(filtered.includes('没有符合条件的记录')&&!filtered.includes('data-risk-action'),'A filter with no hits is not an empty list');
assert.ok(vm.runInContext("riskTableHtml({all_count:1,items:[]},riskTabMeta.REGION)",context).includes('没有符合条件'));
assert.ok(vm.runInContext("riskTableHtml({all_count:1,items:[{id:'x',subject:'a',enabled:true}]},riskTabMeta.REGION)",context).includes('地区编码（可选）'));
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_business_trend_uses_processed_and_colours_each_business_when_all_are_shown():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/charts.js','utf8'),context);
const by=(n,r,c,h)=>({NEW:{applications:n,processed:n-1},REPLACE:{applications:r,processed:r},CANCEL:{applications:c,processed:0},CHANGE:{applications:h,processed:h}});
context.all={filters:{business_type:null},totals:{applications:14,processed:9},
  trend:[{month:'2026-09',applications:10,processed:6,by_business:by(5,2,2,1)},{month:'2026-10',applications:4,processed:3,by_business:by(2,1,0,1)}]};
const html=vm.runInContext('renderTimeChart(all)',context);
assert.ok(!html.includes('成功办理'),'No make-card "success" wording remains');
assert.ok(/已处理<\/small><b>9/.test(html)&&/申请量<\/small><b>14/.test(html),'Summary totals use 已处理');
assert.ok(html.includes('2026-09<span>10 张')||html.includes('申请最多的月份'),'Peak month is shown');
for(const colour of ['#175cd3','#0b9488','#d98b23','#8b62c7']) assert.ok(html.includes(colour),'Business colour '+colour);
for(const name of ['新办','补办','注销','变更']) assert.ok(html.includes(name+'</span>'),'Legend lists '+name);
assert.ok(html.includes('新办 5、补办 2、注销 2、变更 1')&&html.includes('已处理 6 张'),'Tooltip breaks the month down by business');
assert.equal((html.match(/opacity="0.5"/g)||[]).length,6,'Light (已处理) segments: zero-height ones are not drawn');
assert.equal((html.match(/opacity="1"/g)||[]).length,7,'Solid (申请量) segments');
context.single={...JSON.parse(JSON.stringify(context.all)),filters:{business_type:'CANCEL'}};
const one=vm.runInContext('renderTimeChart(single)',context);
assert.ok(one.includes('#d98b23')&&!one.includes('#0b9488')&&!one.includes('<span class="sepv">'),'A single business uses only its own colour and no business legend');
context.empty={filters:{business_type:null},totals:{applications:0,processed:0},trend:[{month:'2026-09',applications:0,processed:0,by_business:by(0,0,0,0)}]};
assert.ok(vm.runInContext('renderTimeChart(empty)',context).includes('暂无业务申请'));
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_overview_shows_today_applications_not_daily_average():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/charts.js','utf8'),context);
const row=(k,l,a,t)=>({business_type:k,label:l,applications:a,completed:a-1,completion_rate:50,high_risk:0,today_applications:t});
context.data={overview:[row('NEW','新办',10,3),row('REPLACE','补办',5,0),row('CANCEL','注销',4,1),row('CHANGE','变更',2,0)]};
const html=vm.runInContext('bizOverviewHtml(data)',context);
assert.ok(html.includes('今日申请')&&!html.includes('平均每日申请')&&!html.includes('日均'));
assert.ok(!html.includes('成功办理'));
const card=html.match(/<h4>今日申请<\/h4>[\s\S]*?<\/article>/)[0];
assert.ok(/4<small>张/.test(card),'Today total is the sum of the four businesses');
assert.deepEqual([...card.matchAll(/<\/i>(\S+) <b>(\d+)<\/b>/g)].map(m=>m[1]+m[2]),['新办3','补办0','注销1','变更0']);
assert.ok(html.includes('<h4>已处理</h4>')&&html.includes('分业务明细'),'The 已处理 card and the per-business table are present');
assert.ok(!/高风险|审核覆盖/.test(html.replace(/风险分析/g,'').replace(/（高风险、审核覆盖、快闪型、三异）/,'')),'Risk figures moved to 风险分析');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_a_conclusion_that_is_no_longer_carried_is_labelled_not_hidden():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const hit={rule_id:'N-A03',rule_name:'经办人·一人多企',status:'HIT',risk_level:'HIGH',summary:'s',evidence:[]};
const base={business_type:'NEW',risk_level:'HIGH',summary:{risk_summary:'命中1项',generated_by:'rules'},stage_results:[{stage:'AGENT',stage_name:'经办人审核',applicable:true,rule_results:[hit],operator_results:[]}]};
context.stale={...base,human_review:{active:false,stale:true,previous_decision:'低风险',message:'规则更新后命中情况与人工复核时不同，原人工结论（低风险）不再沿用，请重新认定。'}};
const html=vm.runInContext('singleResultHtml(stale,[],null)',context);
assert.ok(html.includes('待重新认定')&&html.includes('原人工结论（低风险）不再沿用'),'The reviewer is told why the old conclusion is not shown');
assert.ok(html.includes('concl-HIGH'),'The card shows the machine result, not the old human one');
assert.ok(!html.includes('已人工复核'));
assert.ok(vm.runInContext("historyItemHtml({audit_id:'a',application_no:'N',business_type:'NEW',audit_count:1,created_at:'2026-12-01T00:00:00',risk_level:'HIGH',human_review:{stale:true}},'SINGLE','')",context).includes('待重新认定'));
assert.deepEqual({...vm.runInContext("batchResultStatus({risk_level:'HIGH',human_review:{stale:true}})",context)},{cls:'warn',text:'待重新认定'});
assert.equal(vm.runInContext("batchResultStatus({risk_level:'LOW',verification_status:'COMPLETE',human_review:{active:true}})",context).text,'已人工复核');
assert.ok(vm.runInContext("reviewStateNotice({redetermine:true,message:'请重新认定'})",context).includes('待重新认定'));
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_batch_card_shows_the_pause_reason_and_a_continue_button_only_when_something_is_left():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const page=fs.readFileSync('src/card_audit/static/index.html','utf8');
for (const id of ['batchEnterpriseCheck','batchEnterpriseCost','batchConfirmCount','batchConfirmChips','batchCostCalls','batchCostApps','batchCostPer','batchEnterpriseOff']) assert.ok(page.includes('id="'+id+'"'),id);
const context=vm.createContext({URLSearchParams});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const els={};const el=id=>els[id]||(els[id]={innerHTML:'',classList:{toggle(){}},setAttribute(){},textContent:''});
context.document={querySelector:s=>el(s),querySelectorAll:()=>[]};
context.$=s=>el(s);context.$$=()=>[];
const job=(o)=>({job_id:'J'+Math.random(),business_type:'NEW',total:10,completed:4,failed:0,high_risk:0,status:'PAUSED_ACCOUNT',created_at:'2026-12-11T01:00:00',
  filters:{},errors:[],pending_nos:['a','b','c'],unverified_nos:['d'],pause_reason:'quota',pause_message:'',...o});
const render=(jobs)=>{context.state={jobs};vm.runInContext('state.jobs='+JSON.stringify(jobs)+';renderBatchJobs()',context);return els['#batchJobs'].innerHTML;};
let html=render([job({})]);
assert.ok(html.includes('已暂停')&&html.includes('<b>企查查余额或调用次数不足</b>'),'paused, with the reason in words');
assert.ok(html.includes('data-resume-job')&&html.includes('继续审核剩余 4 张'),'continue button with the number left (3 not started + 1 unverified)');
assert.ok(html.includes('已审核完成的申请单不会重复调用'));
html=render([job({status:'COMPLETED',pending_nos:[],unverified_nos:[],pause_reason:''})]);
assert.ok(!html.includes('data-resume-job'),'a finished job has nothing to continue');
html=render([job({status:'INTERRUPTED',pause_reason:'',unverified_nos:[]})]);
assert.ok(html.includes('data-resume-job')&&html.includes('服务重启时任务中断')&&html.includes('剩余 3 张未审核'),'an interrupted job can continue too');
html=render([job({status:'INTERRUPTED',pending_nos:[],unverified_nos:[],pause_reason:''})]);
assert.ok(!html.includes('data-resume-job'),'interrupted with nothing left: nothing to continue');
html=render([job({pause_reason:'permission'})]);assert.ok(html.includes('密钥无效'));
html=render([job({pause_reason:'<img src=x>',pause_message:'<script>'})]);assert.ok(!html.includes('<img src=x>')&&!html.includes('<script>'),'unknown reasons are escaped');
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_batch_confirm_dialog_shows_scope_and_cost_and_hides_cost_without_the_enterprise_check():
    script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({URLSearchParams});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const els={};
const el=id=>els[id]||(els[id]={innerHTML:'',textContent:'',hidden:false,checked:true,disabled:false,classList:{on:null,toggle(n,v){this[n]=v}}});
context.document={querySelector:s=>el(s),querySelectorAll:()=>[]};
vm.runInContext(`batchFilterTotal=5461;pendingBatch={business_type:'NEW',application_status:'',date_from:'2026-09-01',date_to:null,query:''}`,context);
vm.runInContext('batchConfirmSummary()',context);
assert.equal(els['#batchCostCalls'].innerHTML,'21,844<i>次</i>','5,461 x 4 calls');
assert.equal(els['#batchCostApps'].innerHTML,'5,461<i>张</i>');
assert.equal(els['#batchEnterpriseCost'].hidden,false);assert.equal(els['#batchEnterpriseTip'].hidden,false);assert.equal(els['#batchEnterpriseOff'].hidden,true);
assert.ok(els['#batchEnterpriseHint'].textContent.includes('每张申请单约 4 次调用'));
els['#batchEnterpriseCheck'].checked=false;
vm.runInContext('batchConfirmSummary()',context);
assert.equal(els['#batchEnterpriseCost'].hidden,true,'no cost block when nothing is called');
assert.equal(els['#batchEnterpriseOff'].hidden,false,'says that the enterprise rules will show as pending');
assert.equal(els['#batchEnterpriseOption'].classList.on,false);
vm.runInContext(`pendingBatch={business_type:'REPLACE'}`,context);els['#batchEnterpriseCheck'].checked=true;
vm.runInContext('batchConfirmSummary()',context);
assert.equal(els['#batchEnterpriseCheck'].checked,false,'the enterprise check never applies outside 新办');
assert.equal(els['#batchEnterpriseCheck'].disabled,true);assert.equal(els['#batchEnterpriseOff'].hidden,true);
assert.ok(els['#batchEnterpriseHint'].textContent.includes('只适用于新办'));
'''
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr
