const state = {
  audit: null,
  applications: [],
  history: [],
  jobs: [],
  rules: [],
  selected: new Set(),
};

const SINGLE_SHOWCASE = {
  audit_id: "SHOWCASE-SINGLE",
  application_no: "展示样例-001",
  company_name: "某示例供应链企业（非真实数据）",
  application_status: "展示模式",
  application_time: "2026-08-20T09:30:00+08:00",
  created_at: "2026-08-24T10:18:00+08:00",
  rule_set_version: "1.0.0",
  audit_scope: "showcase",
  risk_level: "HIGH",
  stage_results: [
    {
      stage: "AGENT",
      stage_name: "经办人审核",
      risk_level: "LOW",
      opinion: "联系电话在近期申请中出现重复使用线索，暂未发现跨企业集中代办，建议结合原始材料人工确认。",
    },
    {
      stage: "COMPANY",
      stage_name: "公司审核",
      risk_level: "HIGH",
      opinion: "企业成立时间较短且注册地址存在多企业共用线索；企查查接口接入后应进一步核验登记状态和历史变更。",
    },
    {
      stage: "OPERATOR",
      stage_name: "操作员审核",
      risk_level: "MEDIUM_HIGH",
      opinion: "操作员在多家企业申请中出现关联线索，建议重点核对劳动关系、授权材料及实际操作人身份。",
    },
  ],
  rule_results: [
    { rule_id: "R005", rule_name: "多家公司对应同一地址", status: "HIT", summary: "示例：发现注册地址复用线索。", evidence: [] },
    { rule_id: "R009", rule_name: "企业短期内办理后注销", status: "NOT_EVALUATED", summary: "示例：等待企业外部信息接口补充生命周期数据。", evidence: [] },
    { rule_id: "R002", rule_name: "同一操作员关联多家企业", status: "HIT", summary: "示例：操作员存在跨企业关联线索。", evidence: [] },
  ],
  summary: {
    risk_summary: "展示样例命中公司和操作员关联风险，综合风险等级为高风险；该内容仅用于演示界面，不代表任何真实申请。",
  },
};

const BATCH_SHOWCASE = [
  {
    application_no: "展示样例-001",
    company_name: "某示例供应链企业",
    stage_results: [
      { stage: "AGENT", stage_name: "经办人审核", risk_level: "NONE", opinion: "历史关联规则暂未发现明显异常。" },
      { stage: "COMPANY", stage_name: "公司审核", risk_level: "HIGH", opinion: "成立时间较短且地址存在复用线索，建议重点核查企业登记状态。" },
      { stage: "OPERATOR", stage_name: "操作员审核", risk_level: "LOW", opinion: "联系电话存在重复使用提醒，建议核对授权材料。" },
    ],
  },
  {
    application_no: "展示样例-002",
    company_name: "某示例科技企业",
    stage_results: [
      { stage: "AGENT", stage_name: "经办人审核", risk_level: "MEDIUM_HIGH", opinion: "经办人在短时间内关联多家企业申请，建议核实是否为合规代理。" },
      { stage: "COMPANY", stage_name: "公司审核", risk_level: "NONE", opinion: "现有规则暂未发现明显企业风险。" },
      { stage: "OPERATOR", stage_name: "操作员审核", risk_level: "HIGH", opinion: "操作员跨企业任职线索明显，建议人工重点复核。" },
    ],
  },
  {
    application_no: "展示样例-003",
    company_name: "某示例贸易企业",
    stage_results: [
      { stage: "AGENT", stage_name: "经办人审核", risk_level: "UNKNOWN", opinion: "缺少必要身份核验结果，当前无法形成完整判断。" },
      { stage: "COMPANY", stage_name: "公司审核", risk_level: "MEDIUM_HIGH", opinion: "企业信息需通过企查查接口补充核验，建议暂缓形成最终意见。" },
      { stage: "OPERATOR", stage_name: "操作员审核", risk_level: "UNKNOWN", opinion: "操作员材料不完整，待补充后重新审核。" },
    ],
  },
];

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `请求失败（${response.status}）`);
  }
  return response.json();
}

function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => element.classList.remove("show"), 2800);
}

function riskText(level) {
  return ({
    HIGH: "高风险",
    MEDIUM_HIGH: "较高风险",
    LOW: "低风险提醒",
    NONE: "无明显风险",
    UNKNOWN: "未核验或信息不足",
  })[level] || level || "未核验或信息不足";
}

function riskIndicator(level, compact = false) {
  const safeLevel = ["HIGH", "MEDIUM_HIGH", "LOW", "NONE", "UNKNOWN"].includes(level) ? level : "UNKNOWN";
  return `<span class="risk-indicator risk-${safeLevel} ${compact ? "compact" : ""}"><i aria-hidden="true"></i>${escapeHtml(riskText(safeLevel))}</span>`;
}

function statusText(status) {
  return ({ HIT: "命中", NOT_HIT: "未命中", NOT_EVALUATED: "未核验", ERROR: "执行异常" })[status] || status;
}

function formatDate(value) {
  return value ? new Date(value).toLocaleString("zh-CN") : "时间未提供";
}

function setView(view) {
  $$(".nav-item").forEach((item) => item.classList.toggle("active", item.dataset.view === view));
  $$(".view").forEach((item) => item.classList.remove("active"));
  $(`#${view}View`).classList.add("active");
  $("#pageTitle").textContent = ({ single: "单笔审核", batch: "批量审核", rules: "规则清单" })[view];
  if (view === "batch" && !state.applications.length) loadBatchApplications();
  if (view === "rules") loadRules();
}

async function loadHealth() {
  try {
    const data = await api("/api/health");
    const source = data.data_source;
    $("#versionText").textContent = `版本 ${data.version}`;
    $("#sourceDot").className = `status-dot ${source.available ? "ok" : "error"}`;
    $("#sourceStatus").textContent = source.available ? "数据源已连接" : "数据源未连接";
    $("#sourceDetail").textContent = source.available
      ? `${source.record_count} 条 · ${source.source_version.slice(0, 8)}`
      : source.warnings?.[0] || source.path;
    $("#statTotal").textContent = source.available ? source.record_count : "0";
  } catch (error) {
    $("#sourceDot").className = "status-dot error";
    $("#sourceStatus").textContent = "服务异常";
    $("#sourceDetail").textContent = error.message;
  }
}

async function loadHistory() {
  const list = $("#historyList");
  list.classList.add("loading");
  try {
    const query = encodeURIComponent($("#historySearchInput").value.trim());
    const data = await api(`/api/audits/history/search?query=${query}&page_size=100`);
    state.history = data.items;
    $("#historyCount").textContent = `${data.total} 条`;
    $("#statHistory").textContent = data.total;
    list.innerHTML = data.items.length ? data.items.map((item) => `
      <button class="application-item history-item ${state.audit?.audit_id === item.audit_id ? "active" : ""}" data-audit-id="${escapeHtml(item.audit_id)}">
        <span class="history-item-top"><b class="item-no">${escapeHtml(item.application_no)}</b>${riskIndicator(item.risk_level, true)}</span>
        <strong>${escapeHtml(item.company_name || "企业名称未保存")}</strong>
        <span>${escapeHtml(item.application_status || "状态未提供")} · ${escapeHtml(formatDate(item.created_at))}</span>
      </button>`).join("") : '<div class="empty-list">暂无匹配的历史审核记录。</div>';
    $$("[data-audit-id]").forEach((item) => item.addEventListener("click", () => selectHistory(item.dataset.auditId)));
  } catch (error) {
    list.innerHTML = `<div class="empty-list">${escapeHtml(error.message)}</div>`;
  } finally {
    list.classList.remove("loading");
  }
}

async function selectHistory(auditId) {
  try {
    const detail = await api(`/api/audits/${encodeURIComponent(auditId)}`);
    state.audit = detail.result;
    $("#applicationNoInput").value = state.audit.application_no;
    renderAuditResult(detail.result, detail.decisions || []);
    $$("[data-audit-id]").forEach((item) => item.classList.toggle("active", item.dataset.auditId === auditId));
  } catch (error) {
    toast(error.message);
  }
}

async function runAuditByApplicationNo(event) {
  event?.preventDefault();
  const applicationNo = $("#applicationNoInput").value.trim();
  if (!applicationNo) return toast("请输入申请单号");
  const button = $("#runAudit");
  button.disabled = true;
  button.textContent = "正在审核…";
  try {
    const result = await api("/api/audits/single", {
      method: "POST",
      body: JSON.stringify({
        application_no: applicationNo,
        include_enterprise_check: false,
        include_llm_summary: false,
        operator_demo: true,
      }),
    });
    state.audit = result;
    renderAuditResult(result, []);
    await loadHistory();
    toast("操作员审核已完成；经办人和公司为演示样例");
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "开始审核";
  }
}

function stageFor(result, stage, stageName) {
  return result.stage_results?.find((item) => item.stage === stage) || {
    stage,
    stage_name: stageName,
    risk_level: "UNKNOWN",
    opinion: "该记录生成于分阶段审核功能启用前，请重新审核以生成本环节意见。",
    hit_rule_ids: [],
    missing_rule_ids: [],
  };
}

function renderAuditResult(result, decisions = [], options = {}) {
  const isShowcase = options.showcase === true;
  const isOperatorDemo = result.audit_scope === "operator_demo";
  const stages = [
    stageFor(result, "AGENT", "经办人审核"),
    stageFor(result, "COMPANY", "公司审核"),
    stageFor(result, "OPERATOR", "操作员审核"),
  ];
  const hits = result.rule_results.filter((item) => item.status === "HIT").length;
  const missing = result.rule_results.filter((item) => ["NOT_EVALUATED", "ERROR"].includes(item.status)).length;
  $("#emptyDetail").classList.add("hidden");
  $("#applicationDetail").classList.remove("hidden");
  $("#applicationDetail").classList.toggle("showcase-mode", isShowcase || isOperatorDemo);
  $("#rerunAudit").classList.toggle("hidden", isShowcase);
  $("#detailNo").textContent = result.application_no;
  $("#detailCompany").textContent = result.company_name || "企业名称未保存";
  $("#detailMeta").innerHTML = [
    result.application_status,
    result.application_time ? `申请时间 ${formatDate(result.application_time)}` : "",
    `审核时间 ${formatDate(result.created_at)}`,
    `规则版本 ${result.rule_set_version}`,
  ].filter(Boolean).map((value) => `<span>${escapeHtml(value)}</span>`).join("");
  $("#auditResult").innerHTML = `
    ${isShowcase ? `<div class="showcase-notice" role="note"><span>展示样例</span><div><strong>以下内容为虚构演示数据，不是正式审核结论</strong><p>样例不会写入审核记录，也不会调用企查查或大模型接口。输入真实申请单号后将自动替换。</p></div></div>` : ""}
    ${isOperatorDemo ? `<div class="showcase-notice" role="note"><span>部分演示</span><div><strong>操作员审核使用当前 Excel 历史数据真实计算</strong><p>经办人和公司审核暂用演示样例；企查查 API 接入后再切换为完整审核。</p></div></div>` : ""}
    <div class="result-head">
      <div><strong>${isOperatorDemo ? "操作员真实审核 + 两环节演示" : "三阶段辅助审核结果"}</strong><div class="meta-row"><span>真实规则命中 ${hits} 项</span><span>未核验 ${missing} 项</span></div></div>
      ${riskIndicator(result.risk_level)}
    </div>
    <table class="stage-result-table">
      <thead><tr><th>审核环节</th><th>审核级别及审核意见</th></tr></thead>
      <tbody>${stages.map((stage) => `
        <tr><th>${escapeHtml(stage.stage_name)}</th><td><div class="stage-opinion-head">${riskIndicator(stage.risk_level)}${stage.is_demo ? '<span class="stage-mode-badge">演示样例</span>' : ""}</div><p>${escapeHtml(stage.opinion)}</p></td></tr>
      `).join("")}</tbody>
    </table>
    <section class="overall-opinion"><strong>${isOperatorDemo ? "操作员审核综合意见" : "综合辅助意见"}</strong><p>${escapeHtml(result.summary.risk_summary)}</p></section>
    <details class="evidence-details">
      <summary>${isOperatorDemo ? "查看操作员真实规则和历史关联依据" : "查看命中规则、未核验项和详细依据"}</summary>
      <div class="rule-list">${result.rule_results.map((item) => `
        <article class="rule-result"><span class="rule-code">${escapeHtml(item.rule_id)}</span><div><strong>${escapeHtml(item.rule_name)}</strong><p>${escapeHtml(item.summary)}</p>${item.evidence.length ? `<details><summary>查看证据</summary><pre>${escapeHtml(JSON.stringify(item.evidence, null, 2))}</pre></details>` : ""}</div><span class="status-label status-${item.status}">${escapeHtml(statusText(item.status))}</span></article>
      `).join("")}</div>
    </details>
    ${decisions.length ? `<section class="decision-history"><strong>人工处理记录</strong>${decisions.map((item) => `<p>${escapeHtml(formatDate(item.created_at))} · ${escapeHtml(item.reviewer)} · ${escapeHtml(item.decision)}${item.comment ? `：${escapeHtml(item.comment)}` : ""}</p>`).join("")}</section>` : ""}
    ${isShowcase
      ? `<div class="showcase-actions"><span>准备进行真实审核？</span><button id="useRealApplication" class="primary-button" type="button">输入真实申请单号</button></div>`
      : `<div class="decision-box"><select id="decisionSelect" aria-label="人工结论"><option value="进一步核查">进一步核查</option><option value="无异常">无异常</option><option value="退回补充材料">退回补充材料</option></select><input id="decisionComment" placeholder="填写人工审核意见（可选）" /><button id="saveDecision" class="primary-button">保存人工结论</button></div>`}`;
  if (isShowcase) {
    $("#useRealApplication").addEventListener("click", () => {
      $("#applicationNoInput").focus();
      $("#applicationNoInput").scrollIntoView({ behavior: "smooth", block: "center" });
    });
  } else {
    $("#saveDecision").addEventListener("click", saveDecision);
  }
}

function renderSingleShowcase() {
  state.audit = null;
  $("#applicationNoInput").value = "";
  renderAuditResult(SINGLE_SHOWCASE, [], { showcase: true });
}

async function saveDecision() {
  if (!state.audit) return;
  try {
    await api(`/api/audits/${state.audit.audit_id}/decision`, {
      method: "POST",
      body: JSON.stringify({ decision: $("#decisionSelect").value, comment: $("#decisionComment").value, reviewer: "海关审核人员" }),
    });
    toast("人工审核结论已保存");
  } catch (error) {
    toast(error.message);
  }
}

async function fetchAllApplications(params) {
  const items = [];
  let page = 1;
  let total = 0;
  do {
    const data = await api(`/api/applications?${params.toString()}&page=${page}&page_size=500`);
    items.push(...data.items);
    total = data.total;
    page += 1;
  } while (items.length < total);
  return items;
}

async function loadBatchApplications() {
  const target = $("#batchApplicationList");
  target.classList.add("loading");
  try {
    const params = new URLSearchParams();
    const query = $("#batchQuery").value.trim();
    const status = $("#batchStatus").value;
    const dateFrom = $("#batchDateFrom").value;
    const dateTo = $("#batchDateTo").value;
    if (query) params.set("query", query);
    if (status) params.set("application_status", status);
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    state.applications = await fetchAllApplications(params);
    const knownStatuses = [...new Set(state.applications.map((item) => item.application_status).filter(Boolean))].sort();
    const statusSelect = $("#batchStatus");
    const currentStatus = statusSelect.value;
    knownStatuses.forEach((value) => {
      if (![...statusSelect.options].some((option) => option.value === value)) statusSelect.add(new Option(value, value));
    });
    statusSelect.value = currentStatus;
    $("#batchFilterSummary").textContent = `筛选结果 ${state.applications.length} 条`;
    renderBatchApplications();
  } catch (error) {
    target.innerHTML = `<div class="empty-list">${escapeHtml(error.message)}</div>`;
  } finally {
    target.classList.remove("loading");
  }
}

function renderBatchApplications() {
  const target = $("#batchApplicationList");
  if (!target) return;
  target.innerHTML = state.applications.length ? state.applications.map((item) => `
    <label class="batch-row"><input type="checkbox" data-batch-no="${escapeHtml(item.application_no)}" ${state.selected.has(item.application_no) ? "checked" : ""} /><span><strong>${escapeHtml(item.company_name)}</strong><span>${escapeHtml(item.application_no)} · ${escapeHtml(formatDate(item.application_time))}</span></span><span>${escapeHtml(item.application_status || "—")}</span></label>`).join("") : '<div class="empty-list">当前筛选条件下没有申请记录。</div>';
  $$('[data-batch-no]').forEach((input) => input.addEventListener("change", () => {
    input.checked ? state.selected.add(input.dataset.batchNo) : state.selected.delete(input.dataset.batchNo);
    $("#selectedCount").textContent = state.selected.size;
  }));
  $("#selectedCount").textContent = state.selected.size;
}

async function startBatch() {
  if (!state.selected.size) return toast("请先选择申请单");
  try {
    const job = await api("/api/audits/batch", {
      method: "POST",
      body: JSON.stringify({ application_nos: [...state.selected], include_enterprise_check: true, include_llm_summary: true }),
    });
    toast(`批量任务已创建：${job.total} 条`);
    await loadJobs();
    pollJob(job.job_id);
  } catch (error) {
    toast(error.message);
  }
}

async function pollJob(jobId) {
  try {
    const data = await api(`/api/audit-jobs/${jobId}`);
    await loadJobs();
    if (["COMPLETED", "COMPLETED_WITH_ERRORS"].includes(data.job.status)) {
      renderBatchResults(data.audits);
      loadHistory();
    } else {
      setTimeout(() => pollJob(jobId), 1200);
    }
  } catch (_) { /* 可通过任务列表手工重新打开 */ }
}

async function showJob(jobId) {
  try {
    const data = await api(`/api/audit-jobs/${jobId}`);
    renderBatchResults(data.audits);
  } catch (error) {
    toast(error.message);
  }
}

function renderBatchResults(audits, options = {}) {
  const isShowcase = options.showcase === true;
  const body = $("#batchResultsBody");
  body.innerHTML = audits.length ? audits.map((audit) => {
    const agent = stageFor(audit, "AGENT", "经办人审核");
    const company = stageFor(audit, "COMPANY", "公司审核");
    const operator = stageFor(audit, "OPERATOR", "操作员审核");
    return `<tr><td><strong>${escapeHtml(audit.application_no)}</strong><span>${escapeHtml(audit.company_name || "企业名称未保存")}</span></td><td>${riskIndicator(agent.risk_level, true)}</td><td>${escapeHtml(agent.opinion)}</td><td>${riskIndicator(company.risk_level, true)}</td><td>${escapeHtml(company.opinion)}</td><td>${riskIndicator(operator.risk_level, true)}</td><td>${escapeHtml(operator.opinion)}</td></tr>`;
  }).join("") : '<tr><td colspan="7">该任务尚无审核结果。</td></tr>';
  const panel = $("#batchResultsPanel");
  const mode = $("#batchResultsMode");
  panel.classList.remove("hidden");
  panel.classList.toggle("showcase-mode", isShowcase);
  mode.classList.toggle("hidden", !isShowcase);
  mode.textContent = isShowcase ? "展示样例 · 非真实结果" : "";
  if (!isShowcase && options.scroll !== false) {
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function renderBatchShowcase() {
  renderBatchResults(BATCH_SHOWCASE, { showcase: true, scroll: false });
}

async function loadJobs() {
  try {
    const data = await api("/api/audit-jobs");
    state.jobs = data.items;
    $("#batchJobs").innerHTML = data.items.length ? data.items.map((job) => {
      const percent = job.total ? Math.round(job.completed / job.total * 100) : 0;
      return `<button class="job-card" data-job-id="${escapeHtml(job.job_id)}"><div class="job-top"><strong>${escapeHtml(job.status)}</strong><span>${escapeHtml(formatDate(job.created_at))}</span></div><div class="progress"><b style="width:${percent}%"></b></div><div class="job-meta"><span>${job.completed}/${job.total} 已完成</span><span>${job.high_risk} 高风险</span><span>${job.failed} 失败</span></div></button>`;
    }).join("") : '<div class="empty-list">暂无批量任务</div>';
    $$("[data-job-id]").forEach((item) => item.addEventListener("click", () => showJob(item.dataset.jobId)));
  } catch (error) {
    toast(error.message);
  }
}

async function loadRules() {
  if (!state.rules.length) {
    try { state.rules = (await api("/api/rules")).rules; }
    catch (error) { return toast(error.message); }
  }
  $("#rulesGrid").innerHTML = state.rules.map((rule) => `<article class="rule-card"><div class="rule-card-head"><strong>${rule.id}</strong>${riskIndicator(rule.priority, true)}</div><h3>${escapeHtml(rule.name)}</h3><p>${escapeHtml(rule.description)}</p><div class="rule-footer"><span>${rule.executor.includes("check_failed") ? "材料核验数据" : rule.executor.includes("registration") ? "企业信息接口" : "历史关联分析"}</span><span>${rule.enabled ? "已启用" : "已停用"}</span></div></article>`).join("");
}

async function refreshSource() {
  const button = $("#refreshSource");
  button.disabled = true;
  try {
    const info = await api("/api/data-source/refresh", { method: "POST" });
    toast(`已读取 ${info.record_count} 条记录`);
    await Promise.all([loadHealth(), loadBatchApplications()]);
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
  }
}

function bindEvents() {
  $$(".nav-item").forEach((item) => item.addEventListener("click", () => setView(item.dataset.view)));
  $("#singleAuditForm").addEventListener("submit", runAuditByApplicationNo);
  $("#rerunAudit").addEventListener("click", runAuditByApplicationNo);
  $("#historySearchButton").addEventListener("click", loadHistory);
  $("#historySearchInput").addEventListener("keydown", (event) => { if (event.key === "Enter") loadHistory(); });
  $("#refreshSource").addEventListener("click", refreshSource);
  $("#applyBatchFilters").addEventListener("click", loadBatchApplications);
  $("#startBatch").addEventListener("click", startBatch);
  $("#reloadJobs").addEventListener("click", loadJobs);
  $("#selectAll").addEventListener("click", () => {
    const allSelected = state.applications.length && state.applications.every((item) => state.selected.has(item.application_no));
    state.applications.forEach((item) => allSelected ? state.selected.delete(item.application_no) : state.selected.add(item.application_no));
    renderBatchApplications();
  });
}

async function init() {
  bindEvents();
  await Promise.all([loadHealth(), loadHistory(), loadBatchApplications(), loadJobs()]);
  renderSingleShowcase();
  renderBatchShowcase();
}

init();
