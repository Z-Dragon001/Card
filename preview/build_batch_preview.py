"""生成历史批量审核页的静态预览（使用真实 index.html / styles / management.js + 模拟数据）。
用法: python3 preview/build_batch_preview.py  → preview/batch-history.html
"""
import re
from pathlib import Path

root = Path(__file__).resolve().parent.parent
static = root / "src" / "card_audit" / "static"
html = (static / "index.html").read_text(encoding="utf-8")
html = re.sub(r'<link rel="stylesheet" href="/assets/([\w.-]+)\?[^"]*" />',
              lambda m: "<style>\n" + (static / m.group(1)).read_text(encoding="utf-8") + "\n</style>", html)

mock = r"""
(() => {
  const rows = [
    ['G624102229835','湖北苏高鑫农业发展有限公司','HIGH',[['N-A03','经办人一人多企']],'12-04 13:49'],
    ['G624102229931','当阳市绿鑫柑桔专业合作社','HIGH',[['N-A03','经办人一人多企']],'12-04 13:49'],
    ['G624102230049','秭归卓橙贸易服务有限公司','HIGH',[['N-A01','经办人一人多号'],['N-A02','经办人一号多人'],['N-C01','公司风险'],['N-O01','操作员一人多企'],['N-O02','操作员一号多人'],['N-O03','x']],'12-04 13:48'],
    ['G624102230112','宜昌澜海商贸有限公司','MEDIUM_HIGH',[['N-O04','操作员一人多号']],'12-04 13:48'],
    ['G624102230187','荆州启衡电子科技有限公司','LOW',[],'12-04 13:47'],
    ['G624102230203','襄阳恒屿物流有限公司','MEDIUM_HIGH',[['N-A02','经办人一号多人'],['N-A01','x']],'12-04 13:47'],
    ['G624102230266','十堰辰野医疗器械有限公司','LOW',[],'12-04 13:46'],
    ['G624102230301','孝感盛拓网络科技有限公司','NONE',[],'12-04 13:46'],
    ['G624102230355','黄冈锦川新材料有限公司','HIGH',[['N-O07','操作员×经办人交叉'],['a','b'],['c','d']],'12-04 13:45'],
    ['G624102230412','咸宁同晟教育咨询有限公司','NONE',[],'12-04 13:45'],
  ];
  const items = rows.map(([no,name,risk,hits,t],i)=>({audit_id:'a'+i,application_no:no,company_name:name,business_type:'NEW',application_status:'已处理',application_time:'2026-11-20T10:00:00',created_at:'2026-'+t.slice(0,5)+'T'+t.slice(6)+':00',risk_level:risk,audit_count:1,verification_status:'COMPLETE',human_review:i===4?{active:true}:null,
    stage_results:[{stage:'AGENT',rule_results:hits.map(h=>({rule_id:h[0],rule_name:h[1],status:'HIT'}))}]}));
  const jobs = [
    {job_id:'j1',business_type:'NEW',total:2105,completed:515,failed:0,high_risk:51,status:'RUNNING',created_at:'2026-12-04T10:14:00',filters:{application_status:'已处理',date_from:'2024-08-01',date_to:'2024-12-31'},errors:[]},
    {job_id:'j2',business_type:'NEW',total:59,completed:59,failed:0,high_risk:0,status:'COMPLETED',created_at:'2026-11-02T23:01:00',filters:{date_from:'2026-08-02',date_to:'2026-08-05'},errors:[]},
    {job_id:'j3',business_type:'NEW',total:320,completed:320,failed:0,high_risk:12,status:'COMPLETED',created_at:'2026-10-18T09:40:00',filters:{date_from:'2026-06-01',date_to:'2026-06-30'},errors:[]},
  ];
  const json = b => Promise.resolve(new Response(JSON.stringify(b),{status:200,headers:{'Content-Type':'application/json'}}));
  const realFetch = window.fetch.bind(window);
  window.fetch = (url, o={}) => { const u=String(url); if(!u.startsWith('/api/')) return realFetch(url,o);
    if(u.startsWith('/api/health')) return json({version:'1.0.4',sync_available:true,live_sync:true,data_source:{available:true,record_count:1,source_version:'x',path:''}});
    if(u.startsWith('/api/audit-jobs')) return json({items:jobs,total:3,page:1});
    if(u.startsWith('/api/batch-history')) return json({items,total:513});
    if(u.startsWith('/api/applications')) return json({items:[],total:2105});
    return json({items:[],total:0}); };
  window.addEventListener('load',()=>setTimeout(()=>{document.querySelector('[data-view="batch"]').click();
    if(location.hash==='#adv'){document.querySelector('#toggleBatchAdvanced').click();}
    if(location.hash!=='#nosel'){document.querySelectorAll('[data-select-batch-audit]').forEach((c,i)=>{if(i<2){c.checked=true;c.dispatchEvent(new Event('change'));}});}},700));
})();
"""
html = html.replace('<script src="/assets/management.js', "<script>" + mock + "</script>\n<script src=\"/assets/management.js", 1)
html = re.sub(r'<script src="/assets/([\w.-]+)\?[^"]*" defer></script>',
              lambda m: "<script>" + (static / m.group(1)).read_text(encoding="utf-8") + "\n</script>", html)
(Path(__file__).parent / "batch-history.html").write_text(html, encoding="utf-8")
