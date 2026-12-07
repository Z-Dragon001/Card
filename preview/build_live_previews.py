"""用项目真实文件（index.html / css / js / 插件 content.*）+ 模拟数据生成可双击打开的预览。
用法: python3 preview/build_live_previews.py → preview/single-live.html、preview/extension-live.html
"""
import re
from pathlib import Path

root = Path(__file__).resolve().parent.parent
here = Path(__file__).parent
static = root / "src" / "card_audit" / "static"
ext = root / "browser_extension"

MOCK_DATA = r"""
const rel=(n)=>Array.from({length:n},(_,i)=>({application_no:i===0?'XB20261204018':'XB2026110'+(i+1)+'0'+i+'7',application_status:['已处理','制卡中','已提交'][i%3],application_time:'2026-11-'+String(10+i).padStart(2,'0')+'T10:20:00',company_name:i===0?'湖北苏高鑫农业发展有限公司':['当阳市绿鑫柑桔专业合作社','秭归卓橙贸易服务有限公司','宜昌澜海商贸有限公司','荆州启衡电子科技有限公司'][i%4],unified_social_credit_code:'91420500MA7K'+(3000+i),company_address:'湖北省宜昌市西陵区东山大道'+(80+i)+'号',agent_name:'王建国',agent_id:'420502********1234',agent_phone:'138****5208',legal_person_name:'陈海涛',legal_person_id:'420102********0517',legal_person_phone:'139****7731',operators:[{name:'张敏',person_id:'420502********2216',phone:'136****0021'}],is_current:i===0}));
const ev=(n,thr,key)=>({count:n,[key]:n,threshold:thr,thresholds:{low:3,medium:5,high:10},related_applications:rel(n),incomplete:false});
const R=(id,name,st,lv,evd,extra={})=>({rule_id:id,rule_name:name,status:st,risk_level:lv,summary:name+'命中',evidence:evd,...extra});
const a03=R('N-A03','经办人·一人多企','HIT','HIGH',[ev(11,10,'company_count')]);
const a01=R('N-A01','经办人·一人多号','HIT','MEDIUM_HIGH',[ev(5,5,'phone_count')]);
const o01=R('N-O01','操作员·一人多企','HIT','MEDIUM_HIGH',[ev(6,5,'company_count')],{subject_ref:'operator:1'});
const miss=R('N-C01','法人·一人多企','NOT_HIT','NONE',[]);
const mkResult=(id,no)=>({audit_id:id,application_no:no,business_type:'NEW',origin:'SINGLE',company_name:'湖北苏高鑫农业发展有限公司',application_status:'已处理',application_time:'2026-11-28T10:20:00',created_at:'2026-12-04T13:49:00',risk_level:'HIGH',computed_risk_level:'HIGH',summary:{risk_summary:'经办人名下关联企业数量达到高风险阈值，且操作员同样关联多家企业，建议逐条核对关联申请单的经办授权材料。',key_findings:['经办人关联 11 家企业，达到高风险阈值','操作员张敏关联 6 家企业'],suggested_actions:['核对关联申请单的经办授权材料','对高风险申请进行人工复核'],generated_by:'llm:qwen2.5-14b'},rule_results:[a03,a01,o01,miss],origin_sequence:1,
 stage_results:[{stage:'AGENT',stage_name:'经办人审核',applicable:true,risk_level:'HIGH',opinion:'',rule_results:[a03,a01],operator_results:[]},{stage:'COMPANY',stage_name:'公司审核',applicable:true,risk_level:'NONE',opinion:'',rule_results:[miss],operator_results:[]},{stage:'OPERATOR',stage_name:'操作员审核',applicable:true,risk_level:'MEDIUM_HIGH',opinion:'',rule_results:[o01],operator_results:[{sequence:1,name:'张敏',person_id:'420502********2216',risk_level:'MEDIUM_HIGH',opinion:'',rule_results:[o01]}]}]});
"""

SINGLE_MOCK = "<script>" + MOCK_DATA + r"""
(()=>{const names=['湖北苏高鑫农业发展有限公司','当阳市绿鑫柑桔专业合作社','宜昌澜海商贸有限公司','荆州启衡电子科技有限公司','襄阳恒屿物流有限公司'];
const items=names.map((n,i)=>({audit_id:'a'+i,application_no:'XB2026120401'+i,business_type:'NEW',company_name:n,application_status:'已处理',risk_level:['HIGH','HIGH','MEDIUM_HIGH','LOW','NONE'][i],audit_count:1,created_at:'2026-12-04T13:4'+(9-i)+':00',human_review:i>2?{active:true}:null}));
const J=b=>Promise.resolve(new Response(JSON.stringify(b),{status:200,headers:{'Content-Type':'application/json'}}));
const real=window.fetch.bind(window);
window.fetch=(url,o={})=>{const u=String(url);if(!u.startsWith('/api/'))return real(url,o);
 if(u.startsWith('/api/health'))return J({version:'1.0.4',data_source:{available:true,record_count:3294,source_version:'a1b2c3d4e5f6'}});
 if(u.startsWith('/api/audits/history/search'))return J({items,total:5});
 if(u.startsWith('/api/audits/single'))return new Promise(r=>setTimeout(()=>r(J(mkResult('n1',JSON.parse(o.body).application_no))),1600));
 if(u.startsWith('/api/audits/by-application'))return J({items:[{audit_id:'a0',origin_sequence:1,created_at:'2026-12-04T13:49:00',risk_level:'HIGH',origin:'SINGLE'}]});
 let m=u.match(/^\/api\/audits\/([^/?]+)$/);if(m)return J({result:mkResult(m[1],'XB202612040'+m[1].slice(1)),decisions:[],review_state:null});
 return J({items:[],total:0,rules:[]});};
window.addEventListener('load',()=>setTimeout(()=>{if(location.hash==='#demo'){document.querySelector('[data-audit-id="a0"]').click();setTimeout(()=>{const d=document.querySelectorAll('.hit-rule');if(d[0])d[0].open=true;},400)}},500));
})();
</script>"""

page = (static / "index.html").read_text(encoding="utf-8")
page = re.sub(r'<link rel="stylesheet" href="/assets/([\w.-]+)\?[^"]*" />',
              lambda m: "<style>\n" + (static / m.group(1)).read_text(encoding="utf-8") + "\n</style>", page)
page = page.replace('<script src="/assets/management.js', SINGLE_MOCK + '\n<script src="/assets/management.js', 1)
page = re.sub(r'<script src="/assets/([\w.-]+)\?[^"]*" defer></script>',
              lambda m: "<script>" + (static / m.group(1)).read_text(encoding="utf-8") + "\n</script>", page)
(here / "single-live.html").write_text(page, encoding="utf-8")

EXT_PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>悬浮窗（真实插件文件）预览</title>
<style>body{margin:0;font-family:"Microsoft YaHei UI",Arial,sans-serif;background:#eef1f5;height:100vh;overflow:hidden}.t{height:58px;background:#1d5fa8;color:#fff;display:flex;align-items:center;padding:0 24px;font-size:18px;font-weight:700}.c{margin:22px 24px;height:120px;background:#fff;border:1px solid #e1e6ed;border-radius:6px}</style>
<style>%CSS%</style></head><body><div class="t">中国电子口岸（模拟页面）</div><div class="c"></div><div class="c"></div>
<script>%MOCK%
window.chrome={runtime:{lastError:null,sendMessage(m,cb){setTimeout(()=>cb({ok:true,data:m.type==='audit'?mkResult('n1',m.applicationNo):{}}),m.type==='audit'?1600:50)}}};
%JS%
window.addEventListener('load',()=>setTimeout(()=>{document.querySelector('.card-audit-launcher').click();
 if(location.hash==='#demo'){const i=document.querySelector('#card-audit-application-no');i.value='XB20261204018';document.querySelector('.card-audit-form').dispatchEvent(new Event('submit',{cancelable:true}));
  setTimeout(()=>{const d=document.querySelectorAll('.card-audit-rule-detail');if(d[0])d[0].open=true;},2100)}},300));
</script></body></html>"""
ext_page = (EXT_PAGE.replace("%CSS%", (ext / "content.css").read_text(encoding="utf-8"))
            .replace("%MOCK%", MOCK_DATA).replace("%JS%", (ext / "content.js").read_text(encoding="utf-8")))
(here / "extension-live.html").write_text(ext_page, encoding="utf-8")
