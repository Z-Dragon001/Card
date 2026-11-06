/* Offline charts and an actual Hubei county boundary map. */
let statisticsData = null, trendMode = 'time', statisticsSequence = 0, hubeiMap = null;
const chartColors = ['#175cd3','#0b9488','#d98b23','#8b62c7'];

function industryChartHtml(data) {
  const coverage=data.industry_coverage||{}, total=Number(coverage.applications)||0;
  const rows=data.industries||[], unknown=Number(coverage.unknown_applications)||0;
  const max=Math.max(1,...rows.map(r=>r.applications),unknown);
  const rowHtml=(r,missing=false)=>`<tr class="${missing?'industry-unknown':''}"><th scope="row">${escapeHtml(r.name)}</th><td><div class="industry-count"><b>${Number(r.applications)} 单</b><small>${(total ? r.applications/total*100 : 0).toFixed(2)}%</small></div><div class="industry-bar" aria-hidden="true"><i style="width:${r.applications/max*100}%"></i></div></td><td>${Number(r.companies)||0} 家</td><td>${missing ? '—' : Number(r.success)||0}</td></tr>`;
  const empty=!total ? '<div class="chart-empty">当前筛选范围内暂无业务申请</div>' : !rows.length ? '<p class="industry-empty-note">暂无已保存的行业资料。企业审核获取资料后会自动纳入统计。</p>' : '';
  return `<div class="industry-analysis-chart"><div class="industry-chart-main">${empty}${total ? `<div class="industry-table-scroll"><table class="industry-table"><caption class="sr-only">按国标行业统计申请单数、企业数和成功办理数</caption><thead><tr><th>国标行业门类</th><th>申请量 / 占比</th><th>企业数</th><th>成功办理（单）</th></tr></thead><tbody>${rows.map(r=>rowHtml(r)).join('')}${unknown ? rowHtml({name:'行业待补齐',applications:unknown,companies:coverage.unknown_companies},true) : ''}</tbody></table></div>` : ''}</div>
    <aside class="industry-coverage"><h3>行业资料覆盖</h3><strong>${(Number(coverage.coverage_rate)||0).toFixed(2)}<small>%</small></strong><dl><div><dt>已识别</dt><dd>${Number(coverage.known_applications)||0} 单</dd></div><div><dt>待补齐</dt><dd>${unknown} 单</dd></div><div><dt>范围内企业</dt><dd>${Number(coverage.companies)||0} 家</dd></div></dl><p>占比以当前筛选的 ${total} 单申请为分母，包含行业待补齐申请。</p>${coverage.missing_code_applications ? `<p>其中 ${Number(coverage.missing_code_applications)} 单缺少信用代码，未计入企业数。</p>` : ''}${coverage.refresh_pending_applications ? `<p>${Number(coverage.refresh_pending_applications)} 单使用的企业资料最近一次核验未全部完成。</p>` : ''}</aside></div>
    <p class="industry-source-note">行业来自审核时保存的企查查资料，使用最近一次成功获取的国标分类；企业按信用代码去重。此页面只读取本地数据。${coverage.latest_fetched_at ? `最近采集：${escapeHtml(formatDate(coverage.latest_fetched_at))}。` : ''}</p>`;
}

function statsFilters() {
  const params = new URLSearchParams();
  [['business_type','statsBusinessType'],['date_from','statsDateFrom'],['date_to','statsDateTo']].forEach(([key,id]) => {if ($(`#${id}`).value) params.set(key,$(`#${id}`).value);});
  return params;
}

function smallDonut(rate) {
  return `<div class="mini-donut" style="--rate:${Number(rate).toFixed(3)}%"><b>${Math.round(rate)}<small>%</small></b></div>`;
}

function overviewHtml(data) {
  const rows = data.overview;
  return `<article><h3>业务申请量</h3><div class="four-values">${rows.map((r,i) => `<div><b style="color:${chartColors[i]}">${r.applications.toLocaleString()}</b><span>${r.label}</span></div>`).join('')}</div><small>全量六种业务状态，按申请单去重</small></article><article><h3>已处理申请占比</h3><div class="four-donuts">${rows.map(r => `<div>${smallDonut(r.completion_rate)}<span>${r.label}</span></div>`).join('')}</div><small>已处理 / 相应业务申请量</small></article><article><h3>高风险提醒</h3><div class="four-values">${rows.map(r => `<div><b class="high-risk-value">${r.high_risk}</b><span>${r.label}</span></div>`).join('')}</div><small>跨方式每单最新完成结果，优先采用有效人工结论</small></article><article><h3>平均每日申请</h3><div class="four-values">${rows.map(r => `<div><b>${r.daily_average.toFixed(2)}</b><span>${r.label}</span></div>`).join('')}</div><small>实际申请首末日期，含零申请日</small></article>`;
}

function renderTimeChart(data) {
  const rows = data.trend, max = Math.max(1,...rows.map(r => r.applications));
  if (!rows.some(r => r.applications)) return '<div class="chart-empty">当前时间范围内暂无业务申请</div>';
  const width = Math.max(620,rows.length*58),height=280,left=44,bottom=38,top=20,plot=height-bottom-top,step=(width-left-20)/rows.length;
  const ticks = Array.from({length:5},(_,i) => {const y=top+plot*i/4;return `<line x1="${left}" x2="${width-16}" y1="${y}" y2="${y}" stroke="#e8edf3"/><text x="${left-8}" y="${y+4}" text-anchor="end">${Math.round(max*(1-i/4))}</text>`;}).join('');
  const bars = rows.map((r,i) => {const x=left+i*step+step*.18,w=step*.27,a=plot*r.applications/max,b=plot*r.success/max;return `<g><title>${r.month}：申请 ${r.applications} 张，成功 ${r.success} 张</title><rect x="${x}" y="${top+plot-a}" width="${w}" height="${a}" rx="3" fill="#175cd3"/><rect x="${x+w+3}" y="${top+plot-b}" width="${w}" height="${b}" rx="3" fill="#20a59a"/><text x="${x+w}" y="${height-14}" text-anchor="middle">${escapeHtml(r.month)}</text></g>`;}).join('');
  return `<div class="chart-scroll"><svg class="time-chart" viewBox="0 0 ${width} ${height}" style="min-width:${width}px" role="img" aria-label="按月统计业务申请量与成功办理量">${ticks}${bars}</svg></div><div class="chart-legend"><span><i class="legend-submitted"></i>申请量 ${data.totals.applications}</span><span><i class="legend-completed"></i>成功办理量 ${data.totals.success}</span></div>`;
}

function mixChartHtml(data) {
  const rows=data.composition,total=rows.reduce((s,r) => s+r.applications,0);let position=0;
  const stops=rows.map((r,i) => {const from=position;position+=total ? r.applications/total*100 : 0;return `${chartColors[i]} ${from}% ${position}%`;});
  return `<div class="composition-donut" style="background:${total ? `conic-gradient(${stops.join(',')})` : '#e8edf3'}"><div><strong>${total.toLocaleString()}</strong><span>申请总量</span></div></div><div class="composition-legend">${rows.map((r,i) => `<div><i style="background:${chartColors[i]}"></i><span>${r.label}</span><b>${r.applications.toLocaleString()}</b><small>${total ? (r.applications/total*100).toFixed(1) : '0.0'}%</small></div>`).join('')}</div>`;
}

async function renderRegionChart(data, sequence) {
  const target=$('#businessTrendChart');target.innerHTML='<div class="chart-empty">正在加载湖北区县地图…</div>';
  try {
    if (!hubeiMap) {const response=await fetch('/assets/hubei-counties.json');if(!response.ok)throw new Error('地图文件加载失败');hubeiMap=await response.json();}
    if (sequence!==statisticsSequence || trendMode!=='region') return;
    const values=new Map(data.regions.map(r => [r.region,r]));
    const allCoordinates=[];
    hubeiMap.features.forEach(f => {const polygons=f.geometry.type==='Polygon'?[f.geometry.coordinates]:f.geometry.coordinates;polygons.forEach(p => p.forEach(r => allCoordinates.push(...r)));});
    const xs=allCoordinates.map(p => p[0]),ys=allCoordinates.map(p => p[1]);
    const minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
    const width=740,height=400,padding=14,cos=Math.cos(31*Math.PI/180),scale=Math.min((width-padding*2)/((maxX-minX)*cos),(height-padding*2)/(maxY-minY));
    const project=p => [padding+(p[0]-minX)*scale*cos,padding+(maxY-p[1])*scale];
    const max=Math.max(1,...data.regions.map(r => r.applications));
    const paths=hubeiMap.features.map(f => {
      const p=f.properties,v=values.get(p.region) || {applications:0,success:0};
      const polygons=f.geometry.type==='Polygon'?[f.geometry.coordinates]:f.geometry.coordinates;
      const d=polygons.map(poly => poly.map(ring => ring.map((p,i) => `${i?'L':'M'}${project(p).map(x => x.toFixed(1)).join(',')}`).join('')+'Z').join('')).join('');
      const color=v.applications ? `hsl(213 72% ${88-Math.sqrt(v.applications/max)*49}%)` : '#edf1f6';
      return `<path d="${d}" fill="${color}" stroke="#fff" stroke-width=".65" tabindex="0" data-map-region="${escapeHtml(p.region)}"><title>${escapeHtml(p.region)}\n申请量 ${v.applications}\n成功办理量 ${v.success}</title></path>`;
    }).join('');
    target.innerHTML=`<div class="hubei-map-wrap"><svg viewBox="0 0 ${width} ${height}" class="hubei-map" role="img" aria-label="湖北省区县业务分布，悬停或选择区县查看申请量与成功办理量">${paths}</svg><div id="mapTooltip" class="map-tooltip">选择区县查看办理情况</div></div><div class="map-legend"><span>0</span><i></i><span>${max} 张申请</span><small>地图数据：阿里云 DataV</small></div><div class="region-summary"><span>其他省份：申请 ${data.other_provinces.applications} / 成功 ${data.other_provinces.success}</span><span>地区待识别：${data.unresolved_region.applications}</span></div><div class="region-table-wrap"><table class="region-table"><thead><tr><th>地区（精确到区）</th><th>申请量</th><th>成功办理量</th></tr></thead><tbody>${data.regions.map(r => `<tr><td>${escapeHtml(r.region)}</td><td>${r.applications}</td><td>${r.success}</td></tr>`).join('') || '<tr><td colspan="3">当前范围无湖北业务数据</td></tr>'}</tbody></table></div>`;
    $$('[data-map-region]').forEach(path => {const show=() => {const region=path.dataset.mapRegion,v=values.get(region)||{applications:0,success:0};$('#mapTooltip').textContent=`${region} · 申请 ${v.applications} 张 · 成功办理 ${v.success} 张`;};path.addEventListener('pointerenter',show);path.addEventListener('focus',show);path.addEventListener('click',show);});
  } catch (error) {if (sequence===statisticsSequence && trendMode==='region') target.innerHTML=`<div class="chart-empty">${escapeHtml(error.message)}</div>`;}
}

async function renderBusinessStats() {
  const sequence=++statisticsSequence;
  try {
    const data=await api(`/api/analytics?${statsFilters()}`);if(sequence!==statisticsSequence)return;
    statisticsData=data;$('#statsKpis').innerHTML=overviewHtml(data);$('#businessMixChart').innerHTML=mixChartHtml(data);
    const coverage=data.review_coverage;
    $('#statsReviewCoverage').innerHTML=`<span>已审核 <b>${coverage.audited}</b> / ${coverage.applications}</span><span>未审核 <b>${coverage.unaudited}</b></span><span>有未核验项 <b>${coverage.unverified}</b></span><small>实时与批量合并去重；已人工复核 <b>${coverage.human_reviewed || 0}</b> 张，出现新事实 <b>${coverage.new_facts || 0}</b> 张；未审核不视为无明显风险。</small>`;
    $('#statsDateFrom').value=data.filters.date_from;$('#statsDateTo').value=data.filters.date_to;
    $$('[data-trend-mode]').forEach(b => b.classList.toggle('active',b.dataset.trendMode===trendMode));
    if(trendMode==='region')await renderRegionChart(data,sequence);
    else $('#businessTrendChart').innerHTML=trendMode==='industry' ? industryChartHtml(data) : renderTimeChart(data);
    const download=$('#downloadStatsPdf');download.classList.add('hidden');
  } catch(error) {if(sequence===statisticsSequence) {$('#businessTrendChart').innerHTML=`<div class="chart-empty">${escapeHtml(error.message)}</div>`;toast(error.message);}}
}

async function generateStatsSummary() {
  const button=$('#generateStatsSummary');button.disabled=true;button.textContent='正在生成…';
  try {
    const body=Object.fromEntries(statsFilters());
    const data=await api('/api/analytics/report',{method:'POST',body:JSON.stringify(body)});
    $('#statsSummary').className='stats-summary-result';
    $('#statsSummary').innerHTML=`<div class="summary-ai-mark">析</div><div><strong>业务分析报告 <small>${data.generated_by.startsWith('llm:')?'模型生成':'统计生成'}</small></strong><div class="report-prose">${data.report.split('\n').filter(Boolean).map(p => `<p>${escapeHtml(p)}</p>`).join('')}</div></div><button id="generateStatsSummary" class="secondary-button" type="button">重新生成</button>`;
    $('#generateStatsSummary').addEventListener('click',generateStatsSummary);
    const download=$('#downloadStatsPdf');download.href=`/api/analytics/report/${encodeURIComponent(data.report_id)}.pdf`;download.classList.remove('hidden');
  } catch(error) {toast(error.message);button.disabled=false;button.textContent='生成分析摘要';}
}

function bindChartsEvents() {
  $('#statsBusinessType').addEventListener('change',renderBusinessStats);$('#refreshStats').addEventListener('click',renderBusinessStats);
  $('#statsDateFrom').addEventListener('change',renderBusinessStats);$('#statsDateTo').addEventListener('change',renderBusinessStats);
  $('#generateStatsSummary').addEventListener('click',generateStatsSummary);
  $$('[data-trend-mode]').forEach(button => button.addEventListener('click',() => {
    trendMode=button.dataset.trendMode;
    $$('[data-trend-mode]').forEach(b => b.classList.toggle('active',b.dataset.trendMode===trendMode));
    $('#trendFilters').hidden=false;
    $('#trendSubtitle').textContent=trendMode==='industry'?'按国标行业统计申请单，支持申请时间和业务类型筛选':'成功办理量：已处理 + 制卡中';
    $('#businessTrendChart').innerHTML='<div class="chart-empty">正在加载业务数据…</div>';
    renderBusinessStats();
  }));
}
