"""设置页的展示换算、步骤条状态与密码规则提示。"""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def run_node(script: str) -> None:
    result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT,
                            capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def load_settings_context(script: str) -> str:
    return r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync('src/card_audit/static/management.js','utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/settings.js','utf8'),context);
''' + script


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_seconds_become_readable_durations_and_counts_use_thousands_separators():
    run_node(load_settings_context(r'''
assert.equal(vm.runInContext("stDuration(60)",context),'1 分钟');
assert.equal(vm.runInContext("stDuration(300)",context),'5 分钟');
assert.equal(vm.runInContext("stDuration(900)",context),'15 分钟');
assert.equal(vm.runInContext("stDuration(3600)",context),'1 小时');
assert.equal(vm.runInContext("stDuration(86400)",context),'24 小时');
assert.equal(vm.runInContext("stDuration(604800)",context),'7 天');
assert.equal(vm.runInContext("stDuration(45)",context),'45 秒');
assert.equal(vm.runInContext("stDuration(90)",context),'1.5 分钟');
for(const expression of ['0','-5','NaN','Infinity','undefined','null',"\'abc\'"]){
  assert.equal(vm.runInContext(`stDuration(${expression})`,context),'',expression);
}
assert.equal(vm.runInContext("stDurationHint(86400)",context),'= 24 小时');
assert.equal(vm.runInContext("stDurationHint('')",context),'');
assert.equal(vm.runInContext("stNumber(14580)",context),'14,580');
assert.equal(vm.runInContext("stNumber(1234567)",context),'1,234,567');
assert.equal(vm.runInContext("stNumber(0)",context),'0');
assert.equal(vm.runInContext("stNumber(1.5)",context),'1.5');
assert.equal(vm.runInContext("stNumber(undefined)",context),'—');
'''))


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_coverage_cells_are_summarised_by_state():
    run_node(load_settings_context(r'''
const coverage=[
  {business_type:'NEW',status:'已处理',enabled:true,last_success_at:'2026-12-11T00:12:00+08:00',errors:0},
  {business_type:'NEW',status:'受理中',enabled:true,last_success_at:null,errors:0},
  {business_type:'NEW',status:'已提交',enabled:true,last_success_at:'2026-12-10T00:12:00+08:00',errors:2},
  {business_type:'NEW',status:'制卡中',enabled:false,last_success_at:null,errors:0},
];
const stats=vm.runInContext(`stCoverageStats(${JSON.stringify(coverage)})`,context);
assert.deepEqual({...stats},{total:4,checked:1,pending:1,retry:1,off:1});
assert.equal(vm.runInContext(`stCoverageLabel(${JSON.stringify(stats)})`,context),'已核对 1 项 · 待重试 1 项');
assert.equal(vm.runInContext("stCoverageLabel(stCoverageStats([]))",context),'');
const clean=vm.runInContext(`stCoverageLabel(stCoverageStats(${JSON.stringify(coverage.slice(0,1))}))`,context);
assert.equal(clean,'已核对 1 项','No retry suffix when nothing needs a retry');
'''))


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_status_card_renders_numbers_coverage_bar_and_matrix_cells():
    run_node(load_settings_context(r"""
context.assert=assert;
vm.runInContext(`
const seen=new Map();
const el=selector=>{if(!seen.has(selector))seen.set(selector,{textContent:'',innerHTML:'',className:'',disabled:false,style:{}});return seen.get(selector);};
document={querySelector:el,querySelectorAll:()=>[]};
const coverage=[];
for(const business of ['NEW','REPLACE','CANCEL','CHANGE']){
  for(const status of ['已处理','受理中','已提交','制卡中','需提供介质','暂存','导入中','退单','强制办结']){
    const enabled=!['暂存','强制办结'].includes(status);
    coverage.push({business_type:business,status,enabled,last_success_at:enabled&&status!=='退单'?'2026-11-12T08:12:00+08:00':null,
      errors:business==='CANCEL'&&status==='退单'?3:0});
  }
}
const data={runtime:{state:'RUNNING',message:'正在同步',heartbeat:'2026-11-12T08:30:00+08:00',desired_running:true},
  live_enabled:true,total_applications:14580,detail_pending:312,tasks:{PENDING:41},retry_pending:2,
  current:{kind:'DETAIL',business_type:'NEW',status:'已处理',day:'2026-11-13',page:3},
  history:{start_date:'2026-09-01',total_days:98,completed_days:72,continuous_through:'2026-11-12'},
  coverage,scope_note:'范围'};
renderSyncStatus(data);
assert.ok(el('#syncMetrics').innerHTML.includes('14,580'),'Totals get separators');
assert.ok(el('#syncMetrics').innerHTML.includes('class="warn"'),'Retry pending is highlighted');
assert.ok(el('#syncMetrics').innerHTML.includes('st-bar'),'History coverage keeps a progress bar');
assert.match(el('#syncCoverageBody').innerHTML,/st-cell ok/);
assert.match(el('#syncCoverageBody').innerHTML,/st-cell wait/);
assert.match(el('#syncCoverageBody').innerHTML,/st-cell err/);
assert.match(el('#syncCoverageBody').innerHTML,/st-cell off/);
assert.ok(el('#syncCoverageBody').innerHTML.includes('待重试'));
assert.ok(!el('#syncCoverageBody').innerHTML.includes('undefined'),'No undefined placeholders');
assert.equal(el('#syncCoverageFill').style.width,'73.46938775510205%');
assert.equal(el('#syncCoverageCounts').textContent,'已核对 24 项 · 待重试 1 项');
assert.equal(el('#syncStateBadge').className,'st-pill dot sync-state sync-state-RUNNING');
assert.ok(el('#syncCurrentWork').textContent.includes('第 3 页'));
`,context);
"""))


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_deploy_steps_follow_the_existing_gates_without_adding_limits():
    run_node(r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({document:{addEventListener(){},getElementById:()=>({value:''}),querySelectorAll:()=>[]},window:{addEventListener(){}}});
vm.runInContext(fs.readFileSync('src/card_audit/static/integrations.js','utf8'),context);
const states=(hw,rt,file)=>vm.runInContext(`window.IntegrationSettings.deployStepStates(${hw},${rt},${JSON.stringify(file)}).join(',')`,context);
assert.equal(states(false,false,''),'cur,lock,lock,lock','Hardware first');
assert.equal(states(true,false,''),'done,cur,lock,lock','Runtime before the model');
assert.equal(states(true,true,''),'done,done,cur,lock','Model file before deploy');
assert.equal(states(true,true,'qwen.gguf'),'done,done,done,cur','Everything ready shows deploy as current');
''')


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_password_rule_hints_describe_the_same_rules_the_form_enforces():
    run_node(r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({document:{addEventListener(){}}});
vm.runInContext(fs.readFileSync('src/card_audit/static/auth.js','utf8'),context);
const state=(a,b,c)=>vm.runInContext(`passwordRuleState(${JSON.stringify(a)},${JSON.stringify(b)},${JSON.stringify(c)})`,context);
assert.deepEqual({...state('oldpass1','newpass1','newpass1')},{length:true,match:true,different:true});
assert.deepEqual({...state('oldpass1','newpass1','newpass2')},{length:true,match:false,different:true});
assert.deepEqual({...state('samepass','samepass','samepass')},{length:true,match:true,different:false});
assert.deepEqual({...state('','short','short')},{length:false,match:true,different:true});
assert.deepEqual({...state('','','')},{length:false,match:false,different:false},'Empty fields never satisfy a rule');
''')


@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for frontend rendering checks')
def test_settings_markup_keeps_every_control_id_and_the_tab_anchors():
    page = (ROOT / 'src/card_audit/static/index.html').read_text(encoding='utf-8')
    ids = """syncStateMessage syncStateBadge syncStart syncStop syncReconcile syncRelogin syncRetry syncRefresh
    syncMetrics syncCurrentWork syncConfigState syncSettingsForm syncStartDate syncBrowser syncAutoResume
    syncResetFrequency syncHotInterval syncWarmInterval syncRecentInterval syncRecentDays syncHistoryInterval
    syncActiveDetailInterval syncFinalDetailInterval syncResumeDays syncBusinessScope syncStatusScope
    syncRequestInterval syncPauseEvery syncPauseSeconds syncPageSize syncMaxPages syncRetryLimit
    syncSettingsFeedback syncSaveSettings syncHistorySummary syncCoverageHead syncCoverageBody
    syncReloadRecords syncRecordFrom syncRecordTo syncRecordBusiness syncRecordLevel syncRecordEpoch
    syncQueryRecords syncRecordsHead syncRecordsBody syncRecordsPager syncImportHistory
    modelActiveStatus modelFeedback localModelPane localRuntimeState localRuntimeInfo modelOffloadEvidence
    localStart localStop localForceStop localTest modelAutoStart modelRuntimeLog modelHardware modelDeployForm
    runtimeInstallState runtimePlatform runtimeBackend cannInstallHint localModelFile modelCatalogHint
    localModelName localDevice localDeviceIndexLabel localGpuIndex localDeviceIndexHint localContext
    localConcurrency localPort modelDeployButton modelTaskPanel modelTaskStatus modelTaskProgress
    modelTaskHistory cannInstallLog externalModelPane externalSavedState externalModelForm externalName
    externalModel externalUrl externalKey externalKeyState externalTimeout externalConcurrency externalHttp
    externalClearKey externalActivate
    qccFeedback qccConfigForm qccEnabled qccApiKey qccKeyState qccSecretKey qccSecretState qccTimeout
    qccMaxPages qccCacheDays qccClearKey qccClearSecret qccConfigState qccInterfaceList qccTestForm
    qccTestApi qccTestQuery qccTestResult
    accountPasswordForm currentPassword newPassword confirmPassword accountPasswordFeedback logoutButton
    saveAccountPassword""".split()
    for control in ids:
        assert f'id="{control}"' in page, control
    for tab in ('data', 'models', 'qcc', 'account'):
        assert f'data-settings-tab="{tab}"' in page, tab
        assert f'id="settings{tab.capitalize()}Tab"' in page or f'id="settings{tab}Tab"' in page, tab
    for attribute in ('data-model-source', 'data-integration-action', 'data-sync-record'):
        assert attribute in page, attribute
    assert 'settings.css' in page
    assert '#settings/${selected}' in (ROOT / 'src/card_audit/static/integrations.js').read_text(encoding='utf-8')
    assert "(data|models|qcc|account)" in (ROOT / 'src/card_audit/static/integrations.js').read_text(encoding='utf-8')
    assert page.count('st-card') >= 8, 'Cards from the preview are used'
    assert 'integration-card' not in page, 'The old integration card markup is gone'
