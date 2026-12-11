"""Risk analytics page: the render functions fed with real API responses (tests/fixtures/risk_api_samples.json)."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRELUDE = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({URLSearchParams});
for (const f of ['management.js','charts.js','risk.js']) vm.runInContext(fs.readFileSync('src/card_audit/static/'+f,'utf8'),context);
vm.runInContext(fs.readFileSync('src/card_audit/static/app.js','utf8').replace(/\ninit\(\);\s*$/, '\n'),context);
const S=JSON.parse(fs.readFileSync('tests/fixtures/risk_api_samples.json','utf8'));
context.S=S;
const run=code=>vm.runInContext(code,context);
const state=(patch)=>run('Object.assign(riskState,'+JSON.stringify(patch)+')');
state({today:'2026-12-07'});
'''


def node(script):
    if 'await ' in script:
        script = '(async()=>{' + script + '})().catch(e=>{console.error(e);process.exit(1)});'
    if not shutil.which('node'):
        pytest.skip('Node is needed for frontend rendering checks')
    result = subprocess.run([shutil.which('node'), '-e', PRELUDE + script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr


def test_overview_has_four_cards_nine_columns_and_explains_every_indicator():
    node(r'''
const html=run('riskOverviewHtml(S.overview)');
const titles=[...html.matchAll(/<h4>([^<]*)/g)].map(m=>m[1].trim());
assert.deepEqual(titles,['高风险申请单','审核覆盖','快闪型企业','三异企业'],'The 待重新认定 card was removed at the users request');
assert.ok(!html.includes('待重新认定'),'No 待重新认定 card or column remains');
assert.equal((html.match(/<th[ >]/g)||[]).length,9,'nine columns after 待重新认定 was removed');
for (const label of ['新办','补办','注销','变更']) assert.ok(html.includes(label+'</td>'),label);
for (const word of ['每张申请单取最新一次完成的审核结论','不看人工结论','人工复核后改成了非高风险','不能当作没有风险']) assert.ok(html.includes(word),'tooltip: '+word);
assert.ok(html.includes('data-risk-go="flash"')&&html.includes('data-risk-go="three"'),'the two special cards open their pages');
const t=S.overview.totals;
assert.ok(html.includes('规则初判 <b>'+t.computed_high_risk+'</b>')&&html.includes('人工改判 <b>'+t.human_downgraded_from_high+'</b>'));
// an application count that is only zero must not read as "no problem": the coverage card says what is unaudited
assert.ok(html.includes('未审核 <b>'+t.unaudited+'</b>'));
const withReasons=JSON.parse(JSON.stringify(S.overview));withReasons.totals.reaudit_breakdown={RULES_CHANGED:4,REDETERMINE:2};
const reasons=run('riskOverviewHtml('+JSON.stringify(withReasons)+')');
assert.ok(reasons.includes('规则或阈值更新</b>4')&&reasons.includes('人工结论待重新认定</b>2'),'re-audit reasons are broken down');
assert.ok(!html.includes('需复审的原因')||S.overview.totals.reaudit_breakdown&&Object.keys(S.overview.totals.reaudit_breakdown).length,'no empty reasons line');
''')


def test_flash_page_warns_when_the_rate_rests_on_thin_coverage():
    node(r'''
state({flash:{since:'2026-01-01',sinceRange:'',T:180,basis:'cancel',state:'FLASH',src:'ALL',q:'',page:1}});
const s=S.flash_summary;
const calm=run('flashBodyHtml(S.flash_summary,S.flash_trend_cancel,S.flash_distribution)');
assert.ok(s.coverage.rate_reliable&&!calm.includes('覆盖不足')&&!calm.includes('cov warn'),'well covered: no warning');
assert.ok(calm.includes('分母：已满观察期且可判定的 <b>'+s.decidable+'</b> 家')&&calm.includes('补查企业状态…'));
const thin=JSON.parse(JSON.stringify(s));thin.coverage.rate_reliable=false;thin.coverage.qcc_checked_rate=0.37;
const warned=run('flashBodyHtml('+JSON.stringify(thin)+',S.flash_trend_cancel,S.flash_distribution)');
assert.ok(warned.includes('覆盖不足 · 仅供参考'),'a rate built on little data is labelled');
assert.ok(warned.includes('class="cov warn"')&&warned.includes('核验仅覆盖 37%'));
const empty=JSON.parse(JSON.stringify(s));empty.flash_rate=null;empty.decidable=0;empty.counts.flash=0;
assert.ok(run('flashBodyHtml('+JSON.stringify(empty)+',S.flash_trend_cancel,S.flash_distribution)').includes('<div class="n">—<small>%</small>'),'no judgeable company shows a dash, not 0%');
''')


def test_flash_charts_draw_every_month_and_the_threshold_line():
    node(r'''
state({flash:{since:'2026-01-01',sinceRange:'',T:180,basis:'cancel',state:'FLASH',src:'ALL',q:'',page:1}});
const cancel=run('flashTrendHtml(S.flash_trend_cancel,S.flash_summary)');
assert.equal((cancel.match(/class="g"/g)||[]).length,S.flash_trend_cancel.items.length,'one bar per month');
assert.ok(cancel.includes('按注销发生时间')&&cancel.includes('快闪注销'));
state({flash:{since:'2026-01-01',sinceRange:'',T:180,basis:'start',state:'FLASH',src:'ALL',q:'',page:1}});
const start=run('flashTrendHtml(S.flash_trend_start,S.flash_summary)');
assert.ok(start.includes('按新办申请时间')&&start.includes('观察期内')&&start.includes('已注销·超阈值')&&start.includes('待核验'));
const hist=run('flashHistogramHtml(S.flash_distribution)');
assert.equal((hist.match(/class="g"/g)||[]).length,S.flash_distribution.bins.length);
assert.ok(hist.includes('阈值 180')&&hist.includes('stroke-dasharray'));
const tight=JSON.parse(JSON.stringify(S.flash_distribution));tight.bins.forEach(b=>b.count=0);
assert.ok(run('flashHistogramHtml('+JSON.stringify(tight)+')').includes('<svg'),'an empty distribution still renders');
''')


def test_flash_rows_show_both_sources_and_never_inject_markup():
    node(r'''
const rows=run('flashRowsHtml(S.flash_companies.items)');
for (const label of ['快闪型','观察期内','待核验','已注销·超阈值','正常','数据异常']) assert.ok(rows.includes(label),label);
assert.ok(rows.includes('注销单')&&rows.includes('企查查'),'both judgement sources are named');
assert.ok(rows.includes('未核验')&&rows.includes('日期缺失')&&rows.includes('无注销单'));
const evil=JSON.parse(JSON.stringify(S.flash_companies.items.slice(0,1)));
evil[0].company_name='<img src=x onerror=alert(1)>';evil[0].credit_code='"><script>x</script>';
const safe=run('flashRowsHtml('+JSON.stringify(evil)+')');
assert.ok(!safe.includes('<img')&&!safe.includes('<script>')&&safe.includes('&lt;img'));
assert.ok(run('flashRowsHtml([])').includes('没有符合条件的企业'));
''')


def test_three_anomaly_page_reports_coverage_before_counts():
    node(r'''
state({three:{range:'ytd',from:'2026-01-01',to:'2026-12-07',mode:'app',types:[],q:'',page:1}});
run('riskState.three.types=new Set()');
const html=run('threeBodyHtml(S.three_summary,S.three_trend.items)');
const s=S.three_summary;
assert.ok(s.coverage_rate<0.5);
assert.ok(html.includes('class="cov warn"'),'coverage under half is flagged');
assert.ok(html.indexOf('企业核验覆盖')<html.indexOf('三异申请单'),'coverage comes first');
assert.ok(html.includes('登记状态为「注销」不属于三异'),'the boundary with 快闪 is stated');
assert.equal((html.match(/class="g"/g)||[]).length,S.three_trend.items.length);
for (const label of ['经营异常','失信核查','被执行核查','仅失信核查','命中两类']) assert.ok(html.includes(label),label);
const rows=run('threeRowsHtml(S.three_applications.items)');
assert.ok(rows.includes('失信核查 1')&&rows.includes('被执行核查 2')&&rows.includes('经营异常 1'),'per-type record counts');
run('riskState.three.mode="company"');
assert.ok(run('threeRowsHtml(S.three_applications.items)').includes('该企业共'),'company mode shows how many applications were folded in');
run('riskState.three.mode="app"');
assert.ok(run('threeRowsHtml([])').includes('没有符合条件的记录'));
''')


def test_pager_range_and_date_helpers():
    node(r'''
const first=run('pagerHtml(1,95,"data-p")');
assert.ok(/data-p="0" disabled/.test(first)&&!/data-p="2" disabled/.test(first)&&first.includes('第 1 / 10 页')&&first.includes('…'));
const last=run('pagerHtml(10,95,"data-p")');
assert.ok(/data-p="11" disabled/.test(last)&&!last.includes('…'),'no ellipsis once the last page is in view');
assert.ok(run('pagerHtml(1,0,"data-p")').includes('第 1 / 1 页'));
assert.equal(run('isoShift("2026-03-01",-1)'),'2026-02-28');
assert.equal(run('isoShift("2026-01-01",-1)'),'2025-12-31');
assert.equal(run('isoShift("2026-12-07",-365)'),'2025-12-07');
assert.deepEqual(['ytd','12m','h1','q1','all'].map(k=>run('riskRangeStart("'+k+'")')),['2026-01-01','2025-12-07','2026-06-08','2026-09-07','2000-01-01']);
assert.equal(run('riskQuery({a:1,b:"",c:null,d:undefined,e:"x y"})'),'a=1&e=x+y');
''')


def test_part_switch_never_reuses_the_risk_list_tab_attribute():
    """data-risk-tab already belongs to the 风险名单 page; reusing it would make its click handler fire on our tabs."""
    html = (ROOT / 'src/card_audit/static/index.html').read_text(encoding='utf-8')
    nav = html[html.index('<nav class="ra-subtabs" id="riskTabs"'):html.index('</nav>', html.index('<nav class="ra-subtabs" id="riskTabs"'))]
    assert 'data-risk-tab' not in nav and nav.count('data-ra-tab=') == 3
    assert 'id="riskPart"' in html and 'id="bizPart"' in html and 'data-analysis-part="risk"' in html
    section = html[html.index('id="businessStatsView"'):html.index('id="settingsView"')]
    assert section.count('<div') == section.count('</div>') and section.count('<section') == section.count('</section>')


def test_enrichment_job_that_stopped_on_an_account_problem_offers_to_continue():
    node(r'''
const box={innerHTML:'',inserted:[]};box.insertAdjacentHTML=(w,h)=>box.inserted.push(h);
const doc={querySelector:s=>s==='#raJobBox'?box:null,querySelectorAll:()=>[]};
context.document=doc;
run("loadFlash=()=>{}");
run("api=async()=>({status:'PAUSED_ACCOUNT',used_calls:3,max_calls:50,total:10,completed:2,failed:0,message:'企查查余额或调用次数不足',errors:[]})");
run("pollEnrichJob('J1')");
await new Promise(r=>setTimeout(r,30));
assert.ok(box.innerHTML.includes('已暂停'),'the job is shown as paused');
const extra=box.inserted.join('');
assert.ok(extra.includes('data-resume-enrich="J1"')&&extra.includes('继续补查')&&extra.includes('放弃剩余'),'continue and give-up buttons');
assert.ok(extra.includes('已查过的 2 家不会再调用')&&extra.includes('还剩 8 家'),'says what is kept and what is left');
box.inserted.length=0;
run("api=async()=>({status:'PAUSED_ACCOUNT',used_calls:50,max_calls:50,total:10,completed:2,failed:0,message:'',errors:[]})");
run("pollEnrichJob('J1')");
await new Promise(r=>setTimeout(r,30));
assert.equal(box.inserted.length,0,'no continue button once the call budget of the job is used up');
''')
