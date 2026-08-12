const state = {
  applications: [],
  current: null,
  audit: null,
  selected: new Set(),
  rules: [],
  jobs: [],
};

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
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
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

function field(label, value, wide = false) {
  return `<div class="field ${wide ? "wide" : ""}"><label>${escapeHtml(label)}</label><span>${escapeHtml(value || "未提供")}</span></div>`;
}

function setView(view) {
  $$(".nav-item").forEach((item) => item.classList.toggle("active", item.dataset.view === view));
  $$(".view").forEach((item) => item.classList.remove("active"));
  $(`#${view}View`).classList.add("active");
  const titles = { single: "单笔审核", batch: "批量审核", rules: "规则清单" };
  $("#pageTitle").textContent = titles[view];
  if (view === "batch") renderBatchApplications();
  if (view === "rules") loadRules();
}

async function loadHealth() {
  try {
    const data = await api("/api/health");
    const source = data.data_source;
    $("#versionText").textContent = `版本 ${data.version}`;
    $("#sourceDot").className = `status-dot ${source.available ? "ok" : "error"}`;
    $("#sourceStatus").textContent = source.available ? "Excel 已连接" : "Excel 未连接";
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

async function loadApplications() {
  const list = $("#applicationList");
  list.classList.add("loading");
  try {
    const query = encodeURIComponent($("#searchInput").value.trim());
    const data = await api(`/api/applications?query=${query}&page_size=200`);
    state.applications = data.items;
    $("#listCount").textContent = `${data.total} 条`;
    list.innerHTML = data.items.length
      ? data.items.map((item) => `
          <button class="application-item ${state.current?.application_no === item.application_no ? "active" : ""}" data-application-no="${escapeHtml(item.application_no)}">
            <span class="item-no">${escapeHtml(item.application_no)}</span>
            <strong>${escapeHtml(item.company_name)}</strong>
            <span>${escapeHtml(item.card_type || "卡类型未提供")} · ${escapeHtml(item.application_time ? new Date(item.application_time).toLocaleString("zh-CN") : "时间未提供")}</span>
          </button>`).join("")
      : '<div class="empty-list">没有找到申请单。<br />请检查 Excel 路径和表头。</div>';
    $$(".application-item").forEach((item) => item.addEventListener("click", () => selectApplication(item.dataset.applicationNo)));
    renderBatchApplications();
  } catch (error) {
    list.innerHTML = `<div class="empty-list">${escapeHtml(error.message)}<br />请在 .env 中配置 Excel 路径后刷新。</div>`;
  } finally {
    list.classList.remove("loading");
  }
}

async function selectApplication(applicationNo) {
  try {
    state.current = await api(`/api/applications/${encodeURIComponent(applicationNo)}`);
    state.audit = null;
    $("#emptyDetail").classList.add("hidden");
    $("#applicationDetail").classList.remove("hidden");
    $("#detailNo").textContent = state.current.application_no;
    $("#detailCompany").textContent = state.current.company_name;
    $("#statCurrent").textContent = state.current.application_no;
    $("#detailMeta").innerHTML = [state.current.application_type, state.current.card_type, state.current.application_status, `Excel 第 ${state.current.source_row} 行`]
      .filter(Boolean).map((value) => `<span>${escapeHtml(value)}</span>`).join("");
    $("#auditResult").classList.add("hidden");
    activateStep("agent");
    $$(".application-item").forEach((item) => item.classList.toggle("active", item.dataset.applicationNo === applicationNo));
  } catch (error) { toast(error.message); }
}

function activateStep(step) {
  $$(".step").forEach((item) => item.classList.toggle("active", item.dataset.step === step));
  const r = state.current;
  if (!r) return;
  const content = {
    agent: `<section class="info-section"><div class="section-title">经办人身份信息</div><div class="info-grid">${field("姓名", r.agent_name)}${field("身份证/证件号码", r.agent_id)}${field("联系电话", r.agent_phone)}${field("数据来源", r.data_source)}${field("申请时间", r.application_time ? new Date(r.application_time).toLocaleString("zh-CN") : "")}${field("申请单状态", r.application_status)}</div></section><section class="info-section"><div class="section-title">核验提示</div><div class="info-grid">${field("跨企业关联", "完整审核后生成")}${field("号码关联", "完整审核后生成")}${field("材料核验", r.face_check_status || "当前 Excel 未提供")}</div></section>`,
    company: `<section class="info-section"><div class="section-title">单位基本信息</div><div class="info-grid">${field("统一社会信用代码", r.unified_social_credit_code)}${field("单位名称", r.company_name)}${field("制卡机构", r.issuing_agency)}${field("主要经营场所", r.company_address, true)}</div></section><section class="info-section"><div class="section-title">法人卡信息</div><div class="info-grid">${field("法人姓名", r.legal_person_name)}${field("法人证件号", r.legal_person_id)}${field("法人电话", r.legal_person_phone)}${field("法人卡号", r.legal_card_no)}${field("政务核验", r.government_check_status || "当前 Excel 未提供")}${field("公章核验", r.seal_check_status || "当前 Excel 未提供")}</div></section>`,
    operator: `<section class="info-section"><div class="section-title">操作员卡信息</div><div class="info-grid">${field("操作员姓名", r.operator_name)}${field("操作员证件号码", r.operator_id)}${field("操作员电话", r.operator_phone)}${field("操作员卡号", r.operator_card_no)}${field("申请卡类型", r.card_type)}${field("字迹签名核验", r.signature_check_status || "当前 Excel 未提供")}</div></section>`,
    finish: `<section class="info-section"><div class="section-title">办结前检查</div><div class="info-grid">${field("申请单编号", r.application_no)}${field("企业", r.company_name)}${field("当前审核结果", state.audit ? riskText(state.audit.risk_level) : "尚未执行完整审核")}${field("邮寄信息", r.mailing_info, true)}</div></section><section class="info-section"><div class="section-title">责任边界</div><div class="field wide"><label>系统说明</label><span>辅助系统仅生成风险线索和证据，不自动操作电子口岸，不替代海关人员最终审批。</span></div></section>`,
  };
  $("#stepContent").innerHTML = content[step];
}

function riskText(level) {
  return ({ HIGH: "高风险", MEDIUM_HIGH: "较高风险", LOW: "低风险提醒", NONE: "暂未发现异常", UNKNOWN: "存在未核验项" })[level] || level;
}

function statusText(status) {
  return ({ HIT: "命中", NOT_HIT: "未命中", NOT_EVALUATED: "未核验", ERROR: "执行异常" })[status] || status;
}

async function runAudit() {
  if (!state.current) return;
  const button = $("#runAudit");
  button.disabled = true;
  button.textContent = "正在审核…";
  try {
    state.audit = await api("/api/audits/single", {
      method: "POST",
      body: JSON.stringify({ application_no: state.current.application_no, include_enterprise_check: true, include_llm_summary: true }),
    });
    renderAuditResult();
    activateStep("finish");
    toast("完整审核已完成");
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; button.textContent = "重新执行审核"; }
}

function renderAuditResult() {
  const result = state.audit;
  if (!result) return;
  const hits = result.rule_results.filter((item) => item.status === "HIT").length;
  const missing = result.rule_results.filter((item) => ["NOT_EVALUATED", "ERROR"].includes(item.status)).length;
  $("#auditResult").innerHTML = `
    <div class="result-head"><div><strong>审核结果与证据链</strong><div class="meta-row"><span>规则版本 ${escapeHtml(result.rule_set_version)}</span><span>命中 ${hits}</span><span>未核验 ${missing}</span></div></div><span class="risk-badge risk-${result.risk_level}">${riskText(result.risk_level)}</span></div>
    <div class="summary-block"><p>${escapeHtml(result.summary.risk_summary)}</p><ul>${result.summary.key_findings.map((item) => `<li>${escapeHtml(item)}</li>`).join("") || "<li>无已命中规则</li>"}${result.summary.missing_checks.map((item) => `<li>待补充：${escapeHtml(item)}</li>`).join("")}</ul></div>
    <div class="rule-list">${result.rule_results.map((item) => `<article class="rule-result"><span class="rule-code">${item.rule_id}</span><div><strong>${escapeHtml(item.rule_name)}</strong><p>${escapeHtml(item.summary)}</p>${item.evidence.length ? `<details><summary>查看证据</summary><pre>${escapeHtml(JSON.stringify(item.evidence, null, 2))}</pre></details>` : ""}</div><span class="status-label status-${item.status}">${statusText(item.status)}</span></article>`).join("")}</div>
    <div class="decision-box"><select id="decisionSelect" aria-label="人工结论"><option value="进一步核查">进一步核查</option><option value="无异常">无异常</option><option value="退回补充材料">退回补充材料</option></select><input id="decisionComment" placeholder="填写人工审核意见（可选）" /><button id="saveDecision" class="primary-button">保存人工结论</button></div>`;
  $("#auditResult").classList.remove("hidden");
  $("#saveDecision").addEventListener("click", saveDecision);
}

async function saveDecision() {
  try {
    await api(`/api/audits/${state.audit.audit_id}/decision`, {
      method: "POST",
      body: JSON.stringify({ decision: $("#decisionSelect").value, comment: $("#decisionComment").value, reviewer: "海关审核人员" }),
    });
    toast("人工审核结论已保存");
  } catch (error) { toast(error.message); }
}

function renderBatchApplications() {
  const target = $("#batchApplicationList");
  if (!target) return;
  target.innerHTML = state.applications.length ? state.applications.map((item) => `
    <label class="batch-row"><input type="checkbox" data-batch-no="${escapeHtml(item.application_no)}" ${state.selected.has(item.application_no) ? "checked" : ""} /><span><strong>${escapeHtml(item.company_name)}</strong><span>${escapeHtml(item.application_no)} · ${escapeHtml(item.card_type)}</span></span><span>${escapeHtml(item.application_status || "—")}</span></label>`).join("") : '<div class="empty-list">暂无可选择的申请</div>';
  $$('[data-batch-no]').forEach((input) => input.addEventListener("change", () => {
    input.checked ? state.selected.add(input.dataset.batchNo) : state.selected.delete(input.dataset.batchNo);
    $("#selectedCount").textContent = state.selected.size;
  }));
  $("#selectedCount").textContent = state.selected.size;
}

async function startBatch() {
  if (!state.selected.size) return toast("请先选择申请单");
  try {
    const job = await api("/api/audits/batch", { method: "POST", body: JSON.stringify({ application_nos: [...state.selected], include_enterprise_check: true, include_llm_summary: true }) });
    toast(`批量任务已创建：${job.total} 条`);
    await loadJobs();
    pollJob(job.job_id);
  } catch (error) { toast(error.message); }
}

async function pollJob(jobId) {
  try {
    const data = await api(`/api/audit-jobs/${jobId}`);
    await loadJobs();
    if (!["COMPLETED", "COMPLETED_WITH_ERRORS"].includes(data.job.status)) setTimeout(() => pollJob(jobId), 1200);
  } catch (_) { /* a manual refresh remains available */ }
}

async function loadJobs() {
  try {
    const data = await api("/api/audit-jobs");
    state.jobs = data.items;
    $("#batchJobs").innerHTML = data.items.length ? data.items.map((job) => {
      const percent = job.total ? Math.round(job.completed / job.total * 100) : 0;
      return `<article class="job-card"><div class="job-top"><strong>${escapeHtml(job.status)}</strong><span>${new Date(job.created_at).toLocaleString("zh-CN")}</span></div><div class="progress"><b style="width:${percent}%"></b></div><div class="job-meta"><span>${job.completed}/${job.total} 已完成</span><span>${job.high_risk} 高风险</span><span>${job.failed} 失败</span></div></article>`;
    }).join("") : '<div class="empty-list">暂无批量任务</div>';
  } catch (error) { toast(error.message); }
}

async function loadRules() {
  if (!state.rules.length) {
    try { state.rules = (await api("/api/rules")).rules; }
    catch (error) { return toast(error.message); }
  }
  $("#rulesGrid").innerHTML = state.rules.map((rule) => `<article class="rule-card"><div class="rule-card-head"><strong>${rule.id}</strong><span class="risk-badge risk-${rule.priority}">${riskText(rule.priority)}</span></div><h3>${escapeHtml(rule.name)}</h3><p>${escapeHtml(rule.description)}</p><div class="rule-footer"><span>${rule.executor.includes("check_failed") ? "材料核验数据" : rule.executor.includes("registration") ? "企业信息接口" : "Excel 关联分析"}</span><span>${rule.enabled ? "已启用" : "已停用"}</span></div></article>`).join("");
}

async function refreshSource() {
  const button = $("#refreshSource");
  button.disabled = true;
  try {
    const info = await api("/api/data-source/refresh", { method: "POST" });
    toast(`已读取 ${info.record_count} 条记录`);
    await Promise.all([loadHealth(), loadApplications()]);
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
}

function bindEvents() {
  $$(".nav-item").forEach((item) => item.addEventListener("click", () => setView(item.dataset.view)));
  $$(".step").forEach((item) => item.addEventListener("click", () => activateStep(item.dataset.step)));
  $("#searchButton").addEventListener("click", loadApplications);
  $("#searchInput").addEventListener("keydown", (event) => { if (event.key === "Enter") loadApplications(); });
  $("#runAudit").addEventListener("click", runAudit);
  $("#refreshSource").addEventListener("click", refreshSource);
  $("#startBatch").addEventListener("click", startBatch);
  $("#reloadJobs").addEventListener("click", loadJobs);
  $("#selectAll").addEventListener("click", () => {
    const allSelected = state.applications.every((item) => state.selected.has(item.application_no));
    state.applications.forEach((item) => allSelected ? state.selected.delete(item.application_no) : state.selected.add(item.application_no));
    renderBatchApplications();
  });
}

async function init() {
  bindEvents();
  await Promise.all([loadHealth(), loadApplications(), loadJobs()]);
}

init();
