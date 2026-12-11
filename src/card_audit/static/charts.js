/* 业务分析: 总览 / 趋势 / 地区 / 行业. Reads /api/analytics (local data only, never calls Qichacha). Uses api(), escapeHtml(), toast() from app.js. */
const chartColors = ['#175cd3','#0b9488','#d98b23','#8b62c7'];
const businessOrder = ['NEW','REPLACE','CANCEL','CHANGE'];
const businessLabelText = {NEW:'新办',REPLACE:'补办',CANCEL:'注销',CHANGE:'变更'};
const bizColor = key => chartColors[businessOrder.indexOf(key)];
const BIZ_TABS = [['overview','总览'],['trend','趋势'],['region','地区'],['industry','行业']];
const BIZ_RANGES = [[30,'近 30 天'],[90,'近 3 个月'],[365,'近一年']];
const bizState = {tab:'overview',type:'',range:365,from:'',to:'',today:'',hl:'',allRegions:false,sequence:0,data:null,report:null};
let hubeiMap = null;

const bizFmt = n => Number(n ?? 0).toLocaleString('en-US');
const bizPct = (a,b,d=1) => b ? (a/b*100).toFixed(d) : '0.0';
const bizRow = (rows,key) => rows.find(r => r.business_type === key) || {applications:0,completed:0,today_applications:0};

function statsFilters() {
  const params = new URLSearchParams();
  if (bizState.type) params.set('business_type',bizState.type);
  if (bizState.from) params.set('date_from',bizState.from);
  if (bizState.to) params.set('date_to',bizState.to);
  return params;
}

function bizShiftDays(iso,days) {
  const d = new Date(`${iso}T12:00:00Z`);d.setUTCDate(d.getUTCDate()+days);return d.toISOString().slice(0,10);
}

function bizSubtabsHtml() {
  return BIZ_TABS.map(([key,label]) => `<button type="button" class="ra-sub ${bizState.tab===key?'active':''}" data-biz-tab="${key}">${label}</button>`).join('');
}

function bizFiltersHtml() {
  const chip = (attr,value,label,on) => `<button type="button" class="chip ${on?'on':''}" ${attr}="${value}">${label}</button>`;
  const types = [['','全部业务'],...businessOrder.map(k => [k,businessLabelText[k]])];
  return `<div class="chips" id="bizType">${types.map(([k,l]) => chip('data-biz-type',k,l,bizState.type===k)).join('')}</div><span class="sepv"></span>`
    + `<div class="chips" id="bizRange">${BIZ_RANGES.map(([n,l]) => chip('data-biz-range',n,l,bizState.range===n)).join('')}</div>`
    + `<input class="in" type="date" id="bizFrom" value="${escapeHtml(bizState.from)}" aria-label="开始日期"> 至 <input class="in" type="date" id="bizTo" value="${escapeHtml(bizState.to)}" aria-label="结束日期">`
    + `<span class="sp"></span><span class="scope">${bizState.type ? businessLabelText[bizState.type] : '全部业务'}</span>`;
}

// ------------------------------------------------------------------ 总览
function bizOverviewHtml(data) {
  const rows = businessOrder.map(k => ({k,...bizRow(data.overview,k)}));
  const apps = rows.reduce((s,r) => s+r.applications,0), done = rows.reduce((s,r) => s+r.completed,0), today = rows.reduce((s,r) => s+(r.today_applications||0),0);
  const stack = rows.map(r => `<i style="width:${apps ? r.applications/apps*100 : 0}%;background:${bizColor(r.k)}" title="${businessLabelText[r.k]} ${bizFmt(r.applications)}"></i>`).join('');
  const legend = rows.map(r => `<span><i style="background:${bizColor(r.k)}"></i>${businessLabelText[r.k]} <b>${bizPct(r.applications,apps)}%</b></span>`).join('');
  const todayLegend = rows.map(r => `<span><i style="background:${bizColor(r.k)}"></i>${businessLabelText[r.k]} <b>${bizFmt(r.today_applications)}</b></span>`).join('');
  const biggest = Math.max(1,...rows.map(r => r.applications));
  return `<div class="kpis" style="grid-template-columns:repeat(3,minmax(0,1fr))">
    <article class="kpi"><h4>申请总量</h4><div class="n">${bizFmt(apps)}<small>张</small></div><div class="stack">${stack}</div><div class="legend">${legend}</div></article>
    <article class="kpi"><h4>已处理</h4><div class="n">${bizFmt(done)}<small>张 · ${bizPct(done,apps)}%</small></div><div class="bar"><i style="width:${apps ? done/apps*100 : 0}%"></i></div><div class="s">申请单状态为「已处理」，占全部申请 <b>${bizPct(done,apps)}%</b></div></article>
    <article class="kpi"><h4>今日申请</h4><div class="n">${bizFmt(today)}<small>张</small></div><div class="legend" style="margin-top:12px">${todayLegend}</div><div class="s">今日（北京时间）新提交的申请</div></article></div>
    <div class="sec"><div class="sec-h"><h3>分业务明细</h3><span>全量数据</span></div>
    <table class="t"><thead><tr><th>业务</th><th>申请量</th><th class="r">已处理</th><th class="r">已处理占比</th><th class="r">今日申请</th></tr></thead><tbody>
    ${rows.map(r => `<tr><td><span class="dot" style="background:${bizColor(r.k)}"></span>${businessLabelText[r.k]}</td><td><div class="cell-bar"><div class="bar"><i style="width:${r.applications/biggest*100}%;background:${bizColor(r.k)}"></i></div><b>${bizFmt(r.applications)}</b></div></td><td class="r">${bizFmt(r.completed)}</td><td class="r">${bizPct(r.completed,r.applications)}%</td><td class="r">${bizFmt(r.today_applications)}</td></tr>`).join('')}</tbody></table>
    <p class="note">统计范围：全量业务申请（六种业务状态，按申请单去重）。「已处理」按申请单状态统计；今日申请不受筛选影响。风险相关指标（高风险、审核覆盖、快闪型、三异）见「风险分析」。</p></div>`;
}

// ------------------------------------------------------------------ 趋势
function renderTimeChart(data) {
  const rows = data.trend, type = data.filters?.business_type || '', series = type ? [type] : businessOrder, all = series.length > 1;
  if (!rows.some(r => r.applications)) return '<div class="chart-empty">当前时间范围内暂无业务申请</div>';
  const part = (row,key,metric) => Number(row.by_business?.[key]?.[metric]) || 0;
  const total = rows.reduce((s,r) => s+r.applications,0), processed = rows.reduce((s,r) => s+r.processed,0);
  const peak = rows.reduce((a,b) => b.applications > a.applications ? b : a,rows[0]);
  const W = 900, H = 300, L = 44, B = 34, T = 14, plot = H-B-T, max = Math.max(1,...rows.map(r => r.applications));
  const unit = max < 100 ? 10 : 100, nice = Math.max(unit,Math.ceil(max/unit)*unit), step = (W-L-10)/rows.length;
  const grid = [0,1,2,3,4].map(i => {const y = T+plot*i/4;return `<line x1="${L}" x2="${W-6}" y1="${y}" y2="${y}" stroke="#eef1f5"/><text x="${L-8}" y="${y+4}" text-anchor="end">${Math.round(nice*(1-i/4))}</text>`;}).join('');
  const stack = (r,x,w,metric,opacity) => {
    let y = T+plot;
    return series.map(k => {const h = plot*part(r,k,metric)/nice;y -= h;return h ? `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${bizColor(k)}" opacity="${opacity}"${all ? ' stroke="#fff" stroke-width=".6"' : ''}/>` : '';}).join('');
  };
  const bars = rows.map((r,i) => {
    const w = Math.min(18,step*.3), x = L+i*step+step/2-w-1.5;
    const detail = all ? `（${businessOrder.map(k => `${businessLabelText[k]} ${part(r,k,'applications')}`).join('、')}）` : '';
    const tip = `${r.month}|申请 ${r.applications} 张${detail}|已处理 ${r.processed} 张`;
    return `<g class="g" data-tip="${escapeHtml(tip)}"><rect x="${L+i*step}" y="${T}" width="${step}" height="${plot}" fill="transparent"/>${stack(r,x,w,'applications',1)}${stack(r,x+w+3,w,'processed',.5)}<text x="${L+i*step+step/2}" y="${H-12}" text-anchor="middle">${escapeHtml(r.month)}</text></g>`;
  }).join('');
  const base = all ? '#175cd3' : bizColor(type);
  const legend = `<span><i style="background:${base}"></i>申请量</span><span><i style="background:${base};opacity:.5"></i>已处理（浅色）</span>`
    + (all ? `<span class="sepv"></span>${businessOrder.map(k => `<span><i style="background:${bizColor(k)}"></i>${businessLabelText[k]}</span>`).join('')}` : '');
  return `<div class="summary"><div><small>申请量</small><b>${bizFmt(total)}<span>张</span></b></div><div><small>已处理</small><b>${bizFmt(processed)}<span>张 · ${bizPct(processed,total)}%</span></b></div><div><small>申请最多的月份</small><b>${escapeHtml(peak.month)}<span>${bizFmt(peak.applications)} 张</span></b></div></div>
    <div class="box chartbox"><svg viewBox="0 0 ${W} ${H}" style="height:300px" role="img" aria-label="按月统计业务申请量与已处理量，全部业务时按业务类型着色">${grid}${bars}</svg><div class="tip"></div><div class="lg">${legend}</div></div>`;
}

// ------------------------------------------------------------------ 地区
async function loadHubeiMap() {
  if (hubeiMap) return hubeiMap;
  const response = await fetch('/assets/hubei-counties.json');
  if (!response.ok) throw new Error('地图文件加载失败');
  hubeiMap = await response.json();
  return hubeiMap;
}

function regionMapHtml(data) {
  const values = new Map(data.regions.map(r => [r.region,r]));
  const coordinates = [];
  hubeiMap.features.forEach(f => {const polygons = f.geometry.type === 'Polygon' ? [f.geometry.coordinates] : f.geometry.coordinates;polygons.forEach(p => p.forEach(ring => coordinates.push(...ring)));});
  const xs = coordinates.map(p => p[0]), ys = coordinates.map(p => p[1]);
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const W = 620, H = 400, pad = 10, cos = Math.cos(31*Math.PI/180), scale = Math.min((W-pad*2)/((maxX-minX)*cos),(H-pad*2)/(maxY-minY));
  const project = p => [pad+(p[0]-minX)*scale*cos,pad+(maxY-p[1])*scale];
  const max = Math.max(1,...data.regions.map(r => r.applications));
  const paths = hubeiMap.features.map(f => {
    const p = f.properties, v = values.get(p.region), t = v ? Math.sqrt(v.applications/max) : 0;
    const polygons = f.geometry.type === 'Polygon' ? [f.geometry.coordinates] : f.geometry.coordinates;
    const d = polygons.map(poly => poly.map(ring => ring.map((pt,i) => `${i ? 'L' : 'M'}${project(pt).map(x => x.toFixed(1)).join(',')}`).join('')+'Z').join('')).join('');
    const colour = v ? `hsl(221 ${55+t*20}% ${92-t*46}%)` : '#edf1f6';
    return `<path d="${d}" fill="${colour}" data-r="${escapeHtml(p.region)}" class="${bizState.hl===p.region?'hl':''}" tabindex="0" aria-label="${escapeHtml(p.region)} ${v ? v.applications : 0} 张"/>`;
  }).join('');
  const names = new Map(hubeiMap.features.map(f => [f.properties.region,f.properties.name]));
  const parentOf = r => r.replace(/^湖北省/,'').replace(names.get(r) || '','');
  const list = bizState.allRegions ? data.regions : data.regions.slice(0,10);
  const rank = list.map((r,i) => `<div class="rk ${bizState.hl===r.region?'hl':''}" data-r="${escapeHtml(r.region)}"><span class="n ${i<3?'top':''}">${i+1}</span><div class="nm"><span><em>${escapeHtml(parentOf(r.region))}</em>${escapeHtml(names.get(r.region) || r.region)}</span><div class="bar"><i style="width:${r.applications/max*100}%"></i></div></div><span class="v">${bizFmt(r.applications)}</span></div>`).join('');
  const more = data.regions.length > 10 ? `<button type="button" class="more" id="bizMoreRegions">${bizState.allRegions ? '收起' : `查看全部 ${data.regions.length} 个地区`}</button>` : '';
  return `<div class="region"><div><div class="mapbox chartbox"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="湖北省区县业务分布，悬停查看申请量与已处理量">${paths}</svg><div class="tip"></div></div><div class="scale"><span>0</span><i></i><span>${bizFmt(max)} 张</span></div></div>
    <div class="rank"><div class="rank-h"><span>地区排名（精确到区）</span><span>申请量</span></div><div class="rank-body">${rank || '<div class="empty">当前范围无湖北业务数据</div>'}</div>${more}</div></div>
    <p class="note">另有其他省份 <b>${bizFmt(data.other_provinces.applications)}</b> 张、地区待识别 <b>${bizFmt(data.unresolved_region.applications)}</b> 张未计入地图。地图数据：阿里云 DataV。</p>`;
}

// ------------------------------------------------------------------ 行业
function industryChartHtml(data) {
  const coverage = data.industry_coverage || {}, total = Number(coverage.applications) || 0;
  const rows = data.industries || [], unknown = Number(coverage.unknown_applications) || 0, rate = Number(coverage.coverage_rate) || 0;
  const max = Math.max(1,...rows.map(r => r.applications),unknown);
  const line = (r,missing = false) => `<tr><td>${escapeHtml(r.name)}</td><td><div class="cell-bar"><div class="bar"><i style="width:${r.applications/max*100}%${missing?';background:#c5ccd8':''}"></i></div><b>${bizFmt(r.applications)}</b><span class="s" style="min-width:52px;text-align:right;margin:0">${bizPct(r.applications,total,2)}%</span></div></td><td class="r">${bizFmt(r.companies)} 家</td><td class="r">${missing ? '—' : bizFmt(r.processed)}</td></tr>`;
  const table = !total ? '<div class="chart-empty">当前筛选范围内暂无业务申请</div>'
    : `${!rows.length ? '<p class="note">暂无已保存的行业资料。企业审核获取资料后会自动纳入统计。</p>' : ''}<table class="t"><thead><tr><th>国标行业门类</th><th>申请量 / 占比</th><th class="r">企业数</th><th class="r">已处理</th></tr></thead><tbody>${rows.map(r => line(r)).join('')}${unknown ? line({name:'行业待补齐',applications:unknown,companies:coverage.unknown_companies},true) : ''}</tbody></table>`;
  const extra = [coverage.missing_code_applications ? `其中 ${bizFmt(coverage.missing_code_applications)} 单缺少信用代码，未计入企业数。` : '', coverage.refresh_pending_applications ? `${bizFmt(coverage.refresh_pending_applications)} 单使用的企业资料最近一次核验未全部完成。` : ''].filter(Boolean).join('');
  return `<div class="cc"><div class="big">${rate.toFixed(1)}<small>%</small></div><div class="cov" style="border:0;padding:0;margin:0;flex:1"><div class="meter"><span>行业资料覆盖</span><div class="bar"><i style="width:${Math.min(100,rate)}%"></i></div></div></div><div class="facts" style="display:flex;gap:20px;color:var(--faint)"><span>已识别<b style="color:var(--ink);margin-left:4px">${bizFmt(coverage.known_applications)} 单</b></span><span>待补齐<b style="color:var(--ink);margin-left:4px">${bizFmt(unknown)} 单</b></span><span>范围内企业<b style="color:var(--ink);margin-left:4px">${bizFmt(coverage.companies)} 家</b></span></div></div>
    ${table}<p class="note">占比以当前筛选的 ${bizFmt(total)} 单申请为分母（含行业待补齐）；企业按统一社会信用代码去重。行业来自审核时保存的企查查资料，此页面只读取本地数据，不查询企查查。${extra}${coverage.latest_fetched_at ? `最近采集：${escapeHtml(formatDate(coverage.latest_fetched_at))}。` : ''}</p>`;
}

// ------------------------------------------------------------------ page
function bizDraw() {
  const data = bizState.data;
  document.querySelector('#bizTabs').innerHTML = bizSubtabsHtml();
  const filters = document.querySelector('#bizFilters');
  filters.hidden = bizState.tab === 'overview';
  if (!filters.hidden) filters.innerHTML = bizFiltersHtml();
  const body = document.querySelector('#bizBody');
  if (!data) return;
  if (bizState.tab === 'overview') body.innerHTML = bizOverviewHtml(data);
  else if (bizState.tab === 'trend') body.innerHTML = renderTimeChart(data);
  else if (bizState.tab === 'industry') body.innerHTML = industryChartHtml(data);
  else {
    body.innerHTML = '<div class="chart-empty">正在加载湖北区县地图…</div>';
    const sequence = bizState.sequence;
    loadHubeiMap().then(() => {if (sequence === bizState.sequence && bizState.tab === 'region') body.innerHTML = regionMapHtml(data);})
      .catch(error => {if (sequence === bizState.sequence) body.innerHTML = `<div class="chart-empty">${escapeHtml(error.message)}</div>`;});
  }
}

async function renderBusinessStats() {
  const sequence = ++bizState.sequence, body = document.querySelector('#bizBody');
  try {
    const data = await api(`/api/analytics?${statsFilters()}`);
    if (sequence !== bizState.sequence) return;
    bizState.data = data;
    if (!bizState.today) bizState.today = data.filters.date_to;
    bizState.from = data.filters.date_from;bizState.to = data.filters.date_to;
    bizDraw();
  } catch (error) {
    if (sequence === bizState.sequence) {body.innerHTML = `<div class="chart-empty">${escapeHtml(error.message)}</div>`;toast(error.message);}
  }
}

function bizReload() {
  if (bizState.from && bizState.to && bizState.from > bizState.to) return toast('开始日期不能晚于结束日期');
  renderBusinessStats();
}

// ------------------------------------------------------------------ report (right-hand drawer)
async function generateStatsSummary() {
  const button = document.querySelector('#generateStatsSummary');
  button.disabled = true;
  openRiskDrawer('分析报告','', '<div class="empty"><div><span class="spin"></span>正在生成分析报告…</div></div>');
  try {
    const data = await api('/api/analytics/report',{method:'POST',body:JSON.stringify(Object.fromEntries(statsFilters()))});
    bizState.report = data;
    const paragraphs = data.report.split('\n').filter(Boolean).map(p => `<p>${escapeHtml(p)}</p>`).join('');
    openRiskDrawer('分析报告',`业务分析 · ${data.generated_by.startsWith('llm:') ? '模型生成' : '统计生成'}`,paragraphs,
      `<button type="button" class="btn" id="bizRegenerate">重新生成</button><a class="btn pri" href="/api/analytics/report/${encodeURIComponent(data.report_id)}.pdf" style="display:inline-flex;align-items:center">下载 PDF</a>`);
  } catch (error) {
    openRiskDrawer('分析报告','',`<p>${escapeHtml(error.message)}</p>`);toast(error.message);
  } finally {button.disabled = false;}
}

function bindChartsEvents() {
  const tabs = document.querySelector('#bizTabs'), filters = document.querySelector('#bizFilters'), body = document.querySelector('#bizBody');
  tabs.addEventListener('click',e => {
    const b = e.target.closest('[data-biz-tab]');
    if (b) {bizState.tab = b.dataset.bizTab;bizDraw();}
  });
  filters.addEventListener('click',e => {
    let b;
    if ((b = e.target.closest('[data-biz-type]'))) {bizState.type = b.dataset.bizType;bizReload();}
    else if ((b = e.target.closest('[data-biz-range]'))) {
      bizState.range = Number(b.dataset.bizRange);bizState.to = bizState.today || bizState.to;bizState.from = bizShiftDays(bizState.to,-bizState.range);bizReload();
    }
  });
  filters.addEventListener('change',e => {
    if (e.target.id !== 'bizFrom' && e.target.id !== 'bizTo') return;
    const from = document.querySelector('#bizFrom').value, to = document.querySelector('#bizTo').value;
    if (!from || !to) return;
    bizState.from = from;bizState.to = to;bizState.range = 0;bizReload();
  });
  body.addEventListener('click',e => {
    if (e.target.closest('#bizMoreRegions')) {bizState.allRegions = !bizState.allRegions;bizDraw();return;}
    const r = e.target.closest('[data-r]');
    if (r) {
      bizState.hl = r.dataset.r;
      body.querySelectorAll('[data-r]').forEach(x => x.classList.toggle('hl',x.dataset.r === bizState.hl));
    }
  });
  body.addEventListener('pointermove',e => {
    const holder = e.target.closest('.chartbox'), tip = holder?.querySelector('.tip');
    if (!tip) return;
    const g = e.target.closest('[data-tip]'), path = e.target.closest('path[data-r]');
    let html = '';
    if (g) html = g.dataset.tip.split('|').map((x,i) => i ? escapeHtml(x) : `<b>${escapeHtml(x)}</b>`).join('<br>');
    else if (path && bizState.data) {
      const v = bizState.data.regions.find(x => x.region === path.dataset.r) || {applications:0,processed:0};
      html = `<b>${escapeHtml(path.dataset.r)}</b><br>申请 ${v.applications} 张 · 已处理 ${v.processed} 张`;
    }
    if (!html) {tip.classList.remove('on');return;}
    tip.innerHTML = html;
    const box = holder.getBoundingClientRect();
    tip.classList.add('on');
    tip.style.left = `${Math.max(0,Math.min(e.clientX-box.left+14,box.width-190))}px`;
    tip.style.top = `${e.clientY-box.top+14}px`;
  });
  body.addEventListener('pointerleave',() => body.querySelectorAll('.tip').forEach(t => t.classList.remove('on')));
  document.querySelector('#generateStatsSummary').addEventListener('click',generateStatsSummary);
  document.querySelector('#riskDrawer').addEventListener('click',e => {if (e.target.closest('#bizRegenerate')) generateStatsSummary();});
}
