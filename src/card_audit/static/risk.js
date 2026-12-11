/* Risk analysis: 风险总览 / 快闪型企业 / 三异企业. Talks to /api/risk-analytics/*; uses api(), escapeHtml(), toast() from app.js. */
const RISK_HELP = {
  high: '每张申请单取最新一次完成的审核结论（实时与批量合并）；已人工复核的，以人工结论为准。',
  computedHigh: '不看人工结论，只看规则判定为高风险的申请单。',
  downgraded: '规则判定为高风险，但人工复核后改成了非高风险。',
  audited: '至少有一次完成审核的申请单。',
  unverified: '最新一次审核没有查完（例如企查查未核验、操作员名单不完整），不能当作没有风险。',
  reaudit: '审核之后申请数据、规则或资料发生了变化，结论可能已过期，建议重新审核。',
  redetermine: '人工结论暂不沿用（规则更新后命中情况变了），或出现了新事实，需要重新认定。',
  human: '审核人员已人工复核并保存了结论，且没有撤销。',
};
const REAUDIT_LABELS = { CHANGED: '申请数据变化', RULES_CHANGED: '规则或阈值更新', SYNC_STALE: '资料时效变化', REFERENCE_CHANGED: '参考资料更新',
  APPLICATION_MISSING: '找不到申请单', UNVERIFIED: '申请快照不完整', REDETERMINE: '人工结论待重新认定' };
const RISK_TYPES = { abnormal: ['经营异常', '#6f96ec'], dishonest: ['失信核查', '#d64545'], enforcement: ['被执行核查', '#e3a653'] };
const FLASH_STATES = { FLASH: ['快闪型', 'red'], OBSERVING: ['观察期内', 'blue'], UNVERIFIED: ['待核验', 'amber'], LATE: ['已注销·超阈值', 'gray'], NORMAL: ['正常', 'green'], ANOMALY: ['数据异常', 'amber'] };
const SOURCE_NAMES = { CANCEL_ORDER: '注销单', QCC: '企查查' };
const CARD_NAMES = { LEGAL: '法人卡', OPERATOR: '操作员卡' };
const THRESHOLD_PRESETS = [30, 60, 90, 180, 365];
const RISK_PAGE_SIZE = 10;

const riskState = {
  part: 'biz', tab: 'overview', today: '', sequence: 0, loadedSettings: false, listSequence: 0,
  flash: { since: '', sinceRange: '12m', T: 180, basis: 'cancel', state: 'FLASH', src: 'ALL', q: '', page: 1 },
  three: { range: 'ytd', from: '', to: '', mode: 'app', types: new Set(), q: '', page: 1 },
};

const riskFmt = n => Number(n ?? 0).toLocaleString('en-US');
const riskPct = (a, b, d = 1) => (b ? (a / b * 100).toFixed(d) : '0.0');
const riskRate = (v, d = 1) => (v == null ? '—' : (v * 100).toFixed(d));
const riskHelp = key => `<span class="ra-help" title="${escapeHtml(RISK_HELP[key])}" aria-label="${escapeHtml(RISK_HELP[key])}">?</span>`;
const riskPill = (tone, text) => `<span class="pill ${tone}">${escapeHtml(text)}</span>`;

function isoShift(iso, days) {
  const d = new Date(`${iso}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}
function riskRangeStart(range) {
  const t = riskState.today;
  return { ytd: `${t.slice(0, 4)}-01-01`, '12m': isoShift(t, -365), h1: isoShift(t, -182), q1: isoShift(t, -91), all: '2000-01-01' }[range];
}
function monthLabel(m) { return m.slice(2); }
function riskQuery(params) {
  const q = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') q.set(k, v); });
  return q.toString();
}
const flashQuery = () => ({ since: riskState.flash.since, threshold_days: riskState.flash.T });
const threeQuery = () => ({ date_from: riskState.three.range === 'all' ? '' : riskState.three.from, date_to: riskState.three.to });

// ------------------------------------------------------------------ part / tab switching
function setAnalysisPart(part) {
  riskState.part = part;
  document.querySelectorAll('[data-analysis-part]').forEach(b => {
    const on = b.dataset.analysisPart === part;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', String(on));
  });
  document.querySelector('#bizPart').hidden = part !== 'biz';
  document.querySelector('#riskPart').hidden = part !== 'risk';
  document.querySelector('#generateStatsSummary').hidden = part !== 'biz';
  closeRiskDrawer();
  if (part === 'risk') enterRiskTab();
  else if (typeof renderBusinessStats === 'function') renderBusinessStats();
}

function setRiskTab(tab) {
  riskState.tab = tab;
  document.querySelectorAll('[data-ra-tab]').forEach(b => b.classList.toggle('active', b.dataset.raTab === tab));
  enterRiskTab();
}

async function ensureRiskSettings() {
  if (riskState.loadedSettings) return;
  const s = await api('/api/risk-analytics/settings');
  riskState.today = s.today;
  riskState.flash.since = s.flash_since;
  riskState.flash.T = s.flash_threshold_days;
  riskState.flash.sinceRange = s.flash_since_pinned ? '' : '12m';
  riskState.three.from = riskRangeStart('ytd');
  riskState.three.to = s.today;
  riskState.loadedSettings = true;
}

async function enterRiskTab() {
  const filters = document.querySelector('#riskFilters');
  const mine = ++riskState.sequence;
  const body = document.querySelector('#riskBody');
  closeRiskDrawer();
  body.innerHTML = '<div class="empty"><div><span class="spin"></span>正在加载…</div></div>';
  try {
    await ensureRiskSettings();
    if (mine !== riskState.sequence) return;
    filters.hidden = riskState.tab === 'overview';
    filters.innerHTML = riskState.tab === 'flash' ? flashFilterHtml() : riskState.tab === 'three' ? threeFilterHtml() : '';
    if (riskState.tab === 'overview') await loadRiskOverview(mine);
    else if (riskState.tab === 'flash') await loadFlash(mine);
    else await loadThree(mine);
  } catch (error) {
    if (mine === riskState.sequence) body.innerHTML = `<div class="empty"><div><h3>加载失败</h3><p>${escapeHtml(error.message)}</p></div></div>`;
  }
}

function setBadge(count) {
  const badge = document.querySelector('#riskBadge');
  badge.textContent = count;
  badge.hidden = !count;
}

// ------------------------------------------------------------------ overview
async function loadRiskOverview(mine) {
  const data = await api('/api/risk-analytics/overview');
  if (mine !== riskState.sequence) return;
  setBadge((data.flash.flash || 0) + (data.three.companies || 0));
  document.querySelector('#riskBody').innerHTML = riskOverviewHtml(data);
}

function riskOverviewHtml(data) {
  const t = data.totals, f = data.flash, th = data.three, rows = data.by_business;
  const highTotal = rows.reduce((sum, r) => sum + r.high_risk, 0);
  const reasons = Object.entries(t.reaudit_breakdown || {});
  const card = (title, help, num, cls, small, sub) => `<article class="kpi"><h4>${title}${help ? riskHelp(help) : ''}</h4><div class="n ${cls}">${num}<small>${small}</small></div><div class="s">${sub}</div></article>`;
  const linkCard = (go, title, num, small, sub) => `<button type="button" class="kpi" data-risk-go="${go}"><h4>${title} ${riskPill('red', '新')}</h4><div class="n red">${num}<small>${small}</small></div><div class="s">${sub}</div></button>`;
  const colour = i => (typeof chartColors !== 'undefined' ? chartColors[i] : '#175cd3');
  return `<div class="kpis">
    ${card('高风险申请单', 'high', riskFmt(highTotal), 'red', '张',
      `占已审核 <b>${riskPct(highTotal, t.audited)}%</b><br>规则初判 <b>${riskFmt(t.computed_high_risk)}</b> · 人工改判 <b>${riskFmt(t.human_downgraded_from_high)}</b>`)}
    ${card('审核覆盖', 'audited', riskPct(t.audited, t.applications), '', '%', `已审核 <b>${riskFmt(t.audited)}</b> · 未审核 <b>${riskFmt(t.unaudited)}</b><br>待核验 <b>${riskFmt(t.unverified)}</b> · 需复审 <b>${riskFmt(t.reaudit_required)}</b>`)}
    ${linkCard('flash', '快闪型企业', riskFmt(f.flash), '家', `${escapeHtml(f.since)} 起 · 阈值 ${f.threshold_days} 天<br>快闪率 <b>${riskRate(f.flash_rate)}%</b>${f.rate_reliable ? '' : ' <span class="pill amber">仅供参考</span>'} · 点击查看 ›`)}
    ${linkCard('three', '三异企业', riskFmt(th.companies), '家', `${riskFmt(th.applications)} 张申请单 · 已核验 ${riskFmt(th.verified)} 张<br>核验覆盖 <b>${riskRate(th.coverage_rate)}%</b> · 点击查看 ›`)}
  </div>
  <div class="sec"><div class="sec-h"><h3>分业务审核结果</h3><span>全量数据</span></div>
  <div class="tw"><table class="t"><thead><tr><th>业务</th><th class="r">已审核${riskHelp('audited')}</th><th class="r">审核覆盖</th><th class="r">高风险${riskHelp('high')}</th><th class="r">规则初判高风险${riskHelp('computedHigh')}</th><th class="r">人工改判${riskHelp('downgraded')}</th><th class="r">待核验${riskHelp('unverified')}</th><th class="r">需复审${riskHelp('reaudit')}</th><th class="r">已人工复核${riskHelp('human')}</th></tr></thead><tbody>
  ${rows.map((r, i) => `<tr><td><span class="dot" style="background:${colour(i)}"></span>${escapeHtml(r.label)}</td><td class="r">${riskFmt(r.audited)}</td><td class="r">${(r.audit_coverage_rate ?? 0).toFixed(1)}%</td><td class="r">${riskPill(r.high_risk ? 'red' : 'gray', riskFmt(r.high_risk))}</td><td class="r">${riskFmt(r.computed_high_risk)}</td><td class="r">${riskFmt(r.human_downgraded_from_high)}</td><td class="r">${riskPill(r.unverified ? 'amber' : 'gray', riskFmt(r.unverified))}</td><td class="r">${riskFmt(r.reaudit_required)}</td><td class="r">${riskFmt(r.human_reviewed)}</td></tr>`).join('')}
  </tbody></table></div>
  ${reasons.length ? `<p class="ra-reasons">需复审的原因：${reasons.map(([k, v]) => `<b>${escapeHtml(REAUDIT_LABELS[k] || k)}</b>${riskFmt(v)}`).join('')}</p>` : ''}
  <p class="note">高风险取每张申请单最新一次完成的审核，已人工复核的以人工结论为准；未审核、待核验不视为无明显风险。</p></div>`;
}

// ------------------------------------------------------------------ flash companies: filters
function flashFilterHtml() {
  const f = riskState.flash;
  return `<div class="fg"><label>分析起点</label><div class="chips" id="raSince">${[['ytd', '今年以来'], ['12m', '近 12 个月'], ['h1', '近 6 个月'], ['q1', '近 3 个月'], ['all', '全部']].map(([k, l]) => `<button type="button" class="chip" data-flash-since="${k}">${l}</button>`).join('')}</div><input class="in" type="date" id="raSinceDate" value="${escapeHtml(f.since)}" aria-label="分析起点" title="最新新办申请不早于该日期的企业才进入分析"></div>
  <span class="sepv"></span>
  <div class="fg"><label>快闪阈值</label><div class="num"><button type="button" id="raTMinus" aria-label="减少">−</button><input id="raT" type="number" min="1" max="720" value="${f.T}" aria-label="快闪阈值（天）"/><span>天</span><button type="button" id="raTPlus" aria-label="增加">+</button></div><div class="chips" id="raTPresets">${THRESHOLD_PRESETS.map(n => `<button type="button" class="chip" data-flash-t="${n}">${n}</button>`).join('')}</div></div>
  <span class="sp"></span><button type="button" class="btn link" id="raSaveDefault">保存为默认</button>`;
}

function syncFlashFilters() {
  const f = riskState.flash;
  document.querySelectorAll('[data-flash-since]').forEach(b => b.classList.toggle('on', b.dataset.flashSince === f.sinceRange));
  document.querySelectorAll('[data-flash-t]').forEach(b => b.classList.toggle('on', Number(b.dataset.flashT) === f.T));
  const date = document.querySelector('#raSinceDate'), t = document.querySelector('#raT');
  if (date && date.value !== f.since) date.value = f.since;
  if (t && Number(t.value) !== f.T && document.activeElement !== t) t.value = f.T;
}

// ------------------------------------------------------------------ flash companies: body
async function loadFlash(mine = ++riskState.sequence) {
  const f = riskState.flash, body = document.querySelector('#riskBody');
  syncFlashFilters();
  body.classList.add('loading');
  try {
    const q = riskQuery(flashQuery());
    const [summary, trend, dist] = await Promise.all([
      api(`/api/risk-analytics/flash/summary?${q}`), api(`/api/risk-analytics/flash/trend?${q}&basis=${f.basis}`), api(`/api/risk-analytics/flash/distribution?${q}`)]);
    if (mine !== riskState.sequence) return;
    body.innerHTML = flashBodyHtml(summary, trend, dist);
    setFlashChips(summary);
    await loadFlashList(mine);
  } catch (error) {
    if (mine === riskState.sequence) body.innerHTML = `<div class="empty"><div><h3>加载失败</h3><p>${escapeHtml(error.message)}</p></div></div>`;
  } finally { body.classList.remove('loading'); }
}

function flashBodyHtml(s, trend, dist) {
  const f = riskState.flash, c = s.counts, N = s.scope_companies, cov = s.coverage;
  const lowCoverage = !cov.rate_reliable;
  const banner = `<div class="cov ${lowCoverage ? 'warn' : ''}"><div><div class="big">${riskRate(cov.qcc_checked_rate)}<small>%</small></div></div><div class="meter"><span>企查查状态核验覆盖（范围内 ${riskFmt(N)} 家企业）</span><div class="bar"><i style="width:${(cov.qcc_checked_rate || 0) * 100}%"></i></div></div><div class="facts"><span>已核验<b>${riskFmt(cov.qcc_checked)} 家</b></span><span>有注销单<b>${riskFmt(cov.with_cancel_order)} 家</b></span><span>待核验<b>${riskFmt(c.unverified)} 家</b></span></div><button type="button" class="btn sm" id="raEnrich">补查企业状态…</button></div>`;
  const kpis = `<div class="kpis">
    <article class="kpi"><h4>快闪型企业</h4><div class="n red">${riskFmt(c.flash)}<small>家</small></div><div class="s">注销单 <b>${s.flash_sources.cancel_order_only}</b> · 企查查 <b>${s.flash_sources.qcc_only}</b> · 两者 <b>${s.flash_sources.both}</b></div></article>
    <article class="kpi"><h4>快闪率 ${lowCoverage ? '<span class="pill amber">覆盖不足 · 仅供参考</span>' : ''}</h4><div class="n">${riskRate(s.flash_rate)}<small>%</small></div><div class="bar"><i style="width:${Math.min(100, (s.flash_rate || 0) * 100)}%;background:var(--red)"></i></div><div class="s">分母：已满观察期且可判定的 <b>${riskFmt(s.decidable)}</b> 家${lowCoverage ? `<br>企查查核验仅覆盖 ${riskRate(cov.qcc_checked_rate, 0)}%，已注销的企业更容易被判定，快闪率会偏高` : ''}</div></article>
    <article class="kpi"><h4>观察期内</h4><div class="n">${riskFmt(c.observing)}<small>家</small></div><div class="s">新办不足 ${f.T} 天且未注销<br>尚不能判定，不计入快闪率</div></article>
    <article class="kpi"><h4>待核验</h4><div class="n">${riskFmt(c.unverified)}<small>家</small></div><div class="s">无注销单且企查查未核验、核验早于观察期结束<br>或已注销但日期缺失${c.anomaly ? ` · 数据异常 <b>${c.anomaly}</b>` : ''}</div></article></div>`;
  return `${banner}${kpis}
  <div class="sec"><div class="sec-h"><h3>趋势与分布</h3><span class="sp"></span><div class="fg"><label>时间维度</label><div class="seg" id="raBasis"><button type="button" class="${f.basis === 'cancel' ? 'on' : ''}" data-flash-basis="cancel">注销发生时间</button><button type="button" class="${f.basis === 'start' ? 'on' : ''}" data-flash-basis="start">新办申请时间</button></div></div></div>
  <div class="cols">${flashTrendHtml(trend, s)}${flashHistogramHtml(dist)}</div>
  <p class="note">${f.basis === 'cancel' ? '「注销发生时间」适合监控：每个月新出现多少快闪型注销，不受最近新办的企业还在观察期的影响。' : '「新办申请时间」适合评估：某个月新办的这批企业最终有多少成为快闪型；最近几个月仍在观察期，快闪率会偏低，应结合「观察期内」一起看。'}</p></div>
  <div class="sec"><div class="sec-h"><h3>企业明细</h3><span id="raListCount"></span><span class="sp"></span><button type="button" class="btn sm" id="raFlashExport">导出 Excel</button></div>
    <div class="filters" id="raListHead" style="border:0;padding:0 0 10px;background:none"><div class="chips" id="raStateChips"></div><span class="sp"></span><div class="fg"><label>判定依据</label><div class="seg" id="raSrc">${[['ALL', '全部'], ['CANCEL', '注销单'], ['QCC', '企查查'], ['BOTH', '两者']].map(([k, l]) => `<button type="button" class="${f.src === k ? 'on' : ''}" data-flash-src="${k}">${l}</button>`).join('')}</div></div><input class="in" id="raFlashQ" placeholder="搜索企业名称 / 信用代码" value="${escapeHtml(f.q)}" style="width:210px" aria-label="搜索企业"></div>
    <div class="tw" id="raListBody"></div><div class="pager" id="raPager"></div></div>
  <div class="sec"><div class="sec-h"><h3>口径说明</h3></div><div class="calc" style="background:#fafbfc">
    <b>起始时间</b>：企业最新一次新办办卡（已处理 / 制卡中）的申请日期。企业先申请法人卡、后申请操作员卡时，取较晚的那次。<br>
    <b>注销时间</b>：① 注销申请单的「注销卡时间」（缺失时取申请时间）；② 企查查登记状态为「注销」时的注销日期。没有注销申请单属于正常情况。<br>
    <b>快闪型</b>：任一注销时间与起始时间相差 <b>小于 ${f.T} 天</b>（按日期计算，注销早于起始的不计）。未满 ${f.T} 天且尚未注销为「观察期内」；无注销单且企查查未核验、企查查核验时间早于观察期结束的，无法判定，计入「待核验」，不视为正常。</div></div>`;
}

function flashTrendHtml(trend, s) {
  const f = riskState.flash, items = trend.items;
  const W = 760, H = 270, L = 40, B = 32, T = 26, plot = H - B - T;
  const step = (W - L - 8) / Math.max(1, items.length);
  const grid = (nice) => [0, 1, 2, 3, 4].map(i => { const y = T + plot * i / 4; return `<line x1="${L}" x2="${W - 4}" y1="${y}" y2="${y}" stroke="#eef1f5"/><text x="${L - 8}" y="${y + 4}" text-anchor="end">${Math.round(nice * (1 - i / 4))}</text>`; }).join('');
  if (f.basis === 'cancel') {
    const max = Math.max(5, ...items.map(r => r.flash)), nice = Math.ceil(max / 5) * 5;
    const bars = items.map((r, i) => { const h = plot * r.flash / nice, w = Math.min(26, step * .5);
      return `<g class="g" data-tip="${escapeHtml(r.month)}|快闪注销 ${r.flash} 家"><rect x="${L + i * step}" y="${T}" width="${step}" height="${plot}" fill="transparent"/><rect x="${L + i * step + (step - w) / 2}" y="${T + plot - h}" width="${w}" height="${h}" rx="3" fill="#d64545"/><text x="${L + i * step + step / 2}" y="${H - 10}" text-anchor="middle">${monthLabel(r.month)}</text></g>`; }).join('');
    return `<div class="box"><h5>按注销发生时间 <small>每月新增的快闪型注销（取判定依据中较早的注销日期）</small></h5><div class="chartbox"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="按注销发生月份统计的快闪型企业">${grid(nice)}${bars}</svg><div class="tip"></div></div></div>`;
  }
  const order = [['flash', '#d64545', '快闪型'], ['late', '#e6c48f', '已注销·超阈值'], ['normal', '#cfdcf7', '正常'], ['observing', '#e9edf3', '观察期内'], ['unverified', '#f4f5f7', '待核验'], ['anomaly', '#f1d8a8', '数据异常']];
  const total = r => order.reduce((sum, [k]) => sum + r[k], 0);
  const max = Math.max(5, ...items.map(total)), nice = Math.ceil(max / 50) * 50;
  const bars = items.map((r, i) => { let y = T + plot; const w = Math.min(30, step * .55), x = L + i * step + (step - w) / 2;
    const segs = order.map(([k, c]) => { const h = plot * r[k] / nice; y -= h; return h ? `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${c}"${k === 'unverified' ? ' stroke="#dfe3ea"' : ''}/>` : ''; }).join('');
    const rate = r.flash_rate == null ? '' : `<text x="${x + w / 2}" y="${y - 6}" text-anchor="middle" style="fill:#d64545;font-weight:700">${(r.flash_rate * 100).toFixed(0)}%</text>`;
    const tip = `${r.month} 新办|${order.map(([k, , l]) => `${l} ${r[k]}`).join('|')}`;
    return `<g class="g" data-tip="${escapeHtml(tip)}"><rect x="${L + i * step}" y="${T}" width="${step}" height="${plot}" fill="transparent"/>${segs}${rate}<text x="${L + i * step + step / 2}" y="${H - 10}" text-anchor="middle">${monthLabel(r.month)}</text></g>`; }).join('');
  return `<div class="box"><h5>按新办申请时间（起始） <small>每月新办的企业后来有多少成为快闪型；红字为快闪率</small></h5><div class="chartbox"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="按新办月份统计的企业判定结果">${grid(nice)}${bars}</svg><div class="tip"></div></div><div class="lg">${order.map(([k, c, l]) => `<span><i style="background:${c};${k === 'unverified' ? 'border:1px solid #dfe3ea' : ''}"></i>${l}</span>`).join('')}</div></div>`;
}

function flashHistogramHtml(d) {
  const T = d.threshold_days, bins = d.bins, W = 420, H = 230, L = 30, B = 30, top = 12, plot = H - B - top;
  const max = Math.max(3, ...bins.map(b => b.count)), step = (W - L - 6) / bins.length;
  const bars = bins.map((b, i) => { const h = plot * b.count / max;
    return `<g class="g" data-tip="${b.from}–${b.to} 天|${b.count} 家${b.is_flash ? '（快闪）' : ''}"><rect x="${L + i * step}" y="${top}" width="${step}" height="${plot}" fill="transparent"/><rect x="${L + i * step + 1.5}" y="${top + plot - h}" width="${Math.max(2, step - 3)}" height="${h}" rx="2" fill="${b.is_flash ? '#e7a1a1' : '#d5dbe5'}"/>${i % Math.ceil(bins.length / 8) === 0 ? `<text x="${L + i * step}" y="${H - 10}">${b.from}</text>` : ''}</g>`; }).join('');
  const tx = L + (T / d.bin_width) * step;
  return `<div class="box"><h5>起始到注销的间隔分布 <small>天；红色为小于阈值</small></h5><div class="chartbox"><svg viewBox="0 0 ${W} ${H}" style="height:230px" role="img" aria-label="起始到注销的间隔天数分布"><line x1="${L}" x2="${W - 4}" y1="${top + plot}" y2="${top + plot}" stroke="#e3e8ef"/>${bars}<line x1="${tx}" x2="${tx}" y1="${top}" y2="${top + plot}" stroke="#d64545" stroke-dasharray="4 3"/><text x="${tx + 4}" y="${top + 10}" style="fill:#d64545">阈值 ${T}</text></svg><div class="tip"></div></div></div>`;
}

function setFlashChips(s) {
  const f = riskState.flash, c = s.counts, total = s.scope_companies;
  const chips = ['FLASH', 'OBSERVING', 'UNVERIFIED', 'LATE', 'ANOMALY', 'ALL'].map(k => `<button type="button" class="chip ${f.state === k ? 'on' : ''}" data-flash-state="${k}">${k === 'ALL' ? '全部' : FLASH_STATES[k][0]}<em>${k === 'ALL' ? total : c[k.toLowerCase()]}</em></button>`).join('');
  const holder = document.querySelector('#raStateChips');
  if (holder) holder.innerHTML = chips;
}

async function loadFlashList(mine = riskState.sequence) {
  const f = riskState.flash, target = document.querySelector('#raListBody');
  if (!target) return;
  const stamp = ++riskState.listSequence;
  const q = riskQuery({ ...flashQuery(), state: f.state, source: f.src, q: f.q, page: f.page, page_size: RISK_PAGE_SIZE });
  try {
    const data = await api(`/api/risk-analytics/flash/companies?${q}`);
    if (stamp !== riskState.listSequence || mine !== riskState.sequence) return;
    target.innerHTML = flashRowsHtml(data.items);
    document.querySelector('#raListCount').textContent = `${riskFmt(data.total)} 家`;
    document.querySelector('#raPager').innerHTML = pagerHtml(f.page, data.total, 'data-flash-page');
    document.querySelectorAll('[data-flash-state]').forEach(b => b.classList.toggle('on', b.dataset.flashState === f.state));
    document.querySelectorAll('[data-flash-src]').forEach(b => b.classList.toggle('on', b.dataset.flashSrc === f.src));
  } catch (error) { if (stamp === riskState.listSequence) target.innerHTML = `<div class="empty"><div><h3>加载失败</h3><p>${escapeHtml(error.message)}</p></div></div>`; }
}

function flashRowsHtml(items) {
  if (!items.length) return '<div class="empty"><div><h3>没有符合条件的企业</h3><p>调整分析起点、阈值或筛选条件试试。</p></div></div>';
  const rows = items.map(i => {
    const o = i.cancel_order, q = i.qcc, tone = FLASH_STATES[i.state][1];
    const cancel = o ? `${escapeHtml(o.at || '')}<span class="s">${escapeHtml(o.source === 'APPLICATION_TIME' ? '申请时间（无注销卡时间）' : '注销卡时间')}</span>` : '<span class="s" style="margin:0">无注销单</span>';
    const qcc = !q.checked ? riskPill('gray', '未核验') : q.is_cancelled ? (q.cancel_at ? `${escapeHtml(q.cancel_at)}<span class="s">核验于 ${escapeHtml((q.fetched_at || '').slice(0, 10))}</span>` : riskPill('amber', '日期缺失'))
      : `${escapeHtml(q.status || '存续')}<span class="s">核验于 ${escapeHtml((q.fetched_at || '').slice(0, 10))}</span>`;
    return `<tr><td><strong>${escapeHtml(i.company_name || '企业名称未保存')}</strong><span class="s">${escapeHtml(i.credit_code)}</span></td><td>${escapeHtml(i.start_at)}<span class="s">${i.card_types.map(k => `<span class="pill gray" style="padding:0 7px;font-size:11px;margin-right:4px">${escapeHtml(CARD_NAMES[k] || k)}</span>`).join('')}</span></td><td>${cancel}</td><td>${qcc}</td><td class="r">${i.gap_days != null ? riskPill(i.state === 'FLASH' ? 'red' : 'gray', `${i.gap_days} 天`) : '—'}</td><td>${i.sources.length ? i.sources.map(s => riskPill('blue', SOURCE_NAMES[s])).join(' ') : '—'}</td><td>${riskPill(tone, i.state_label)}</td><td class="r"><button type="button" class="link" data-flash-detail="${escapeHtml(i.credit_code)}">详情</button></td></tr>`;
  }).join('');
  return `<table class="t"><thead><tr><th>企业</th><th>起始时间（最新新办）</th><th>注销单时间</th><th>企查查注销时间</th><th class="r">间隔</th><th>判定依据</th><th>状态</th><th class="r">操作</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function pagerHtml(page, total, attr) {
  const pages = Math.max(1, Math.ceil(total / RISK_PAGE_SIZE)), shown = Math.min(pages, 6);
  const start = Math.min(Math.max(1, page - 2), Math.max(1, pages - shown + 1));
  const numbers = Array.from({ length: shown }, (_, i) => start + i);
  return `<span>第 ${page} / ${pages} 页 · 每页 ${RISK_PAGE_SIZE} 条</span><div class="pg"><button type="button" ${attr}="${page - 1}" ${page <= 1 ? 'disabled' : ''} aria-label="上一页">‹</button>${numbers.map(n => `<button type="button" class="${n === page ? 'on' : ''}" ${attr}="${n}">${n}</button>`).join('')}${start + shown - 1 < pages ? '<span>…</span>' : ''}<button type="button" ${attr}="${page + 1}" ${page >= pages ? 'disabled' : ''} aria-label="下一页">›</button></div>`;
}

// ------------------------------------------------------------------ flash: detail drawer
async function openFlashDetail(code) {
  openRiskDrawer('加载中…', '', '<div class="empty"><div><span class="spin"></span>正在读取…</div></div>');
  try {
    const d = await api(`/api/risk-analytics/flash/companies/${encodeURIComponent(code)}?${riskQuery(flashQuery())}`);
    const c = d.company, T = d.threshold_days;
    const events = [];
    if (d.first_application_no && d.first_apply_at !== c.start_at) events.push(`<div class="ev"><b>此前的新办申请</b>${escapeHtml(d.first_apply_at)}<small>${escapeHtml(d.first_application_no)}</small></div>`);
    events.push(`<div class="ev start"><b>最新新办申请（起始时间）</b>${escapeHtml(c.start_at)}<small>${escapeHtml(c.start_application_no)} · ${c.card_types.map(k => CARD_NAMES[k] || k).join(' + ') || '卡类型未提供'}</small></div>`);
    d.calculation.filter(x => x.source === 'CANCEL_ORDER').forEach(x => events.push(`<div class="ev ${x.within_threshold ? 'hit' : ''}"><b>注销申请单${x.used ? '' : '（未采用）'}</b>${escapeHtml(x.at || '无注销时间')}<small>${escapeHtml(x.ref)} · ${escapeHtml(x.status)}${x.ignored_reason ? ` · ${escapeHtml(x.ignored_reason)}` : ''}</small></div>`));
    if (c.qcc.checked) events.push(`<div class="ev ${d.calculation.some(x => x.source === 'QCC' && x.within_threshold) ? 'hit' : ''}"><b>企查查登记状态：${escapeHtml(c.qcc.status || '未知')}</b>${escapeHtml(c.qcc.cancel_at || '无注销日期')}<small>核验于 ${escapeHtml((c.qcc.fetched_at || '').slice(0, 10))}</small></div>`);
    else events.push('<div class="ev"><b>企查查登记状态</b>尚未核验<small>可在「补查企业状态」中核验，会调用企查查收费接口</small></div>');
    const line = x => {
      const name = SOURCE_NAMES[x.source];
      if (!x.at) return `<span class="no">${name}：${x.ignored_reason ? escapeHtml(x.ignored_reason) : '无注销日期'}</span>`;
      if (!x.used) return `<span class="no">${name}：${escapeHtml(x.at)} 不计入（${escapeHtml(x.ignored_reason || '')}）</span>`;
      return `${name}：${escapeHtml(x.at)} − ${escapeHtml(c.start_at)} = <b>${x.gap_days} 天</b> ${x.within_threshold ? `<span class="ok">&lt; ${T} 天 ✓</span>` : `<span class="no">≥ ${T} 天</span>`}`;
    };
    const calc = `<div class="calc">${d.calculation.map(line).join('<br>') || '<span class="no">没有注销单，企查查也没有注销记录</span>'}<br>结论：${riskPill(FLASH_STATES[c.state][1], c.state_label)}${d.reason_text ? ` <span class="no">${escapeHtml(d.reason_text)}</span>` : ''}</div>`;
    openRiskDrawer(c.company_name || '企业名称未保存', c.credit_code, `<h6>时间线</h6><div class="tl">${events.join('')}</div><h6>判定过程（阈值 ${T} 天）</h6>${calc}`);
  } catch (error) { openRiskDrawer('加载失败', '', `<p>${escapeHtml(error.message)}</p>`); }
}

// ------------------------------------------------------------------ three anomaly
function threeFilterHtml() {
  const t = riskState.three;
  return `<div class="fg"><label>申请时间</label><div class="chips" id="raRange">${[['ytd', '今年以来'], ['h1', '近 6 个月'], ['q1', '近 3 个月'], ['all', '全部']].map(([k, l]) => `<button type="button" class="chip" data-three-range="${k}">${l}</button>`).join('')}</div><input class="in" type="date" id="raFrom" value="${escapeHtml(t.range === 'all' ? '' : t.from)}" aria-label="开始日期"> 至 <input class="in" type="date" id="raTo" value="${escapeHtml(t.to)}" aria-label="结束日期"></div>
  <span class="sepv"></span><div class="fg"><label>统计口径</label><div class="seg" id="raMode"><button type="button" data-three-mode="app">按申请单</button><button type="button" data-three-mode="company">按企业（去重）</button></div></div>`;
}

function syncThreeFilters() {
  const t = riskState.three;
  document.querySelectorAll('[data-three-range]').forEach(b => b.classList.toggle('on', b.dataset.threeRange === t.range));
  document.querySelectorAll('[data-three-mode]').forEach(b => b.classList.toggle('on', b.dataset.threeMode === t.mode));
}

async function loadThree(mine = ++riskState.sequence) {
  const body = document.querySelector('#riskBody'), t = riskState.three;
  syncThreeFilters();
  body.classList.add('loading');
  try {
    const q = riskQuery(threeQuery());
    const [summary, trend] = await Promise.all([api(`/api/risk-analytics/three-anomaly/summary?${q}`), api(`/api/risk-analytics/three-anomaly/trend?${q}`)]);
    if (mine !== riskState.sequence) return;
    body.innerHTML = threeBodyHtml(summary, trend.items);
    setThreeChips(summary);
    await loadThreeList(mine);
  } catch (error) {
    if (mine === riskState.sequence) body.innerHTML = `<div class="empty"><div><h3>加载失败</h3><p>${escapeHtml(error.message)}</p></div></div>`;
  } finally { body.classList.remove('loading'); }
}

function threeBodyHtml(s, items) {
  const t = riskState.three, low = s.coverage_rate < 0.5;
  const banner = `<div class="cov ${low ? 'warn' : ''}"><div><div class="big">${riskRate(s.coverage_rate)}<small>%</small></div></div><div class="meter"><span>企业核验覆盖（范围内新办申请单 ${riskFmt(s.total_applications)} 张）</span><div class="bar"><i style="width:${s.coverage_rate * 100}%"></i></div></div><div class="facts"><span>已完成核验<b>${riskFmt(s.verified)} 张</b></span><span>未核验<b>${riskFmt(s.unverified)} 张</b></span></div><button type="button" class="btn sm" id="raThreeInfo">如何补充核验？</button></div>`;
  const kpis = `<div class="kpis">
    <article class="kpi"><h4>三异申请单</h4><div class="n red">${riskFmt(s.three_anomaly_applications)}<small>张</small></div><div class="s">占已核验 <b>${riskPct(s.three_anomaly_applications, s.verified)}%</b></div></article>
    <article class="kpi"><h4>三异企业（去重）</h4><div class="n red">${riskFmt(s.three_anomaly_companies)}<small>家</small></div><div class="s">按统一社会信用代码去重</div></article>
    <article class="kpi"><h4>同时命中多类</h4><div class="n">${riskFmt(s.multi_type)}<small>张</small></div><div class="s">一张申请单命中 2 类及以上</div></article>
    <article class="kpi"><h4>类型分布</h4><div class="tb" style="margin-top:6px">${Object.entries(RISK_TYPES).map(([k, [l, c]]) => `<div class="row" style="grid-template-columns:62px 1fr 34px;gap:8px"><span>${l}</span><div class="bar" style="margin:0"><i style="width:${s.three_anomaly_applications ? s.by_type[k] / s.three_anomaly_applications * 100 : 0}%;background:${c}"></i></div><b>${s.by_type[k]}</b></div>`).join('')}</div></article></div>`;
  const W = 760, H = 270, L = 40, B = 32, T = 14, plot = H - B - T, step = (W - L - 8) / Math.max(1, items.length);
  const max = Math.max(5, ...items.map(m => m.abnormal + m.dishonest + m.enforcement)), nice = Math.ceil(max / 5) * 5;
  const grid = [0, 1, 2, 3, 4].map(i => { const y = T + plot * i / 4; return `<line x1="${L}" x2="${W - 4}" y1="${y}" y2="${y}" stroke="#eef1f5"/><text x="${L - 8}" y="${y + 4}" text-anchor="end">${Math.round(nice * (1 - i / 4))}</text>`; }).join('');
  const bars = items.map((m, i) => { let y = T + plot; const w = Math.min(28, step * .55), x = L + i * step + (step - w) / 2;
    const segs = Object.keys(RISK_TYPES).map(k => { if (t.types.size && !t.types.has(k)) return ''; const h = plot * m[k] / nice; y -= h; return h ? `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${RISK_TYPES[k][1]}"/>` : ''; }).join('');
    return `<g class="g" data-tip="${escapeHtml(`${m.month}|三异申请单 ${m.applications} 张|经营异常 ${m.abnormal}|失信核查 ${m.dishonest}|被执行核查 ${m.enforcement}`)}"><rect x="${L + i * step}" y="${T}" width="${step}" height="${plot}" fill="transparent"/>${segs}<text x="${L + i * step + step / 2}" y="${H - 10}" text-anchor="middle">${monthLabel(m.month)}</text></g>`; }).join('');
  const o = s.overlap, hit = s.three_anomaly_applications;
  const overlapRows = [['仅经营异常', o.only_abnormal], ['仅失信核查', o.only_dishonest], ['仅被执行核查', o.only_enforcement], ['命中两类', o.two], ['命中三类', o.three]];
  const chart = `<div class="box"><h5>按申请时间 <small>每月三异申请单，按命中类型堆叠；同一张申请单命中多类时会重复堆叠，悬停显示去重数</small></h5><div class="chartbox"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="按申请月份统计的三异申请单">${grid}${bars}</svg><div class="tip"></div></div><div class="lg">${Object.entries(RISK_TYPES).map(([k, [l, c]]) => `<span><i style="background:${c}"></i>${l}</span>`).join('')}</div></div>`;
  const overlap = `<div class="box"><h5>类型交叉 <small>已核验申请单中的命中情况</small></h5><div class="tb">${overlapRows.map(([l, n]) => `<div class="row" style="grid-template-columns:92px 1fr 56px"><span>${l}</span><div class="bar" style="margin:0"><i style="width:${hit ? n / hit * 100 : 0}%"></i></div><b>${n}<small>${riskPct(n, hit, 0)}%</small></b></div>`).join('')}</div><p class="note" style="margin-top:12px">三异 = 经营异常（未移出）、失信核查、被执行核查任一命中。企查查登记状态为「注销」不属于三异，在快闪型企业中另行统计。</p></div>`;
  return `${banner}${kpis}<div class="sec"><div class="sec-h"><h3>趋势与构成</h3></div><div class="cols">${chart}${overlap}</div></div>
  <div class="sec"><div class="sec-h"><h3 id="raThreeTitle">${t.mode === 'app' ? '三异申请单' : '三异企业'}明细</h3><span id="raListCount"></span><span class="sp"></span><button type="button" class="btn sm" id="raThreeExport">导出 Excel</button></div>
    <div class="filters" style="border:0;padding:0 0 10px;background:none"><div class="chips" id="raTypeChips"></div><span class="sp"></span><input class="in" id="raThreeQ" placeholder="搜索申请单号 / 企业名称 / 信用代码" value="${escapeHtml(t.q)}" style="width:250px" aria-label="搜索三异申请单"></div>
    <div class="tw" id="raListBody"></div><div class="pager" id="raPager"></div></div>
  <div class="sec"><div class="sec-h"><h3>口径说明</h3></div><div class="calc" style="background:#fafbfc"><b>数据来源</b>：新办申请单审核时 N-C08 规则对企查查的核验快照（经营异常、失信核查、被执行核查）；每张申请单取其最近一次可用的核验结果。<br><b>统计范围</b>：只统计已完成核验的申请单；批量审核默认不调用企查查，所以未核验的申请单不在统计内，也不视为正常。<br><b>时间</b>：按新办申请单的申请时间归属。</div></div>`;
}

function setThreeChips(s) {
  const t = riskState.three, holder = document.querySelector('#raTypeChips');
  if (!holder) return;
  holder.innerHTML = `<button type="button" class="chip ${t.types.size === 0 ? 'on' : ''}" data-three-type="ALL">任一类型<em>${s.three_anomaly_applications}</em></button>`
    + Object.entries(RISK_TYPES).map(([k, [l]]) => `<button type="button" class="chip ${t.types.has(k) ? 'on' : ''}" data-three-type="${k}">${l}<em>${s.by_type[k]}</em></button>`).join('');
}

async function loadThreeList(mine = riskState.sequence) {
  const t = riskState.three, target = document.querySelector('#raListBody');
  if (!target) return;
  const stamp = ++riskState.listSequence;
  const q = riskQuery({ ...threeQuery(), types: [...t.types].join(','), q: t.q, mode: t.mode, page: t.page, page_size: RISK_PAGE_SIZE });
  try {
    const data = await api(`/api/risk-analytics/three-anomaly/applications?${q}`);
    if (stamp !== riskState.listSequence || mine !== riskState.sequence) return;
    target.innerHTML = threeRowsHtml(data.items);
    document.querySelector('#raListCount').textContent = `${riskFmt(data.total)} ${t.mode === 'app' ? '张' : '家'}`;
    document.querySelector('#raPager').innerHTML = pagerHtml(t.page, data.total, 'data-three-page');
    document.querySelectorAll('[data-three-type]').forEach(b => b.classList.toggle('on', b.dataset.threeType === 'ALL' ? t.types.size === 0 : t.types.has(b.dataset.threeType)));
  } catch (error) { if (stamp === riskState.listSequence) target.innerHTML = `<div class="empty"><div><h3>加载失败</h3><p>${escapeHtml(error.message)}</p></div></div>`; }
}

function threeRowsHtml(items) {
  if (!items.length) return '<div class="empty"><div><h3>没有符合条件的记录</h3><p>已核验申请单中没有命中所选类型，或调整时间范围。</p></div></div>';
  const mode = riskState.three.mode;
  const rows = items.map(a => `<tr><td><strong>${escapeHtml(a.application_no)}</strong>${mode === 'company' ? `<span class="s">该企业共 ${a.app_count} 张三异申请单</span>` : ''}</td><td>${escapeHtml(a.company_name || '企业名称未保存')}<span class="s">${escapeHtml(a.credit_code)}</span></td><td>${escapeHtml((a.application_time || '').slice(0, 10))}</td><td><div class="pills">${a.types.map(k => `<span class="pill" style="background:${RISK_TYPES[k][1]}22;color:${k === 'abnormal' ? '#3b5fc0' : k === 'dishonest' ? '#b83a3a' : '#9a6516'}">${RISK_TYPES[k][0]} ${a.counts[k]}</span>`).join('')}</div></td><td>${escapeHtml((a.checked_at || '').slice(0, 10))}</td><td class="r"><button type="button" class="link" data-three-detail="${escapeHtml(a.application_no)}">详情</button></td></tr>`).join('');
  return `<table class="t"><thead><tr><th>${mode === 'app' ? '申请单号' : '最近申请单号'}</th><th>企业</th><th>申请时间</th><th>命中类型（记录数）</th><th>核验时间</th><th class="r">操作</th></tr></thead><tbody>${rows}</tbody></table>`;
}

async function openThreeDetail(no) {
  openRiskDrawer('加载中…', '', '<div class="empty"><div><span class="spin"></span>正在读取…</div></div>');
  try {
    const d = await api(`/api/risk-analytics/three-anomaly/applications/${encodeURIComponent(no)}`);
    const fields = {
      abnormal: [['AddReason', '列入原因'], ['AddDate', '列入日期'], ['DecisionOffice', '作出决定机关']],
      dishonest: [['Anno', '案号'], ['Liandate', '立案日期'], ['Executegov', '执行法院'], ['ActionRemark', '失信行为']],
      enforcement: [['Anno', '案号'], ['Liandate', '立案时间'], ['ExecuteGov', '执行法院'], ['Biaodi', '执行标的（元）']],
    };
    const section = ([key, s]) => `<h6>${escapeHtml(s.label)} · ${s.hit ? `${s.count} 条` : s.complete ? '未发现记录' : '未完成核验'}</h6>${s.records.length ? `<div class="tw"><table class="mini"><tr>${fields[key].map(([, l]) => `<th>${l}</th>`).join('')}</tr>${s.records.map(r => `<tr>${fields[key].map(([k]) => `<td>${escapeHtml(r[k] ?? '未提供')}</td>`).join('')}</tr>`).join('')}</table></div>` : ''}`;
    openRiskDrawer(d.company_name || '企业名称未保存', `${d.application_no} · 申请时间 ${(d.application_time || '').slice(0, 10)}`,
      `<p style="color:var(--faint);font-size:12.5px">以下为审核时保存的企查查核验快照（核验于 ${escapeHtml((d.checked_at || '').slice(0, 10))}），不会重新查询企查查。</p>${Object.entries(d.sections).map(section).join('')}`,
      `<button type="button" class="btn" data-open-audit="${escapeHtml(d.audit_id)}">打开新办审核详情</button>`);
  } catch (error) { openRiskDrawer('加载失败', '', `<p>${escapeHtml(error.message)}</p>`); }
}

// ------------------------------------------------------------------ drawer / modal / paid look-ups
function openRiskDrawer(title, sub, html, foot = '') {
  document.querySelector('#riskDrawerTitle').textContent = title;
  document.querySelector('#riskDrawerSub').textContent = sub;
  document.querySelector('#riskDrawerBody').innerHTML = html;
  const f = document.querySelector('#riskDrawerFoot');
  f.hidden = !foot;
  f.innerHTML = foot;
  document.querySelector('#riskDrawer').classList.add('open');
}
function closeRiskDrawer() { document.querySelector('#riskDrawer')?.classList.remove('open'); }
function openRiskModal(html) { document.querySelector('#riskModalBox').innerHTML = html; document.querySelector('#riskModal').hidden = false; }
function closeRiskModal() { document.querySelector('#riskModal').hidden = true; riskState.pollStop?.(); }

async function openEnrichModal() {
  openRiskModal('<h3>补查企业登记状态</h3><div class="mb"><span class="spin"></span>正在估算…</div>');
  try {
    const open = (await api('/api/risk-analytics/enrichment/jobs')).items.find(j => ['PAUSED_ACCOUNT', 'INTERRUPTED', 'RUNNING', 'PENDING'].includes(j.status) && j.total > j.completed + j.failed);
    if (open) {
      openRiskModal(`<h3>补查企业登记状态</h3><div class="mb"><p style="margin:6px 0">有一个补查任务还没有做完，先处理它。</p><div id="raJobBox"></div></div><div class="ma"><button type="button" class="btn" id="raModalClose">关闭</button></div>`);
      return pollEnrichJob(open.job_id);
    }
    const e = await api('/api/risk-analytics/enrichment/estimate', { method: 'POST', body: JSON.stringify(flashQuery()) });
    const cap = Math.min(200, Math.max(1, e.estimated_calls));
    openRiskModal(`<h3>补查企业登记状态</h3><div class="mb"><p style="margin:6px 0">只调用企查查「${escapeHtml(e.interface)}」接口，获取登记状态和注销日期，每家企业最多一次，失败不重试。</p>
      <div class="est"><span>待补查企业</span><b>${riskFmt(e.companies)} 家</b><span>每家调用</span><b>${e.calls_per_company} 次</b><span>预计调用</span><b>${riskFmt(e.estimated_calls)} 次</b><span>本次调用上限</span><b><input class="in" id="raCap" type="number" min="1" max="${e.max_allowed}" value="${cap}" style="width:90px;height:30px;text-align:right"> 次</b></div>
      <div class="warnline">企查查接口按次收费。任务不会超过上限，剩余的企业留待下次；优先补查已有注销单的企业，其次是最近新办的企业。</div>
      ${e.configured ? '' : '<div class="warnline" style="margin-top:8px;background:#fdeceb;color:#d64545">企查查 Key 或 SecretKey 尚未配置，请先到「设置」里配置，否则不能创建任务。</div>'}
      <div id="raJobBox"></div></div>
      <div class="ma"><button type="button" class="btn" id="raModalClose">关闭</button><button type="button" class="btn pri" id="raCreateJob" ${e.configured && e.companies ? '' : 'disabled'}>创建补查任务</button></div>`);
  } catch (error) { openRiskModal(`<h3>补查企业登记状态</h3><div class="mb">${escapeHtml(error.message)}</div><div class="ma"><button type="button" class="btn" id="raModalClose">关闭</button></div>`); }
}

async function createEnrichJob() {
  const cap = Number(document.querySelector('#raCap').value);
  const button = document.querySelector('#raCreateJob');
  button.disabled = true;
  try {
    const job = await api('/api/risk-analytics/enrichment/jobs', { method: 'POST', body: JSON.stringify({ ...flashQuery(), max_calls: cap }) });
    pollEnrichJob(job.job_id);
  } catch (error) { toast(error.message); button.disabled = false; }
}

function pollEnrichJob(jobId) {
  let stopped = false;
  riskState.pollStop = () => { stopped = true; };
  const box = document.querySelector('#raJobBox');
  const labels = { PENDING: '等待开始', RUNNING: '正在补查', COMPLETED: '已完成', CANCELLING: '正在取消', CANCELLED: '已取消', FAILED: '失败', INTERRUPTED: '已中断', PAUSED_ACCOUNT: '已暂停' };
  const tick = async () => {
    if (stopped || !document.querySelector('#raJobBox')) return;
    try {
      const job = await api(`/api/risk-analytics/enrichment/jobs/${jobId}`);
      const done = ['COMPLETED', 'CANCELLED', 'FAILED', 'INTERRUPTED', 'PAUSED_ACCOUNT'].includes(job.status);
      document.querySelector('#raJobBox').innerHTML = `<p style="margin:12px 0 4px"><b>${labels[job.status] || job.status}</b> · 已调用 ${job.used_calls} / 上限 ${job.max_calls} 次 · 成功 ${job.completed} · 失败 ${job.failed}</p><div class="ra-meter"><i style="width:${job.total ? Math.min(100, (job.completed + job.failed) / job.total * 100) : 0}%"></i></div>${job.message ? `<p class="ra-reasons">${escapeHtml(job.message)}</p>` : ''}${job.errors?.length ? `<p class="ra-reasons">失败示例：${escapeHtml(job.errors[0].credit_code)}：${escapeHtml(job.errors[0].error)}</p>` : ''}${done ? '' : `<button type="button" class="btn sm" data-cancel-job="${jobId}" style="margin-top:8px">取消任务</button>`}`;
      const stoppedWithRest = ['PAUSED_ACCOUNT', 'INTERRUPTED'].includes(job.status) && job.total > job.completed + job.failed && job.used_calls < job.max_calls;
      if (stoppedWithRest) {
        document.querySelector('#raJobBox').insertAdjacentHTML('beforeend', `<div class="warnline" style="margin-top:10px">${job.status === 'PAUSED_ACCOUNT' ? '企查查账户有问题，任务已自动暂停。' : '服务重启时任务中断。'}已查过的 ${job.completed} 家不会再调用；还剩 ${job.total - job.completed - job.failed} 家。</div><div style="margin-top:10px;display:flex;gap:8px"><button type="button" class="btn pri sm" data-resume-enrich="${jobId}">继续补查</button><button type="button" class="btn sm" data-cancel-job="${jobId}">放弃剩余</button></div>`);
      }
      if (done) { stopped = true; loadFlash(); return; }
    } catch (error) { document.querySelector('#raJobBox').textContent = error.message; return; }
    setTimeout(tick, 1000);
  };
  tick();
}

// ------------------------------------------------------------------ events
function setFlashT(value) {
  const n = Math.round(Number(value));
  if (!Number.isFinite(n) || n < 1 || n > 720) { toast('阈值必须是 1 到 720 之间的整数天数'); syncFlashFilters(); return false; }
  riskState.flash.T = n;
  riskState.flash.page = 1;
  return true;
}

function bindRiskEvents() {
  document.querySelector('#analysisParts').addEventListener('click', e => { const b = e.target.closest('[data-analysis-part]'); if (b) setAnalysisPart(b.dataset.analysisPart); });
  document.querySelector('#riskTabs').addEventListener('click', e => { const b = e.target.closest('[data-ra-tab]'); if (b) setRiskTab(b.dataset.raTab); });
  document.querySelector('#riskDrawerClose').addEventListener('click', closeRiskDrawer);
  document.querySelector('#riskModal').addEventListener('click', e => {
    if (e.target.id === 'riskModal' || e.target.id === 'raModalClose') closeRiskModal();
    if (e.target.id === 'raCreateJob') createEnrichJob();
    const resume = e.target.closest('[data-resume-enrich]');
    if (resume) {
      resume.disabled = true;
      api(`/api/risk-analytics/enrichment/jobs/${resume.dataset.resumeEnrich}/resume`, { method: 'POST' }).then(job => pollEnrichJob(job.job_id)).catch(err => { toast(err.message); resume.disabled = false; });
    }
    const cancel = e.target.closest('[data-cancel-job]');
    if (cancel) api(`/api/risk-analytics/enrichment/jobs/${cancel.dataset.cancelJob}/cancel`, { method: 'POST' }).then(() => { if (!riskState.pollStop || document.querySelector('#raJobBox')) pollEnrichJob(cancel.dataset.cancelJob); }).catch(err => toast(err.message));
  });
  document.querySelector('#riskDrawer').addEventListener('click', e => { const o = e.target.closest('[data-open-audit]'); if (o && typeof openAuditDetail === 'function') openAuditDetail(o.dataset.openAudit); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') { closeRiskDrawer(); closeRiskModal(); } });

  const filters = document.querySelector('#riskFilters');
  let debounce;
  const later = fn => { clearTimeout(debounce); debounce = setTimeout(fn, 250); };
  filters.addEventListener('click', async e => {
    const f = riskState.flash, t = riskState.three;
    let b;
    if ((b = e.target.closest('[data-flash-since]'))) { f.sinceRange = b.dataset.flashSince; f.since = riskRangeStart(f.sinceRange); f.page = 1; loadFlash(); }
    else if ((b = e.target.closest('[data-flash-t]'))) { if (setFlashT(b.dataset.flashT)) loadFlash(); }
    else if (e.target.closest('#raTMinus')) { if (setFlashT(f.T - (f.T > 60 ? 10 : 5))) loadFlash(); }
    else if (e.target.closest('#raTPlus')) { if (setFlashT(f.T + (f.T >= 60 ? 10 : 5))) loadFlash(); }
    else if (e.target.closest('#raSaveDefault')) {
      try { await api('/api/risk-analytics/settings', { method: 'PUT', body: JSON.stringify({ flash_since: f.since, flash_threshold_days: f.T }) }); toast('已保存为默认：分析起点和快闪阈值'); }
      catch (error) { toast(error.message); }
    }
    else if ((b = e.target.closest('[data-three-range]'))) { t.range = b.dataset.threeRange; t.from = riskRangeStart(t.range); t.to = riskState.today; t.page = 1; loadThree(); document.querySelector('#raFrom').value = t.range === 'all' ? '' : t.from; document.querySelector('#raTo').value = t.to; }
    else if ((b = e.target.closest('[data-three-mode]'))) { t.mode = b.dataset.threeMode; t.page = 1; loadThree(); }
  });
  filters.addEventListener('change', e => {
    const f = riskState.flash, t = riskState.three;
    if (e.target.id === 'raSinceDate') { if (!e.target.value) return syncFlashFilters(); f.since = e.target.value; f.sinceRange = ''; f.page = 1; loadFlash(); }
    else if (e.target.id === 'raT') { if (setFlashT(e.target.value)) loadFlash(); }
    else if (e.target.id === 'raFrom' || e.target.id === 'raTo') {
      const from = document.querySelector('#raFrom').value, to = document.querySelector('#raTo').value;
      if (from && to && from > to) return toast('开始日期不能晚于结束日期');
      t.from = from; t.to = to; t.range = from ? '' : 'all'; t.page = 1; loadThree();
    }
  });

  const body = document.querySelector('#riskBody');
  body.addEventListener('click', e => {
    const f = riskState.flash, t = riskState.three;
    let b;
    if ((b = e.target.closest('[data-risk-go]'))) return setRiskTab(b.dataset.riskGo);
    if ((b = e.target.closest('[data-flash-basis]'))) { f.basis = b.dataset.flashBasis; return loadFlash(); }
    if ((b = e.target.closest('[data-flash-state]'))) { f.state = b.dataset.flashState; f.page = 1; return loadFlashList(); }
    if ((b = e.target.closest('[data-flash-src]'))) { f.src = b.dataset.flashSrc; f.page = 1; return loadFlashList(); }
    if ((b = e.target.closest('[data-flash-page]'))) { f.page = Math.max(1, Number(b.dataset.flashPage)); return loadFlashList(); }
    if ((b = e.target.closest('[data-flash-detail]'))) return openFlashDetail(b.dataset.flashDetail);
    if (e.target.closest('#raEnrich')) return openEnrichModal();
    if (e.target.closest('#raFlashExport')) { window.location.href = `/api/risk-analytics/flash/companies/export?${riskQuery({ ...flashQuery(), state: f.state, source: f.src, q: f.q })}`; return; }
    if ((b = e.target.closest('[data-three-type]'))) { const k = b.dataset.threeType; if (k === 'ALL') t.types.clear(); else if (t.types.has(k)) t.types.delete(k); else t.types.add(k); t.page = 1; return loadThree(); }
    if ((b = e.target.closest('[data-three-page]'))) { t.page = Math.max(1, Number(b.dataset.threePage)); return loadThreeList(); }
    if ((b = e.target.closest('[data-three-detail]'))) return openThreeDetail(b.dataset.threeDetail);
    if (e.target.closest('#raThreeExport')) { window.location.href = `/api/risk-analytics/three-anomaly/applications/export?${riskQuery({ ...threeQuery(), types: [...t.types].join(','), q: t.q, mode: t.mode })}`; return; }
    if (e.target.closest('#raThreeInfo')) return openRiskModal('<h3>如何补充核验？</h3><div class="mb"><p>三异统计只使用<b>审核时</b>对企查查的核验结果，所以不能像「快闪型企业」那样批量补查，否则结果就不再是「申请单审核当时」的状态。</p><p>要补充核验，请对未核验的新办申请单重新做一次<b>实时审核</b>（保持「企业核验」开启）；批量审核默认不调用企查查。每次核验都会调用企查查收费接口。</p></div><div class="ma"><button type="button" class="btn pri" id="raModalClose">知道了</button></div>');
  });
  body.addEventListener('input', e => {
    if (e.target.id === 'raFlashQ') later(() => { riskState.flash.q = e.target.value.trim(); riskState.flash.page = 1; loadFlashList(); });
    if (e.target.id === 'raThreeQ') later(() => { riskState.three.q = e.target.value.trim(); riskState.three.page = 1; loadThreeList(); });
  });
  body.addEventListener('pointermove', e => {
    const holder = e.target.closest('.chartbox'), tip = holder?.querySelector('.tip'), g = e.target.closest('[data-tip]');
    if (!tip) return;
    if (!g) { tip.classList.remove('on'); return; }
    tip.innerHTML = g.dataset.tip.split('|').map((x, i) => (i ? escapeHtml(x) : `<b>${escapeHtml(x)}</b>`)).join('<br>');
    const box = holder.getBoundingClientRect();
    tip.classList.add('on');
    tip.style.left = `${Math.min(e.clientX - box.left + 14, box.width - 170)}px`;
    tip.style.top = `${e.clientY - box.top + 14}px`;
  });
  body.addEventListener('pointerleave', () => document.querySelectorAll('#riskPart .tip').forEach(t => t.classList.remove('on')));
}
