const state = {
  view: 'single',
  syncAvailable: false,
  liveSync: false,
  audit: null,
  history: [],
  historyPage: 1,
  historyFilter: 'all',
  batchAudit: null,
  jobs: [],
  rules: [],
  ruleBusinessType: "NEW",
  assistantBusinessType: "NEW",
  assistantAudit: null,
  riskTab: "USER",
  riskStatus: "",
};
let historyLoadSequence = 0, singleDetailSequence = 0;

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
    headers: { ...(options.body instanceof FormData ? {} : { "Content-Type": "application/json" }), ...(options.headers || {}) },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    if (response.status === 401) window.location.assign('/login');
    throw new Error(typeof body.detail === "string" ? body.detail : body.detail ? "输入参数格式不正确，请检查日期和字段" : `请求失败（${response.status}）`);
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
    MEDIUM_HIGH: "中风险",
    LOW: "低风险",
    NONE: "无明显风险",
    UNKNOWN: "未定级",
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

function renderStageRuleItem(item) {
  return `<li class="stage-rule-item-rich"><details class="rule-disclosure" data-rule-id="${escapeHtml(item.rule_id)}"><summary class="stage-rule-summary"><em class="rule-status status-${item.status}">${escapeHtml(statusText(item.status))}</em><b class="rule-id">${escapeHtml(item.rule_id)}</b><span class="rule-name">${escapeHtml(item.rule_name)}</span><span class="rule-result-labels">${riskIndicator(item.risk_level,true)}<span class="rule-detail-toggle">详情<i aria-hidden="true"></i></span></span></summary><div class="rule-detail-body">${ruleConclusionHtml(item)}${ruleEvidenceHtml(item)}</div></details></li>`;
}

function businessTypeText(value) { return businessLabels[value] || value || '未知业务'; }

function formatDate(value) {
  return value ? new Date(value).toLocaleString("zh-CN") : "时间未提供";
}

function setView(view) {
  state.view=view;
  $$(".nav-item").forEach((item) => item.classList.toggle("active", item.dataset.view === view));
  $$(".view").forEach((item) => item.classList.remove("active"));
  $(`#${view}View`).classList.add("active");
  window.scrollTo(0,0);
  if (view === "single") $("#applicationNoInput").focus();
  if (view === "batch") { loadBatchApplications(); loadBatchWorkspace(); }
  if (view === "rules") loadRules();
  if (view === "riskList") renderRiskList();
  if (view === "businessStats") { if (riskState.part === "risk") enterRiskTab(); else renderBusinessStats(); }
  if (view === "settings") window.IntegrationSettings ? window.IntegrationSettings.open() : loadDataSync();
}

async function loadHealth() {
  try {
    const data = await api("/api/health");
    const source = data.data_source;
    state.syncAvailable=Boolean(data.sync_available);state.liveSync=Boolean(data.live_sync);
    $('#refreshSource').textContent=state.liveSync?'数据对齐设置':'重新导入业务表';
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
  const sequence = ++historyLoadSequence;
  const list = $("#historyList");
  list.classList.add("loading");
  try {
    const query = encodeURIComponent($("#historySearchInput").value.trim());
    const extra = ({high:'&risk_level=HIGH',todo:'&risk_preset=MID_PLUS&manual_status=UNREVIEWED'})[state.historyFilter] || '';
    const data = await api(`/api/audits/history/search?origin=SINGLE&query=${query}&page_size=30&page=${state.historyPage}${extra}`);
    if (sequence !== historyLoadSequence) return;
    state.history = data.items;
    $("#historyCount").textContent = `${data.total} 条`;
    $("#statHistory").textContent = data.total;
    list.innerHTML = data.items.length ? data.items.map(item => historyItemHtml(item,'SINGLE',state.audit?.audit_id)).join('') : `<div class="empty-list">${state.historyFilter === 'all' ? '暂无匹配的实时辅助审核记录。' : '当前筛选下没有记录。'}</div>`;
    $('#historyPager').innerHTML = historyPagerHtml(state.historyPage,data.total,30,'single');
    $$('#historyList [data-audit-id]').forEach(item => item.addEventListener('click',() => selectHistory(item.dataset.auditId)));
    $$('[data-single-page]').forEach(button => button.addEventListener('click',() => {state.historyPage=Number(button.dataset.singlePage);loadHistory();}));
  } catch (error) {
    if (sequence !== historyLoadSequence) return;
    list.innerHTML = `<div class="empty-list">${escapeHtml(error.message)}</div>`;
    $('#historyPager').innerHTML = '';
  } finally {
    if (sequence === historyLoadSequence) list.classList.remove("loading");
  }
}

async function selectHistory(auditId) {
  const sequence = ++singleDetailSequence;
  try {
    const detail = await api(`/api/audits/${encodeURIComponent(auditId)}`);
    if (sequence !== singleDetailSequence) return;
    if (detail.result.origin !== 'SINGLE') return toast('请在历史批量审核历史中查看该记录');
    state.audit = detail.result;
    $("#applicationNoInput").value = state.audit.application_no;
    $("#singleBusinessType").value = state.audit.business_type || "NEW";
    renderAuditResult(detail.result, detail.decisions || [],detail.review_state);
    $$("[data-audit-id]").forEach((item) => item.classList.toggle("active", item.dataset.auditId === auditId));
  } catch (error) {
    toast(error.message);
  }
}

const SINGLE_TYPE_KEY = "card-audit.singleBusinessType";

function rememberedBusinessType() {
  try { return window.localStorage?.getItem(SINGLE_TYPE_KEY) || ""; } catch { return ""; }
}

function rememberBusinessType(value) {
  try { window.localStorage?.setItem(SINGLE_TYPE_KEY,value); } catch { /* storage may be unavailable */ }
}

function cleanApplicationNo(value) {
  return String(value ?? "").replace(/\s+/g,"");
}

function showAuditPending(applicationNo, businessType) {
  $("#emptyDetail").classList.add("hidden");
  $("#applicationDetail").classList.remove("hidden");
  $("#detailNo").textContent = applicationNo;
  $("#detailCompany").textContent = "正在审核…";
  $("#detailMeta").innerHTML = `<span>${escapeHtml(businessTypeText(businessType))}</span>`;
  $("#auditResult").innerHTML = auditPendingHtml();
  $("#decisionBar").classList.add("hidden");
  $("#rerunAudit").disabled = true;
}

function restoreAfterFailedAudit() {
  $("#rerunAudit").disabled = false;
  if (state.audit) renderAuditResult(state.audit, []);
  else { $("#applicationDetail").classList.add("hidden"); $("#emptyDetail").classList.remove("hidden"); }
}

async function runAudit(applicationNo, businessType) {
  const button = $("#runAudit");
  button.disabled = true;
  button.textContent = "正在审核…";
  showAuditPending(applicationNo, businessType);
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
    $("#rerunAudit").disabled = false;
    renderAuditResult(result, []);
    await loadHistory();
    toast(`${businessTypeText(businessType)}业务审核已完成`);
    return true;
  } catch (error) {
    restoreAfterFailedAudit();
    toast(error.message);
    return false;
  } finally {
    button.disabled = false;
    button.textContent = "开始审核";
    $("#applicationNoInput").focus();
  }
}

async function runAuditByApplicationNo(event) {
  event?.preventDefault();
  const applicationNo = cleanApplicationNo($("#applicationNoInput").value);
  const businessType = $("#singleBusinessType").value;
  if (!applicationNo) return toast("请输入申请单号");
  rememberBusinessType(businessType);
  const ok = await runAudit(applicationNo, businessType);
  if (ok) $("#applicationNoInput").select();
}

async function rerunCurrentAudit() {
  if (!state.audit) return runAuditByApplicationNo();
  await runAudit(state.audit.application_no, state.audit.business_type || "NEW");
}

function renderAuditResult(result, decisions = [], reviewState = null) {
  $("#emptyDetail").classList.add("hidden");
  $("#applicationDetail").classList.remove("hidden");
  $("#detailNo").textContent = result.application_no;
  $("#detailCompany").textContent = result.company_name || "企业名称未保存";
  $("#detailMeta").innerHTML = [result.application_status,businessTypeText(result.business_type),`申请 ${formatDate(result.application_time)}`,`审核 ${formatDate(result.created_at)}`].map(v => `<span>${escapeHtml(v)}</span>`).join("") + '<select id="auditVersionSelect" aria-label="选择历史审核版本"></select>';
  $("#auditVersionSelect").addEventListener("change",e => selectHistory(e.target.value));
  $("#auditResult").innerHTML = singleResultHtml(result,decisions,reviewState);
  $("#auditResult").scrollTop = 0;
  renderDecisionBar(result);
  loadAuditVersions(result);
}

function renderDecisionBar(result) {
  const select = $("#decisionSelect");
  [...select.querySelectorAll("[data-revoke-option]")].forEach(option => option.remove());
  if (result.human_review?.active) {
    const option = new Option("撤销人工结论","撤销人工结论");
    option.dataset.revokeOption = "1";
    select.add(option);
  }
  select.value = "";
  $("#decisionComment").value = "";
  $("#decisionBar").classList.remove("hidden");
}

function nextPendingAuditId(currentId) {
  const rows = state.history || [];
  const index = rows.findIndex(item => item.audit_id === currentId);
  const after = index >= 0 ? rows.slice(index + 1) : rows;
  const candidate = after.find(item => item.audit_id !== currentId && !item.human_review?.active);
  return candidate?.audit_id || "";
}

async function saveDecision(goNext = false) {
  if (!state.audit) return;
  if (!$("#decisionSelect").value) return toast("请选择人工复核风险等级");
  const reviewed = state.audit;
  const nextId = goNext === true ? nextPendingAuditId(reviewed.audit_id) : "";
  try {
    await api(`/api/audits/${encodeURIComponent(reviewed.audit_id)}/decision`, {
      method: "POST",
      body: JSON.stringify({ decision: $("#decisionSelect").value, comment: $("#decisionComment").value, reviewer: $("#decisionReviewer").value.trim() || "海关审核人员" }),
    });
    toast("人工审核结论已保存");
    await refreshAssistantReviews(reviewed);
    if (goNext === true) {
      await loadHistory();
      if (nextId) await selectHistory(nextId);
      else { toast("已无待复核记录"); $("#applicationNoInput").focus(); }
      return;
    }
    if (state.audit?.audit_id === reviewed.audit_id) await selectHistory(reviewed.audit_id);
    await loadHistory();
  } catch (error) {
    toast(error.message);
  }
}

function setHistoryFilter(filter) {
  state.historyFilter = filter;
  state.historyPage = 1;
  $$("[data-history-filter]").forEach(chip => {
    const active = chip.dataset.historyFilter === filter;
    chip.classList.toggle("active", active);
    chip.setAttribute("aria-pressed", String(active));
  });
  loadHistory();
}

async function refreshSource() {
  if(state.liveSync){setView('settings');return;}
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

function assistantStageHtml(stage) { return stageDetailHtml(stage); }

function assistantResultHtml(result) {
  const stages = result.stage_results?.length ? result.stage_results : [{
    stage_name: result.business_type === "CANCEL" ? "公司审核" : "综合审核",
    risk_level: result.risk_level,
    opinion: result.summary?.risk_summary || "审核已完成",
    rule_results: result.rule_results || [],
  }];
  const attentionCount = (result.rule_results || []).filter(isAttentionStatus).length;
  const manual = result.human_review;
  return `
    <div class="assistant-result-head">
      <div><b>${escapeHtml(result.company_name || "企业名称未保存")}</b><span>${escapeHtml(result.application_no)} · ${businessTypeText(result.business_type)}</span></div>
      ${riskSelectorHtml(result,'','审核助手综合风险等级，选择后保存人工结论',true)}
    </div>
    <p class="assistant-summary">${escapeHtml(result.summary?.risk_summary || '审核已完成')}</p>
    ${manual?.active ? `<p class="assistant-review-meta">已人工复核 · ${escapeHtml(manual.reviewer)} · ${escapeHtml(formatDate(manual.created_at))}${manual.comment ? ` · ${escapeHtml(manual.comment)}` : ''}</p>` : ''}
    <form class="assistant-review-form">
      <label>复核人员<input class="assistant-reviewer" value="海关审核人员" autocomplete="name" /></label>
      <label>复核说明<input class="assistant-review-comment" placeholder="填写人工审核意见（可选）" /></label>
      <button class="assistant-review-save primary-button" type="submit">保存人工结论</button>
      <p class="assistant-review-status" role="status" aria-live="polite"></p>
    </form>
    <div class="assistant-result-caption">分阶段审核意见 · 需关注规则 ${attentionCount} 项</div>
    <div class="assistant-stage-list">${stages.map(assistantStageHtml).join("")}</div>
    <button class="assistant-view-detail" type="button">在审核页面查看完整记录</button>`;
}

function renderAssistantResult(bubble, result, reviewState = null) {
  bubble.dataset.auditId = result.audit_id;
  bubble.dataset.applicationNo = result.application_no;
  bubble.dataset.businessType = result.business_type;
  bubble.innerHTML = reviewStateNotice(reviewState) + assistantResultHtml(result);
  if (state.assistantAudit?.audit_id === result.audit_id) state.assistantAudit = result;
  bindRiskSelector(bubble.querySelector('.risk-selector select'));
  bubble.querySelector('.assistant-review-form').addEventListener('submit', event => {
    event.preventDefault();
    saveAssistantDecision(bubble, result);
  });
  bubble.querySelector('.assistant-view-detail').addEventListener('click', async () => {
    await selectHistory(result.audit_id);
    if (state.audit?.audit_id !== result.audit_id) return;
    setView('single');
    setAssistantOpen(false);
    $('#applicationDetail').scrollIntoView({behavior:'smooth',block:'start'});
  });
}

async function refreshAssistantReviews(result, exceptBubble = null) {
  const bubbles = $$('#assistantMessages .assistant-bubble[data-audit-id]').filter(bubble =>
    bubble !== exceptBubble && bubble.dataset.reviewSaving !== 'true' &&
    bubble.dataset.applicationNo === result.application_no && bubble.dataset.businessType === result.business_type);
  await Promise.all(bubbles.map(async bubble => {
    try {
      const detail = await api(`/api/audits/${encodeURIComponent(bubble.dataset.auditId)}`);
      if (bubble.dataset.reviewSaving !== 'true') renderAssistantResult(bubble,detail.result,detail.review_state);
    } catch (error) {
      bubble.querySelector('.assistant-review-status').textContent = `结论刷新失败：${error.message}。可在审核页面查看完整记录。`;
    }
  }));
}

async function saveAssistantDecision(bubble, result) {
  const select = bubble.querySelector('.risk-selector select');
  const reviewer = bubble.querySelector('.assistant-reviewer');
  const comment = bubble.querySelector('.assistant-review-comment');
  const button = bubble.querySelector('.assistant-review-save');
  const status = bubble.querySelector('.assistant-review-status');
  if (button.disabled || bubble.dataset.reviewSaving === 'true') return;
  if (!select.value) { status.textContent = '请选择人工复核风险等级'; return; }
  const payload = {decision:select.value,comment:comment.value,reviewer:reviewer.value.trim() || '海关审核人员'};
  const controls = [select,reviewer,comment,button];
  controls.forEach(control => { control.disabled = true; });
  bubble.dataset.reviewSaving = 'true';
  button.textContent = '正在保存…';
  status.textContent = '';
  let saved = false;
  try {
    await api(`/api/audits/${encodeURIComponent(result.audit_id)}/decision`, {method:'POST',body:JSON.stringify(payload)});
    saved = true;
    const detail = await api(`/api/audits/${encodeURIComponent(result.audit_id)}`);
    renderAssistantResult(bubble,detail.result,detail.review_state);
    bubble.querySelector('.assistant-review-status').textContent = '人工审核结论已保存';
    await refreshAssistantReviews(result,bubble);
    if (state.audit?.application_no === result.application_no && state.audit?.business_type === result.business_type)
      await selectHistory(state.audit.audit_id);
    if (state.batchAudit?.application_no === result.application_no && state.batchAudit?.business_type === result.business_type && $('#auditDetailDialog')?.open)
      await selectBatchHistory(state.batchAudit.audit_id);
    await loadHistory();
  } catch (error) {
    bubble.querySelector('.assistant-review-status').textContent = saved
      ? `人工结论已保存，但结果刷新失败：${error.message}。请在审核页面查看完整记录。`
      : `保存失败：${error.message}`;
  } finally {
    bubble.dataset.reviewSaving = 'false';
    controls.forEach(control => { control.disabled = false; });
    button.textContent = '保存人工结论';
  }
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
    renderAssistantResult(pending.querySelector('.assistant-bubble'),result);
    await loadHistory();
  } catch (error) {
    pending.classList.remove("pending");
    pending.classList.add("assistant-message-error");
    pending.querySelector(".assistant-bubble").innerHTML = `<b>本次审核未完成</b><p>${escapeHtml(error.message)}</p><span>请确认业务类型、申请单编号以及爬虫数据是否已导入。</span>`;
  } finally {
    input.disabled = false;
    button.disabled = false;
    button.textContent = "发送";
    $("#assistantMessages").scrollTop = $("#assistantMessages").scrollHeight;
    input.focus();
  }
}

function bindEvents() {
  enableAssistantDragging();bindManagementEvents();bindChartsEvents();bindRiskEvents();
  $$(".nav-item").forEach(item => item.addEventListener("click",() => setView(item.dataset.view)));
  $("#singleAuditForm").addEventListener("submit",runAuditByApplicationNo);
  $("#rerunAudit").addEventListener("click",rerunCurrentAudit);
  $("#saveDecision").addEventListener("click",() => saveDecision(false));
  $("#saveDecisionNext").addEventListener("click",() => saveDecision(true));
  $$("[data-history-filter]").forEach(chip => chip.addEventListener("click",() => setHistoryFilter(chip.dataset.historyFilter)));
  $("#singleBusinessType").addEventListener("change",e => rememberBusinessType(e.target.value));
  document.addEventListener("keydown",event => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && state.view === "single" && !$("#decisionBar").classList.contains("hidden")) {
      event.preventDefault();saveDecision(true);
    }
  });
  $("#historySearchButton").addEventListener("click",() => {state.historyPage=1;loadHistory();});
  $("#historySearchInput").addEventListener("keydown",e => {if(e.key==="Enter"){state.historyPage=1;loadHistory();}});
  $("#refreshSource").addEventListener("click",refreshSource);
  $$('[data-risk-tab]').forEach(button => button.addEventListener('click',() => {state.riskTab=button.dataset.riskTab;state.riskStatus='';$("#riskSearch").value='';renderRiskList();}));
  $$('[data-risk-status]').forEach(button => button.addEventListener('click',() => {state.riskStatus=button.dataset.riskStatus;renderRiskList();}));
  let riskSearchTimer;
  $("#riskSearch").addEventListener("input",() => {clearTimeout(riskSearchTimer);riskSearchTimer=setTimeout(renderRiskList,220);});
  $("#riskUploadButton").addEventListener("click",() => $("#riskUploadInput").click());
  $("#riskUploadInput").addEventListener("change",uploadRisks);
  $("#startBatch").addEventListener("click",startBatch);$("#reloadJobs").addEventListener("click",loadBatchWorkspace);
  $("#assistantLauncher").addEventListener("click",() => setAssistantOpen(!$("#assistantPanel").classList.contains("open")));
  $("#assistantClose").addEventListener("click",() => setAssistantOpen(false));
  $$('[data-assistant-business]').forEach(button => button.addEventListener('click',() => setAssistantBusinessType(button.dataset.assistantBusiness)));
  $("#assistantForm").addEventListener("submit",runAssistantAudit);
  bindSettingsEvents();
  document.addEventListener("keydown",event => {if(event.key==="Escape" && $("#assistantPanel").classList.contains("open"))setAssistantOpen(false);});
}

async function init() {
  bindEvents();
  const remembered = rememberedBusinessType();
  if (remembered && [...$("#singleBusinessType").options].some(o => o.value === remembered)) $("#singleBusinessType").value = remembered;
  $("#applicationNoInput").focus();
  await Promise.all([loadHealth(),loadHistory(),loadRules()]);
}
init();
