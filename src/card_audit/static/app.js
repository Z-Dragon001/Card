const state = {
  audit: null,
  applications: [],
  history: [],
  jobs: [],
  rules: [],
  selected: new Set(),
  assistantBusinessType: "NEW",
  assistantAudit: null,
  riskTab: "USER",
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

function stageRiskIndicator(stage, compact = false) {
  return stage?.applicable === false
    ? `<span class="risk-indicator risk-UNKNOWN ${compact ? "compact" : ""}"><i aria-hidden="true"></i>不适用</span>`
    : riskIndicator(stage?.risk_level, compact);
}

function isAttentionStatus(item) {
  return item.status !== "NOT_HIT" && item.status !== "NOT_APPLICABLE";
}

function statusText(status) {
  return ({ HIT: "命中", NOT_HIT: "未命中", NOT_APPLICABLE: "不适用", NOT_EVALUATED: "未核验", ERROR: "执行异常" })[status] || status;
}

function maskPhone(value) {
  const text = String(value || "");
  return text.length >= 7 ? `${text.slice(0, 3)}****${text.slice(-4)}` : text;
}

function maskIdentifier(value) {
  const text = String(value || "");
  return text.length >= 8 ? `${text.slice(0, 6)}********${text.slice(-4)}` : text;
}

function traceRelationText(value) {
  return value === "CURRENT" ? "当前申请" : "历史关联";
}

const associationRuleIds = new Set(["R001", "R002", "R003", "R004", "R005", "R006", "R007", "R008", "R009", "R011"]);

const traceTypeLabels = {
  LEGAL_PERSON_MULTIPLE_COMPANIES: "法人关联企业",
  OPERATOR_MULTIPLE_COMPANIES: "操作员关联企业",
  PERSON_CROSS_ROLES: "人员跨角色关联",
  OPERATOR_DIFFERENT_LEGAL_PEOPLE: "操作员关联法人",
  MAILING_ADDRESS_REUSED: "邮寄地址关联业务",
  SAME_REGION_TIME_WINDOW: "同区域同时段业务",
  PERSON_MULTIPLE_PHONES: "人员号码使用记录",
  PHONE_REUSED_BY_MULTIPLE_PEOPLE: "号码关联人员",
  NEW_TO_CANCELLATION: "新办与注销业务",
  BUSINESS_ADDRESS_REUSED: "经营地址关联业务",
};

function traceTriggerText(trace) {
  const trigger = trace?.trigger || {};
  if (trigger.phone) return `号码 ${maskPhone(trigger.phone)}`;
  if (trigger.person && trigger.phones?.length) return `${trigger.person} · ${trigger.phones.length} 个号码`;
  if (trigger.person && trigger.roles?.length) return `${trigger.person} · ${trigger.roles.join(" / ")}`;
  if (trigger.person) return `${trigger.person}${trigger.company_count ? ` · ${trigger.company_count} 家企业` : trigger.legal_person_count ? ` · ${trigger.legal_person_count} 名法人` : ""}`;
  if (trigger.address) return `地址 ${trigger.address}`;
  if (trigger.region) return `${trigger.region} · ${trigger.window_minutes || "—"} 分钟内`;
  if (Number.isFinite(trigger.days_between)) return `相隔 ${trigger.days_between} 天 · 阈值 ${trigger.threshold_days} 天`;
  return "点击查看关联申请明细";
}

function renderEvidenceTrace(trace, compact = false) {
  const related = trace?.related_subjects || [];
  const applicationCount = new Set(related.map((item) => item.application_no).filter(Boolean)).size;
  const subjectCount = new Set(related.map((item) => item.person_id || `${item.role}:${item.name}`).filter(Boolean)).size;
  const title = traceTypeLabels[trace.evidence_type] || "关联业务记录";
  const statistics = `${applicationCount} 张申请单 · ${subjectCount || related.length} 个关联主体`;
  return `<details class="evidence-trace ${compact ? "compact" : ""}">
    <summary><span class="trace-summary-icon">↗</span><span class="trace-summary-copy"><strong>${escapeHtml(title)}</strong><small>${escapeHtml(traceTriggerText(trace))}</small></span><span class="trace-summary-stats">${escapeHtml(statistics)}</span><span class="trace-toggle"><i></i><b>展开</b></span></summary>
    <div class="trace-body"><div class="trace-subject-list">${related.map((item) => `
      <article class="trace-subject ${item.relation === "CURRENT" ? "current" : "history"}">
        <div class="trace-subject-top"><span class="trace-relation">${traceRelationText(item.relation)}</span><strong>${escapeHtml(item.name || item.company_name || "未识别主体")}</strong><b>${escapeHtml(item.role || "关联主体")}</b></div>
        <div class="trace-subject-meta"><span>${escapeHtml(item.application_no || "申请单号未提供")}</span><span>${escapeHtml(item.company_name || "公司名称未提供")}</span></div>
        <div class="trace-subject-foot"><span>${escapeHtml(item.application_time ? formatDate(item.application_time) : "时间未提供")}</span>${item.phone ? `<span>${escapeHtml(maskPhone(item.phone))}</span>` : ""}${item.person_id ? `<span>${escapeHtml(maskIdentifier(item.person_id))}</span>` : ""}${item.application_no ? `<button type="button" class="trace-open" data-trace-application="${escapeHtml(item.application_no)}">带入审核</button>` : ""}</div>
      </article>`).join("") || '<div class="trace-empty">暂无可展示的关联记录</div>'}</div></div>
  </details>`;
}

function ruleTraces(item) {
  return item.trace?.length
    ? item.trace
    : (item.evidence || []).filter((evidence) => evidence?.related_subjects);
}

function legacyRuleEvidence(item) {
  return (item.evidence || []).filter((evidence) => !evidence?.related_subjects && (evidence?.phone || evidence?.people?.length));
}

function renderLegacyEvidence(item) {
  const evidence = legacyRuleEvidence(item);
  if (!evidence.length) return "";
  return evidence.map((record) => `<section class="legacy-evidence">
    <div><strong>历史关联证据</strong><span>${record.phone ? `号码 ${escapeHtml(maskPhone(record.phone))}` : "关联号码未保存"}</span></div>
    ${record.people?.length ? `<p>涉及人员：${record.people.map((name) => escapeHtml(name)).join("、")}</p>` : ""}
    <p class="legacy-evidence-note">该审核生成于关联追溯功能启用前，未保存申请单号和公司名称。</p>
    <button type="button" class="trace-rerun" data-trace-rerun>重新审核并生成完整关联记录</button>
  </section>`).join("");
}

function renderStageRuleItem(item) {
  const traces = ruleTraces(item).map((trace) => renderEvidenceTrace(trace)).join("");
  const legacyEvidence = !traces ? renderLegacyEvidence(item) : "";
  const missingTrace = associationRuleIds.has(item.rule_id) && item.status === "HIT" && !traces && !legacyEvidence
    ? `<section class="legacy-evidence"><p class="legacy-evidence-note">该历史审核只保存了规则命中结论，未保存申请单号、公司名称等关联明细。</p><button type="button" class="trace-rerun" data-trace-rerun>重新审核并生成完整关联记录</button></section>`
    : "";
  return `<li class="stage-rule-item-rich"><div class="stage-rule-summary"><b>${escapeHtml(item.rule_id)}</b><span>${escapeHtml(item.subject_role ? `${item.rule_name}（${item.subject_role}）` : item.rule_name)}</span><em class="status-${item.status}">${escapeHtml(statusText(item.status))}</em></div>${traces}${legacyEvidence}${missingTrace}</li>`;
}

function bindTraceLinks(root) {
  root.querySelectorAll("[data-trace-application]").forEach((button) => button.addEventListener("click", () => {
    const applicationNo = button.dataset.traceApplication;
    if (!applicationNo) return;
    $("#applicationNoInput").value = applicationNo;
    setView("single");
    toast(`已带入申请单 ${applicationNo}，点击“开始审核”查看最新结果`);
    $("#applicationNoInput").focus();
  }));
  root.querySelectorAll("[data-trace-rerun]").forEach((button) => button.addEventListener("click", () => runAuditByApplicationNo()));
}

function businessTypeText(value) {
  return value === "CANCEL" ? "注销" : "新办";
}

function formatDate(value) {
  return value ? new Date(value).toLocaleString("zh-CN") : "时间未提供";
}

function setView(view) {
  $$(".nav-item").forEach((item) => item.classList.toggle("active", item.dataset.view === view));
  $$(".view").forEach((item) => item.classList.remove("active"));
  $(`#${view}View`).classList.add("active");
  $("#pageTitle").textContent = ({ single: "单笔审核", batch: "批量审核", rules: "规则清单", riskList: "风险名单", businessStats: "业务分析" })[view];
  if (view === "batch" && !state.applications.length) loadBatchApplications();
  if (view === "rules") loadRules();
  if (view === "riskList") renderRiskList();
  if (view === "businessStats") renderBusinessStats();
}

const riskListDemo = {
  USER: [
    { subject: "张某某", category: "经办人", identifier: "110101********0011", reason: "近30日关联多家企业申请", status: "ACTIVE", updated: "2026-08-24" },
    { subject: "王某某", category: "操作员", identifier: "110101********0013", reason: "同一号码对应多个主体", status: "ACTIVE", updated: "2026-08-18" },
    { subject: "李某某", category: "法人", identifier: "110101********0017", reason: "历史申请存在交叉角色", status: "INACTIVE", updated: "2026-07-30" },
  ],
  REGION: [
    { subject: "上海市浦东新区", category: "地址区域", identifier: "沪·浦东", reason: "集中办理与地址复用线索", status: "ACTIVE", updated: "2026-08-29" },
    { subject: "江苏省苏州市", category: "地址区域", identifier: "苏·苏州", reason: "短期内多主体共用邮寄地址", status: "ACTIVE", updated: "2026-08-12" },
  ],
  COMPANY: [
    { subject: "华东示例供应链有限公司", category: "企业", identifier: "91310101********001", reason: "历史审核多次命中高风险规则", status: "ACTIVE", updated: "2026-08-26" },
    { subject: "江南演示贸易有限公司", category: "企业", identifier: "91320500********008", reason: "登记状态与申请信息需复核", status: "INACTIVE", updated: "2026-07-21" },
  ],
};

const riskTabMeta = {
  USER: { label: "用户黑名单", columns: ["用户主体", "用户分类", "证件/识别号", "纳入原因", "状态", "更新时间"] },
  REGION: { label: "地区黑名单", columns: ["地区主体", "地区分类", "地区编码", "纳入原因", "状态", "更新时间"] },
  COMPANY: { label: "公司黑名单", columns: ["公司主体", "主体分类", "统一社会信用代码", "纳入原因", "状态", "更新时间"] },
};

function riskStatusText(status) {
  return status === "ACTIVE" ? "启用中" : "已停用";
}

function renderRiskList() {
  const meta = riskTabMeta[state.riskTab];
  const query = $("#riskSearch").value.trim().toLowerCase();
  const status = $("#riskStatus").value;
  const all = riskListDemo[state.riskTab] || [];
  const rows = all.filter((item) => {
    const content = Object.values(item).join(" ").toLowerCase();
    return (!query || content.includes(query)) && (!status || item.status === status);
  });
  $("#riskCurrentCategory").textContent = meta.label;
  $("#riskTotalCount").textContent = all.length;
  $("#riskActiveCount").textContent = all.filter((item) => item.status === "ACTIVE").length;
  $("#riskLastUpdated").textContent = all[0]?.updated || "待接入";
  $("#riskTableHead").innerHTML = `<tr>${meta.columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}</tr>`;
  $("#riskTableBody").innerHTML = rows.length ? rows.map((item) => `
    <tr><td><strong>${escapeHtml(item.subject)}</strong></td><td>${escapeHtml(item.category)}</td><td><code>${escapeHtml(item.identifier)}</code></td><td>${escapeHtml(item.reason)}</td><td><span class="list-status ${item.status === "ACTIVE" ? "active" : "inactive"}">${riskStatusText(item.status)}</span></td><td>${escapeHtml(item.updated)}</td></tr>`).join("") : `<tr><td class="table-empty" colspan="6">没有符合条件的名单记录</td></tr>`;
  $$("[data-risk-tab]").forEach((button) => button.classList.toggle("active", button.dataset.riskTab === state.riskTab));
}

const businessStatsDemo = [
  { month: "01月", type: "NEW", submitted: 86, completed: 74, high: 8 },
  { month: "02月", type: "NEW", submitted: 102, completed: 91, high: 11 },
  { month: "03月", type: "NEW", submitted: 128, completed: 111, high: 14 },
  { month: "04月", type: "NEW", submitted: 116, completed: 103, high: 10 },
  { month: "05月", type: "NEW", submitted: 142, completed: 126, high: 16 },
  { month: "06月", type: "NEW", submitted: 158, completed: 139, high: 18 },
  { month: "07月", type: "CANCEL", submitted: 54, completed: 49, high: 5 },
  { month: "08月", type: "CANCEL", submitted: 61, completed: 57, high: 6 },
  { month: "09月", type: "CANCEL", submitted: 73, completed: 65, high: 7 },
  { month: "10月", type: "CANCEL", submitted: 68, completed: 60, high: 6 },
  { month: "11月", type: "CANCEL", submitted: 77, completed: 69, high: 8 },
  { month: "12月", type: "CANCEL", submitted: 82, completed: 73, high: 9 },
];

function renderBusinessStats() {
  const type = $("#statsBusinessType").value;
  const fromMonth = Number($("#statsDateFrom").value.slice(5, 7)) || 1;
  const toMonth = Number($("#statsDateTo").value.slice(5, 7)) || 12;
  const filtered = businessStatsDemo.filter((item) => {
    const month = Number(item.month.slice(0, 2));
    return (type === "ALL" || item.type === type) && month >= fromMonth && month <= toMonth;
  });
  const submitted = filtered.reduce((sum, item) => sum + item.submitted, 0);
  const completed = filtered.reduce((sum, item) => sum + item.completed, 0);
  const high = filtered.reduce((sum, item) => sum + item.high, 0);
  const rate = submitted ? `${Math.round(completed / submitted * 100)}%` : "—";
  $("#statsKpis").innerHTML = [
    ["业务申请量", submitted, "当前筛选范围内"],
    ["已完成审核", completed, `完成率 ${rate}`],
    ["高风险提醒", high, "需人工重点复核"],
    ["平均每日申请", submitted ? Math.round(submitted / Math.max(filtered.length * 30, 1)) : 0, "示例统计口径"],
  ].map(([label, value, note]) => `<article><span>${label}</span><strong>${value}</strong><small>${note}</small></article>`).join("");
  const maxValue = Math.max(...filtered.map((item) => item.submitted), 1);
  $("#businessTrendChart").innerHTML = filtered.length ? `<div class="trend-bars">${filtered.map((item) => `<div class="trend-column"><div class="trend-values"><b>${item.submitted}</b><i style="height:${Math.max(item.submitted / maxValue * 100, 8)}%"></i><em style="height:${Math.max(item.completed / maxValue * 100, 5)}%"></em></div><span>${item.month}</span></div>`).join("")}</div><div class="chart-legend"><span><i class="legend-submitted"></i>申请量</span><span><i class="legend-completed"></i>完成量</span></div>` : '<div class="chart-empty">当前日期范围暂无统计数据</div>';
  const newTotal = businessStatsDemo.filter((item) => item.type === "NEW").reduce((sum, item) => sum + item.submitted, 0);
  const cancelTotal = businessStatsDemo.filter((item) => item.type === "CANCEL").reduce((sum, item) => sum + item.submitted, 0);
  const mixNew = type === "CANCEL" ? 0 : newTotal;
  const mixCancel = type === "NEW" ? 0 : cancelTotal;
  const mixTotal = mixNew + mixCancel;
  const mixRate = mixTotal ? Math.round(mixNew / mixTotal * 100) : 0;
  $("#businessMixChart").innerHTML = `<div class="mix-donut" style="--new-rate:${mixRate}%"><div><strong>${submitted}</strong><span>申请总量</span></div></div><div class="mix-legend"><span><i class="mix-new"></i>新办业务 <b>${mixNew}</b></span><span><i class="mix-cancel"></i>注销业务 <b>${mixCancel}</b></span></div>`;
  $("#statsSummary").dataset.summary = `当前筛选范围共 ${submitted} 件业务，完成审核 ${completed} 件，完成率 ${rate}，其中高风险提醒 ${high} 件。`;
}

function generateStatsSummary() {
  const container = $("#statsSummary");
  const summary = container.dataset.summary || "请先更新统计范围。";
  container.className = "stats-summary-result";
  container.innerHTML = `<div class="summary-ai-mark">AI</div><div><strong>统计摘要已生成</strong><p>${escapeHtml(summary)} 建议结合业务趋势和高风险申请清单，进一步核对异常集中月份及重点企业。</p></div><button id="generateStatsSummary" class="secondary-button" type="button">重新生成</button>`;
  $("#generateStatsSummary").addEventListener("click", generateStatsSummary);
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
        <span class="history-item-top"><b class="item-no">${escapeHtml(item.application_no)} · ${businessTypeText(item.business_type)}</b>${riskIndicator(item.risk_level, true)}</span>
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
    $("#singleBusinessType").value = state.audit.business_type || "NEW";
    renderAuditResult(detail.result, detail.decisions || []);
    $$("[data-audit-id]").forEach((item) => item.classList.toggle("active", item.dataset.auditId === auditId));
  } catch (error) {
    toast(error.message);
  }
}

async function runAuditByApplicationNo(event) {
  event?.preventDefault();
  const applicationNo = $("#applicationNoInput").value.trim();
  const businessType = $("#singleBusinessType").value;
  if (!applicationNo) return toast("请输入申请单号");
  const button = $("#runAudit");
  button.disabled = true;
  button.textContent = "正在审核…";
  try {
    const result = await api("/api/audits/single", {
      method: "POST",
      body: JSON.stringify({
        application_no: applicationNo,
        business_type: businessType,
        include_enterprise_check: true,
        include_llm_summary: true,
      }),
    });
    state.audit = result;
    renderAuditResult(result, []);
    await loadHistory();
    toast(`${businessTypeText(businessType)}业务审核已完成`);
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

function enrichLegacyStageResults(result, stages) {
  const findings = (result.rule_results || []).flatMap((rule) =>
    (rule.stage_findings || []).map((finding) => ({ ...finding, rule_id: rule.rule_id }))
  );
  return stages.map((stage) => ({
    ...stage,
    rule_results: (stage.rule_results || []).map((item) => {
      if (item.trace?.length || item.evidence?.length) return item;
      const finding = findings.find((candidate) =>
        candidate.rule_id === item.rule_id
        && candidate.stage === stage.stage
        && (!item.subject_role || candidate.subject_role === item.subject_role)
      );
      return finding ? { ...item, evidence: finding.evidence || [], trace: finding.trace || [] } : item;
    }),
  }));
}

function renderAuditResult(result, decisions = []) {
  const rawStages = result.stage_results?.length ? result.stage_results : [
    stageFor(result, "AGENT", "经办人审核"),
    stageFor(result, "COMPANY", "公司审核"),
    stageFor(result, "OPERATOR", "操作员审核"),
  ];
  const stages = enrichLegacyStageResults(result, rawStages);
  const hits = result.rule_results.filter((item) => item.status === "HIT").length;
  const missing = result.rule_results.filter((item) => ["NOT_EVALUATED", "ERROR"].includes(item.status)).length;
  $("#emptyDetail").classList.add("hidden");
  $("#applicationDetail").classList.remove("hidden");
  $("#rerunAudit").classList.remove("hidden");
  $("#detailNo").textContent = result.application_no;
  $("#detailCompany").textContent = result.company_name || "企业名称未保存";
  $("#detailMeta").innerHTML = [
    result.application_status,
    businessTypeText(result.business_type),
    result.application_time ? `申请时间 ${formatDate(result.application_time)}` : "",
    `审核时间 ${formatDate(result.created_at)}`,
    `规则版本 ${result.rule_set_version}`,
  ].filter(Boolean).map((value) => `<span>${escapeHtml(value)}</span>`).join("");
  $("#auditResult").innerHTML = `
    <div class="result-head">
      <div><strong>${result.business_type === "CANCEL" ? "注销业务辅助审核结果" : "三阶段辅助审核结果"}</strong><div class="meta-row"><span>规则命中 ${hits} 项</span><span>未核验 ${missing} 项</span></div></div>
      ${riskIndicator(result.risk_level)}
    </div>
    <table class="stage-result-table">
      <thead><tr><th>审核环节</th><th>审核级别及审核意见</th></tr></thead>
      <tbody>${stages.map((stage) => `
        <tr><th>${escapeHtml(stage.stage_name)}</th><td><div class="stage-opinion-head">${stageRiskIndicator(stage)}</div><p>${escapeHtml(stage.opinion)}</p>${stage.rule_results?.filter(isAttentionStatus).length ? `<ul class="stage-rule-items">${stage.rule_results.filter(isAttentionStatus).map(renderStageRuleItem).join("")}</ul>` : ""}</td></tr>
      `).join("")}</tbody>
    </table>
    <section class="overall-opinion"><strong>综合辅助意见</strong><p>${escapeHtml(result.summary.risk_summary)}</p></section>
    ${decisions.length ? `<section class="decision-history"><strong>人工处理记录</strong>${decisions.map((item) => `<p>${escapeHtml(formatDate(item.created_at))} · ${escapeHtml(item.reviewer)} · ${escapeHtml(item.decision)}${item.comment ? `：${escapeHtml(item.comment)}` : ""}</p>`).join("")}</section>` : ""}
    <div class="decision-box"><select id="decisionSelect" aria-label="人工结论"><option value="进一步核查">进一步核查</option><option value="无异常">无异常</option><option value="退回补充材料">退回补充材料</option></select><input id="decisionComment" placeholder="填写人工审核意见（可选）" /><button id="saveDecision" class="primary-button">保存人工结论</button></div>`;
  $("#saveDecision").addEventListener("click", saveDecision);
  bindTraceLinks($("#auditResult"));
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
    params.set("business_type", $("#batchBusinessType").value);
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
      body: JSON.stringify({ application_nos: [...state.selected], business_type: $("#batchBusinessType").value, include_enterprise_check: true, include_llm_summary: true }),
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

function renderBatchResults(audits) {
  const body = $("#batchResultsBody");
  body.innerHTML = audits.length ? audits.map((audit) => {
    const agent = stageFor(audit, "AGENT", "经办人审核");
    const company = stageFor(audit, "COMPANY", "公司审核");
    const operator = stageFor(audit, "OPERATOR", "操作员审核");
    return `<tr><td><strong>${escapeHtml(audit.application_no)}</strong><span>${escapeHtml(audit.company_name || "企业名称未保存")}</span></td><td>${riskIndicator(agent.risk_level, true)}</td><td>${escapeHtml(agent.opinion)}</td><td>${riskIndicator(company.risk_level, true)}</td><td>${escapeHtml(company.opinion)}</td><td>${riskIndicator(operator.risk_level, true)}</td><td>${escapeHtml(operator.opinion)}</td></tr>`;
  }).join("") : '<tr><td colspan="7">该任务尚无审核结果。</td></tr>';
  const panel = $("#batchResultsPanel");
  panel.classList.remove("hidden");
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function loadJobs() {
  try {
    const data = await api("/api/audit-jobs");
    state.jobs = data.items;
    $("#batchJobs").innerHTML = data.items.length ? data.items.map((job) => {
      const percent = job.total ? Math.round(job.completed / job.total * 100) : 0;
      return `<button class="job-card" data-job-id="${escapeHtml(job.job_id)}"><div class="job-top"><strong>${escapeHtml(job.status)} · ${businessTypeText(job.business_type)}</strong><span>${escapeHtml(formatDate(job.created_at))}</span></div><div class="progress"><b style="width:${percent}%"></b></div><div class="job-meta"><span>${job.completed}/${job.total} 已完成</span><span>${job.high_risk} 高风险</span><span>${job.failed} 失败</span></div></button>`;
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
  const card = (rule) => `<article class="rule-card"><div class="rule-card-head"><strong>${rule.id}</strong>${riskIndicator(rule.priority, true)}</div><h3>${escapeHtml(rule.name)}</h3><p>${escapeHtml(rule.description)}</p><div class="rule-footer"><span>${rule.executor.includes("check_failed") ? "材料核验数据" : rule.executor.includes("company_cancellation") ? "企查查企业状态" : rule.business_types?.includes("CANCEL") ? "注销业务关联分析" : "新办历史关联分析"}</span><span>${rule.enabled ? "已启用" : "已停用"}</span></div></article>`;
  const groups = [
    ["新办业务规则", "NEW"],
    ["注销业务规则", "CANCEL"],
  ];
  $("#rulesGrid").innerHTML = groups.map(([title, type]) => {
    const rules = state.rules.filter((rule) => rule.business_types?.includes(type));
    return `<section class="rule-group"><div class="rule-group-title"><h3>${title}</h3><span>${rules.filter((rule) => rule.enabled).length} 项已启用</span></div><div class="rule-group-grid">${rules.map(card).join("")}</div></section>`;
  }).join("");
  $("#statRules").textContent = state.rules.filter((rule) => rule.enabled).length;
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

let keepAssistantInViewport = () => {};

function enableAssistantDragging() {
  const root = $("#auditAssistant");
  const panel = $("#assistantPanel");
  const launcher = $("#assistantLauncher");
  const header = panel.querySelector(".assistant-header");
  const viewportPadding = 8;
  let offsetX = 0;
  let offsetY = 0;
  let drag = null;
  let blockLauncherClick = false;

  const visibleBounds = () => {
    const rects = [launcher.getBoundingClientRect()];
    if (panel.classList.contains("open")) rects.push(panel.getBoundingClientRect());
    return {
      left: Math.min(...rects.map((rect) => rect.left)),
      top: Math.min(...rects.map((rect) => rect.top)),
      right: Math.max(...rects.map((rect) => rect.right)),
      bottom: Math.max(...rects.map((rect) => rect.bottom)),
    };
  };

  const applyOffset = () => {
    root.style.setProperty("--assistant-offset-x", `${offsetX}px`);
    root.style.setProperty("--assistant-offset-y", `${offsetY}px`);
  };

  keepAssistantInViewport = () => {
    const bounds = visibleBounds();
    if (bounds.left < viewportPadding) offsetX += viewportPadding - bounds.left;
    if (bounds.right > window.innerWidth - viewportPadding) offsetX -= bounds.right - (window.innerWidth - viewportPadding);
    if (bounds.top < viewportPadding) offsetY += viewportPadding - bounds.top;
    if (bounds.bottom > window.innerHeight - viewportPadding) offsetY -= bounds.bottom - (window.innerHeight - viewportPadding);
    applyOffset();
  };

  const startDrag = (event) => {
    if (!event.isPrimary || (event.pointerType === "mouse" && event.button !== 0)) return;
    if (event.currentTarget === header && event.target.closest("button")) return;
    const bounds = visibleBounds();
    drag = {
      pointerId: event.pointerId,
      handle: event.currentTarget,
      startX: event.clientX,
      startY: event.clientY,
      offsetX,
      offsetY,
      minX: viewportPadding - bounds.left,
      maxX: window.innerWidth - viewportPadding - bounds.right,
      minY: viewportPadding - bounds.top,
      maxY: window.innerHeight - viewportPadding - bounds.bottom,
      moved: false,
    };
    drag.handle.setPointerCapture(event.pointerId);
  };

  const moveDrag = (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const deltaX = event.clientX - drag.startX;
    const deltaY = event.clientY - drag.startY;
    if (!drag.moved && Math.hypot(deltaX, deltaY) < 4) return;
    drag.moved = true;
    root.classList.add("dragging");
    offsetX = drag.offsetX + Math.min(Math.max(deltaX, drag.minX), drag.maxX);
    offsetY = drag.offsetY + Math.min(Math.max(deltaY, drag.minY), drag.maxY);
    applyOffset();
    event.preventDefault();
  };

  const stopDrag = (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const { handle, moved, pointerId } = drag;
    drag = null;
    root.classList.remove("dragging");
    if (handle.hasPointerCapture(pointerId)) handle.releasePointerCapture(pointerId);
    if (moved && handle === launcher) {
      blockLauncherClick = true;
      window.setTimeout(() => { blockLauncherClick = false; }, 250);
    }
  };

  [launcher, header].forEach((handle) => {
    handle.addEventListener("pointerdown", startDrag);
    handle.addEventListener("pointermove", moveDrag);
    handle.addEventListener("pointerup", stopDrag);
    handle.addEventListener("pointercancel", stopDrag);
  });
  launcher.addEventListener("click", (event) => {
    if (!blockLauncherClick) return;
    blockLauncherClick = false;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);
  window.addEventListener("resize", keepAssistantInViewport);
}

function setAssistantOpen(open) {
  const panel = $("#assistantPanel");
  const launcher = $("#assistantLauncher");
  panel.classList.toggle("open", open);
  panel.setAttribute("aria-hidden", String(!open));
  launcher.setAttribute("aria-expanded", String(open));
  launcher.setAttribute("aria-label", open ? "收起审核助手" : "打开审核助手");
  if (open) {
    window.setTimeout(() => {
      keepAssistantInViewport();
      $("#assistantApplicationNo").focus();
    }, 190);
  }
}

function setAssistantBusinessType(businessType) {
  state.assistantBusinessType = businessType;
  $$('[data-assistant-business]').forEach((button) => {
    const active = button.dataset.assistantBusiness === businessType;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  $("#assistantApplicationNo").placeholder = `请输入${businessTypeText(businessType)}申请单编号`;
  $("#assistantApplicationNo").focus();
}

function appendAssistantMessage(role, content, options = {}) {
  const message = document.createElement("article");
  message.className = `assistant-message assistant-message-${role}${options.pending ? " pending" : ""}`;
  const label = role === "user" ? "您" : "审核助手";
  message.innerHTML = `<div class="assistant-message-label">${label}</div><div class="assistant-bubble">${content}</div>`;
  $("#assistantMessages").append(message);
  $("#assistantMessages").scrollTop = $("#assistantMessages").scrollHeight;
  return message;
}

function assistantStageHtml(stage) {
  const stageRules = stage.rule_results || [];
  const attentionRules = stageRules.filter(isAttentionStatus);
  const rulesHtml = attentionRules.length
    ? `<div class="assistant-rule-list">${attentionRules.map((item) => `
        <div class="assistant-rule-item">
          <div><b>${escapeHtml(item.rule_id)} · ${escapeHtml(item.subject_role ? `${item.rule_name}（${item.subject_role}）` : item.rule_name)}</b><span class="status-${item.status}">${escapeHtml(statusText(item.status))}</span></div>
          <p>${escapeHtml(item.summary)}</p>
          ${ruleTraces(item).map((trace) => renderEvidenceTrace(trace, true)).join("")}
        </div>`).join("")}</div>`
    : `<div class="assistant-stage-pass">${stage.applicable === false ? escapeHtml(stage.applicability_reason || "本阶段不适用。") : stageRules.length ? `本阶段 ${stageRules.length} 项规则均已通过。` : "本阶段暂无适用规则。"}</div>`;
  return `
    <section class="assistant-stage">
      <div class="assistant-stage-head"><b>${escapeHtml(stage.stage_name)}</b>${stageRiskIndicator(stage, true)}</div>
      <p class="assistant-stage-opinion">${escapeHtml(stage.opinion)}</p>
      ${rulesHtml}
    </section>`;
}

function assistantResultHtml(result) {
  const stages = result.stage_results?.length ? result.stage_results : [{
    stage_name: result.business_type === "CANCEL" ? "公司审核" : "综合审核",
    risk_level: result.risk_level,
    opinion: result.summary?.risk_summary || "审核已完成",
    rule_results: result.rule_results || [],
  }];
  const attentionCount = (result.rule_results || []).filter(isAttentionStatus).length;
  return `
    <div class="assistant-result-head">
      <div><b>${escapeHtml(result.company_name || "企业名称未保存")}</b><span>${escapeHtml(result.application_no)} · ${businessTypeText(result.business_type)}</span></div>
      ${riskIndicator(result.risk_level, true)}
    </div>
    <p class="assistant-summary">${escapeHtml(result.summary.risk_summary)}</p>
    <div class="assistant-result-caption">分阶段审核意见 · 需关注规则 ${attentionCount} 项</div>
    <div class="assistant-stage-list">${stages.map(assistantStageHtml).join("")}</div>
    <button class="assistant-view-detail" type="button">在审核页面查看完整记录</button>`;
}

async function runAssistantAudit(event) {
  event.preventDefault();
  const input = $("#assistantApplicationNo");
  const button = $("#assistantSend");
  const applicationNo = input.value.trim();
  const businessType = state.assistantBusinessType;
  if (!applicationNo) return;

  appendAssistantMessage("user", `${businessTypeText(businessType)} · ${escapeHtml(applicationNo)}`);
  const pending = appendAssistantMessage(
    "bot",
    '<span class="assistant-typing"><i></i><i></i><i></i></span><span>正在读取业务数据并执行规则…</span>',
    { pending: true },
  );
  input.value = "";
  input.disabled = true;
  button.disabled = true;
  button.textContent = "审核中";
  try {
    const result = await api("/api/audits/single", {
      method: "POST",
      body: JSON.stringify({
        application_no: applicationNo,
        business_type: businessType,
        include_enterprise_check: true,
        include_llm_summary: true,
      }),
    });
    state.assistantAudit = result;
    pending.classList.remove("pending");
    pending.querySelector(".assistant-bubble").innerHTML = assistantResultHtml(result);
    bindTraceLinks(pending.querySelector(".assistant-bubble"));
    pending.querySelector(".assistant-view-detail").addEventListener("click", () => {
      state.audit = result;
      $("#applicationNoInput").value = result.application_no;
      $("#singleBusinessType").value = result.business_type || "NEW";
      renderAuditResult(result, []);
      setView("single");
      setAssistantOpen(false);
      $("#applicationDetail").scrollIntoView({ behavior: "smooth", block: "start" });
    });
    await loadHistory();
  } catch (error) {
    pending.classList.remove("pending");
    pending.classList.add("assistant-message-error");
    pending.querySelector(".assistant-bubble").innerHTML = `<b>本次审核未完成</b><p>${escapeHtml(error.message)}</p><span>请确认业务类型、申请单编号及对应的表B/表D是否已经导入。</span>`;
  } finally {
    input.disabled = false;
    button.disabled = false;
    button.textContent = "发送";
    $("#assistantMessages").scrollTop = $("#assistantMessages").scrollHeight;
    input.focus();
  }
}

function bindEvents() {
  enableAssistantDragging();
  $$(".nav-item").forEach((item) => item.addEventListener("click", () => setView(item.dataset.view)));
  $("#singleAuditForm").addEventListener("submit", runAuditByApplicationNo);
  $("#rerunAudit").addEventListener("click", runAuditByApplicationNo);
  $("#historySearchButton").addEventListener("click", loadHistory);
  $("#historySearchInput").addEventListener("keydown", (event) => { if (event.key === "Enter") loadHistory(); });
  $("#refreshSource").addEventListener("click", refreshSource);
  $("#applyBatchFilters").addEventListener("click", loadBatchApplications);
  $$("[data-risk-tab]").forEach((button) => button.addEventListener("click", () => {
    state.riskTab = button.dataset.riskTab;
    renderRiskList();
  }));
  $("#riskSearch").addEventListener("input", renderRiskList);
  $("#riskStatus").addEventListener("change", renderRiskList);
  $("#riskUploadButton").addEventListener("click", () => $("#riskUploadInput").click());
  $("#riskUploadInput").addEventListener("change", (event) => {
    const file = event.target.files?.[0];
    if (file) toast(`已选择名单文件：${file.name}。后端接口接入后将执行校验并入库。`);
    event.target.value = "";
  });
  $("#statsBusinessType").addEventListener("change", renderBusinessStats);
  $("#refreshStats").addEventListener("click", () => { renderBusinessStats(); toast("统计范围已更新（当前为前端原型数据）"); });
  $("#generateStatsSummary").addEventListener("click", generateStatsSummary);
  $("#batchBusinessType").addEventListener("change", () => {
    state.selected.clear();
    $("#selectedCount").textContent = "0";
    loadBatchApplications();
  });
  $("#startBatch").addEventListener("click", startBatch);
  $("#reloadJobs").addEventListener("click", loadJobs);
  $("#selectAll").addEventListener("click", () => {
    const allSelected = state.applications.length && state.applications.every((item) => state.selected.has(item.application_no));
    state.applications.forEach((item) => allSelected ? state.selected.delete(item.application_no) : state.selected.add(item.application_no));
    renderBatchApplications();
  });
  $("#assistantLauncher").addEventListener("click", () => {
    setAssistantOpen(!$("#assistantPanel").classList.contains("open"));
  });
  $("#assistantClose").addEventListener("click", () => setAssistantOpen(false));
  $$('[data-assistant-business]').forEach((button) => button.addEventListener("click", () => {
    setAssistantBusinessType(button.dataset.assistantBusiness);
  }));
  $("#assistantForm").addEventListener("submit", runAssistantAudit);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && $("#assistantPanel").classList.contains("open")) setAssistantOpen(false);
  });
}

async function init() {
  bindEvents();
  renderRiskList();
  renderBusinessStats();
  await Promise.all([loadHealth(), loadHistory(), loadBatchApplications(), loadJobs(), loadRules()]);
}

init();
