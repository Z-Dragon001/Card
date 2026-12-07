"""历史批量审核「查看详情」弹窗 · 与实时辅助审核同款版式的预览（只在预览页里替换弹窗渲染，不改项目代码）。
用法: python3 preview/build_batch_detail_preview.py → preview/batch-detail.html（网址后加 #demo 自动打开第一条）
"""
import re
from pathlib import Path

root = Path(__file__).resolve().parent.parent
here = Path(__file__).parent
static = root / "src" / "card_audit" / "static"

live = (here / "build_live_previews.py").read_text(encoding="utf-8")
MOCK_DATA = re.search(r'MOCK_DATA = r"""(.*?)"""', live, re.S).group(1)

MOCK = "<script>" + MOCK_DATA + r"""
(() => {
  const rows=[['G624102229835','湖北苏高鑫农业发展有限公司','HIGH'],['G624102229931','当阳市绿鑫柑桔专业合作社','HIGH'],['G624102230049','秭归卓橙贸易服务有限公司','MEDIUM_HIGH'],['G624102230112','宜昌澜海商贸有限公司','LOW'],['G624102230187','荆州启衡电子科技有限公司','NONE']];
  const items=rows.map(([no,name,risk],i)=>({audit_id:'b'+i,application_no:no,company_name:name,business_type:'NEW',application_status:'已处理',application_time:'2026-11-20T10:00:00',created_at:'2026-12-04T13:4'+(9-i)+':00',risk_level:risk,audit_count:1,verification_status:'COMPLETE',human_review:i===4?{active:true}:null,stage_results:[{stage:'AGENT',rule_results:risk==='NONE'?[]:[{rule_id:'N-A03',rule_name:'经办人一人多企',status:'HIT'}]}]}));
  const jobs=[{job_id:'j1',business_type:'NEW',total:513,completed:513,failed:0,high_risk:51,status:'COMPLETED',created_at:'2026-12-04T10:14:00',filters:{application_status:'已处理',date_from:'2024-08-01',date_to:'2024-12-31'},errors:[]}];
  const J=b=>Promise.resolve(new Response(JSON.stringify(b),{status:200,headers:{'Content-Type':'application/json'}}));
  const real=window.fetch.bind(window);
  window.fetch=(url,o={})=>{const u=String(url);if(!u.startsWith('/api/'))return real(url,o);
    if(u.startsWith('/api/health'))return J({version:'1.0.4',data_source:{available:true,record_count:3294,source_version:'a1b2c3d4e5f6'}});
    if(u.startsWith('/api/audit-jobs'))return J({items:jobs,total:1,page:1});
    if(u.startsWith('/api/batch-history'))return J({items,total:513});
    if(u.startsWith('/api/applications'))return J({items:[],total:513});
    if(u.startsWith('/api/audits/by-application'))return J({items:[{audit_id:'b0',origin_sequence:2,created_at:'2026-12-04T13:49:00',risk_level:'HIGH',origin:'BATCH'},{audit_id:'b0',origin_sequence:1,created_at:'2026-11-06T13:49:00',risk_level:'MEDIUM_HIGH',origin:'BATCH'}]});
    const m=u.match(/^\/api\/audits\/([^/?]+)$/);
    if(m){const it=items.find(x=>x.audit_id===m[1])||items[0];const r=mkResult(it.audit_id,it.application_no);r.origin='BATCH';r.company_name=it.company_name;r.risk_level=it.risk_level;r.computed_risk_level=it.risk_level;
      if(it.risk_level==='NONE'){r.rule_results=[];r.stage_results=r.stage_results.map(s=>({...s,rule_results:[]}));r.summary={risk_summary:'已执行的审核规则未发现明显风险。',generated_by:'rules'};r.human_review={active:true,decision:'无异常',reviewer:'海关审核人员',created_at:'2026-12-04T14:02:00',comment:'已核对授权材料'};}
      return J({result:r,decisions:[],review_state:null});}
    return J({items:[],total:0});};
  window.__rows=items;
})();
</script>"""

# ---- 预览专用：新版弹窗渲染（落地时会写进 management.js 的 openAuditDetail） ----
NEW_DIALOG = r"""
<style>
#auditDetailDialog.audit-dialog{padding:0;width:1040px;max-width:calc(100vw - 48px);height:88vh;max-height:88vh;border-radius:16px;overflow:hidden}
#auditDetailDialog[open]{display:flex;flex-direction:column}
#auditDetailDialog .dialog-head{display:none}
.bd-head{flex:0 0 auto;display:flex;align-items:flex-start;justify-content:space-between;gap:16px;padding:16px 20px 12px;border-bottom:1px solid #e6ebf2}
.bd-head .eyebrow{margin:0;color:#2f62d9;font-size:13px;font-weight:600;letter-spacing:.02em}
.bd-head h2{margin:3px 0 8px;font-size:20px;color:#172c46}
.bd-meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.bd-meta>span{padding:3px 10px;border-radius:999px;background:#f2f5f9;color:#44546a;font-size:11px}
.bd-meta>span.batch{background:#eaf2ff;color:#2f62d9;font-weight:600}
#modalAuditVersionSelect{width:auto;max-width:100%;height:auto;min-height:0;margin:0;padding:3px 26px 3px 11px;border:1px solid #c9d9f6;border-radius:999px;color:#2f62d9;font-size:11px;font-weight:600;line-height:1.5;-webkit-appearance:none;appearance:none;cursor:pointer;background:#f1f6ff url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%232f62d9' stroke-width='1.5' stroke-linecap='round'/%3E%3C/svg%3E") no-repeat right 10px center}
.bd-tools{flex:0 0 auto;display:flex;align-items:center;gap:6px}
.bd-tools button{display:grid;place-items:center;min-width:34px;height:34px;padding:0 10px;border:1px solid #e1e7ef;border-radius:9px;background:#fff;color:#475467;font-size:15px;cursor:pointer}
.bd-tools button:hover:not(:disabled){border-color:#b7cbef;color:#2f62d9}
.bd-tools button:disabled{opacity:.35;cursor:not-allowed}
.bd-tools .pos{color:#98a2b3;font-size:12px;padding:0 4px}
.bd-body{flex:1 1 auto;min-height:0;overflow:auto;padding:16px 20px 20px}
#auditDetailDialog .decision-bar{flex:0 0 auto}
</style>
<script>
window.addEventListener('load',()=>{
  const ok=()=>window.__rows||[];
  window.openAuditDetail=async function(auditId){
    const dialog=document.querySelector('#auditDetailDialog');
    const box=document.querySelector('#modalAuditContent');
    box.style.cssText='display:flex;flex-direction:column;flex:1 1 auto;min-height:0';
    box.innerHTML='<div class="empty-list">正在读取审核详情…</div>';
    if(!dialog.open)dialog.showModal();
    const data=await api('/api/audits/'+encodeURIComponent(auditId));
    const r=data.result,rows=ok(),idx=rows.findIndex(x=>x.audit_id===auditId);
    state.batchAudit=r;
    const meta=[['历史批量审核','batch'],[businessTypeText(r.business_type)],[r.application_status],['申请 '+formatDate(r.application_time)],['审核 '+formatDate(r.created_at)]].map(([t,c])=>`<span class="${c||''}">${escapeHtml(t)}</span>`).join('');
    box.innerHTML=`<div class="bd-head"><div><p class="eyebrow">${escapeHtml(r.application_no)}</p><h2>${escapeHtml(r.company_name||'企业名称未保存')}</h2><div class="bd-meta">${meta}<select id="modalAuditVersionSelect" aria-label="选择批量历史审核版本"></select></div></div>
      <div class="bd-tools"><button type="button" id="bdPrev" aria-label="上一条" ${idx<=0?'disabled':''}>‹</button><span class="pos">${idx+1} / ${rows.length}</span><button type="button" id="bdNext" aria-label="下一条" ${idx<0||idx>=rows.length-1?'disabled':''}>›</button><button type="button" data-close-dialog aria-label="关闭" style="margin-left:6px;font-size:20px">×</button></div></div>
      <div class="bd-body">${singleResultHtml(r,data.decisions||[],data.review_state)}</div>
      <div class="decision-bar"><label for="batchDecisionSelect">人工结论</label>
        <select id="batchDecisionSelect"><option value="">请选择风险等级</option><option>无异常</option><option>低风险</option><option>中风险</option><option>高风险</option></select>
        <input id="batchDecisionComment" placeholder="填写人工审核意见（可选）"/><input id="batchDecisionReviewer" class="reviewer-input" value="海关审核人员" aria-label="复核人员"/>
        <button class="secondary-button" id="bdSave" type="button">保存</button><button class="primary-button" id="bdSaveNext" type="button">保存并查看下一条 ›</button></div>`;
    const go=i=>rows[i]&&window.openAuditDetail(rows[i].audit_id);
    box.querySelector('#bdPrev').onclick=()=>go(idx-1);box.querySelector('#bdNext').onclick=()=>go(idx+1);
    box.querySelector('#bdSave').onclick=()=>toast('人工审核结论已保存（预览，未真正提交）');
    box.querySelector('#bdSaveNext').onclick=()=>{if(!box.querySelector('#batchDecisionSelect').value)return toast('请选择人工复核风险等级');toast('已保存，查看下一条');go(idx+1)};
    const vs=box.querySelector('#modalAuditVersionSelect');
    const v=await api('/api/audits/by-application/x');
    vs.innerHTML=v.items.map((x,i)=>`<option ${i===0?'selected':''}>批量第${x.origin_sequence}次 · ${shortDateTime(x.created_at)} · ${riskText(x.risk_level)}</option>`).join('');
  };
  if(location.hash==='#demo')setTimeout(()=>{document.querySelector('[data-view="batch"]').click();setTimeout(()=>{document.querySelector('[data-audit-detail]').click();setTimeout(()=>{const d=document.querySelector('.hit-rule');if(d)d.open=true},500)},500)},500);
  else setTimeout(()=>document.querySelector('[data-view="batch"]').click(),400);
});
</script>"""

page = (static / "index.html").read_text(encoding="utf-8")
page = re.sub(r'<link rel="stylesheet" href="/assets/([\w.-]+)\?[^"]*" />',
              lambda m: "<style>\n" + (static / m.group(1)).read_text(encoding="utf-8") + "\n</style>", page)
page = page.replace('<script src="/assets/management.js', MOCK + '\n<script src="/assets/management.js', 1)
page = re.sub(r'<script src="/assets/([\w.-]+)\?[^"]*" defer></script>',
              lambda m: "<script>" + (static / m.group(1)).read_text(encoding="utf-8") + "\n</script>", page)
page = page.replace("</body>", NEW_DIALOG + "\n</body>", 1)
(here / "batch-detail.html").write_text(page, encoding="utf-8")
