(() => {
  const ROOT_ID = "card-audit-extension-root";
  if (document.getElementById(ROOT_ID)) return;

  const escapeHtml = (value) => String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

  const businessTypeText = (value) => ({NEW:'新办',REPLACE:'补办',CANCEL:'注销',CHANGE:'变更'})[value] || value;
  const statusText = (value) => ({
    HIT: "未通过",
    NOT_APPLICABLE: "不适用",
    NOT_HIT: "未命中",
    NOT_EVALUATED: "未核验",
    ERROR: "执行异常",
  })[value] || value;
  const isAttentionStatus = (item) => item.status !== "NOT_HIT" && item.status !== "NOT_APPLICABLE";
  const riskText = (value) => ({
    HIGH: "高风险",
    MEDIUM_HIGH: "中风险",
    LOW: "低风险提醒",
    NONE: "无明显风险",
    UNKNOWN: "未核验",
  })[value] || "未核验";
  const maskPhone = (value) => {
    const text = String(value || "");
    return text.length >= 7 ? `${text.slice(0, 3)}****${text.slice(-4)}` : text;
  };
  const fieldValue = (value) => value == null || String(value).trim() === '' ? '未提供' : value;
  const renderEnterprise = (evidence) => {
    const registration = evidence.registration || {};
    const checkStatus = (part) => part.complete ? (part.hit ? '发现风险' : '已核验') : '未完成核验';
    const notice = (part) => part.complete ? '' : `<p class="card-audit-incomplete">未完成核验：${escapeHtml(part.message || '部分资料尚未获取')}</p>`;
    const fieldClass = (key) => ['Amount', 'Biaodi'].includes(key) ? 'amount'
      : ['AddDate', 'Liandate', 'Publicdate', 'Anno', 'Executeno'].includes(key) ? 'nowrap' : 'text';
    const sections = [
      ['经营异常', evidence.abnormal, [['AddReason', '列入原因'], ['AddDate', '列入日期'], ['DecisionOffice', '作出决定机关']]],
      ['失信核查', evidence.dishonest, [['Anno', '案号'], ['Liandate', '立案日期'], ['Executegov', '执行法院'], ['Executestatus', '履行情况'], ['ActionRemark', '失信行为'], ['Amount', '涉案金额（元）'], ['Publicdate', '发布日期'], ['Executeno', '执行依据文号']]],
      ['被执行人核查', evidence.enforcement, [['Anno', '案号'], ['Liandate', '立案时间'], ['ExecuteGov', '执行法院'], ['Biaodi', '执行标的（元）'], ['SuspectedApplicant', '申请执行人']]],
    ];
    return `<div class="card-audit-enterprise"><p class="card-audit-check-time">企查查核验时间：${escapeHtml(evidence.queried_at ? new Date(evidence.queried_at).toLocaleString('zh-CN') : '未执行')} · 本次审核证据</p>
      <section class="card-audit-enterprise-section"><header><h4>公司登记状态</h4><span>${checkStatus(registration)}</span></header>
        <div class="card-audit-table-scroll" role="region" aria-label="公司登记信息" tabindex="0"><dl class="card-audit-registration">${[['公司名称', registration.company_name], ['统一社会信用代码', registration.credit_code], ['登记状态', registration.status]].map(([label, value]) => `<div><dt>${label}</dt><dd>${escapeHtml(fieldValue(value))}</dd></div>`).join('')}</dl></div>${notice(registration)}</section>
      ${sections.map(([title, rawPart, fields]) => {
        const part = rawPart || {};
        const rows = part.records || [];
        return `<section class="card-audit-enterprise-section"><header><h4>${title}</h4><span>${checkStatus(part)}${rows.length ? ` · ${rows.length} 条` : ''}</span></header>${notice(part)}
          ${rows.length ? `<div class="card-audit-table-scroll" role="region" aria-label="${title}记录" tabindex="0"><table><caption>${title}明细（本次审核快照）</caption><thead><tr>${fields.map(([key, label]) => `<th scope="col" class="${fieldClass(key)}">${label}</th>`).join('')}</tr></thead><tbody>${rows.map(row => `<tr>${fields.map(([key]) => `<td class="${fieldClass(key)}">${escapeHtml(fieldValue(row[key]))}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="card-audit-scroll-hint">左右滚动查看全部字段</p>`
            : `<p>${part.complete ? (title === '经营异常' ? '未发现尚未移出的经营异常记录' : '未发现相关记录') : '暂无已确认记录，不能据此认定无风险'}</p>`}</section>`;
      }).join('')}</div>`;
  };
  const personLine = (name, id, phone) => `${escapeHtml(name || '—')}<small>${escapeHtml(id || '证件未提供')} · ${escapeHtml(phone || '电话未提供')}</small>`;
  const relatedCardHtml = (r) => `<article class="card-audit-rel-card ${r.is_current ? 'current' : ''}"><div class="card-audit-rel-top"><strong>${escapeHtml(r.application_no)}</strong>${r.is_current ? '<span class="tag">当前申请单</span>' : `<span class="st">${escapeHtml(r.application_status || '')}</span>`}</div><div class="card-audit-rel-co">${escapeHtml(r.company_name)}<small>${escapeHtml(r.unified_social_credit_code)} · ${escapeHtml(r.company_address)}</small></div><dl><dt>经办人</dt><dd>${personLine(r.agent_name, r.agent_id, r.agent_phone)}</dd><dt>法人</dt><dd>${personLine(r.legal_person_name, r.legal_person_id, r.legal_person_phone)}</dd><dt>操作员</dt><dd>${(r.operators || []).map(o => `<div>${personLine(o.name, o.person_id, o.phone)}</div>`).join('') || '—'}</dd></dl></article>`;
  const relatedStore = new Map();
  let relatedSequence = 0;
  const countUnit = (e) => e.company_count !== undefined ? ['关联企业', '家']
    : e.phone_count !== undefined ? ['关联号码', '个']
    : e.legal_person_count !== undefined ? ['关联法人', '人'] : ['关联人员', '人'];
  const renderRelatedApplications = (trace) => {
    const rows = trace.related_applications;
    const [label, unit] = countUnit(trace);
    const facts = Number.isFinite(trace.count) ? `<div class="card-audit-facts"><div><small>${label}</small><strong>${trace.incomplete ? '至少 ' : ''}${escapeHtml(trace.count)}<small>${unit}</small></strong></div>${trace.threshold !== undefined ? `<div><small>触发阈值</small><strong>≥ ${escapeHtml(trace.threshold)}<small>${unit}</small></strong></div>` : ''}</div>${trace.thresholds ? `<p class="card-audit-thr">低风险 ≥ ${escapeHtml(trace.thresholds.low)} · 中风险 ≥ ${escapeHtml(trace.thresholds.medium)} · 高风险 ≥ ${escapeHtml(trace.thresholds.high)} · 计数含本申请单</p>` : ''}${trace.incomplete ? '<p class="card-audit-incomplete">待核验：部分计数字段缺失，以上为已确认的最低数量。</p>' : ''}` : '';
    const key = `rel-${++relatedSequence}`;
    relatedStore.set(key, {rows, shown: 5});
    const more = rows.length > 5 ? `<button type="button" class="card-audit-more" data-card-audit-more="${key}">继续显示关联记录（5 / ${rows.length}）</button>` : '';
    return `<section class="card-audit-related">${facts}<div class="card-audit-rel-list" id="${key}">${rows.slice(0, 5).map(relatedCardHtml).join('') || '<p>当前主体内部角色关联，无其他申请单</p>'}</div>${more}</section>`;
  };
  const renderTrace = (trace) => {
    if (!trace) return '';
    if (trace.evidence_type === 'enterprise_risk') return renderEnterprise(trace);
    if (trace.blacklist_matches) return `<details class="card-audit-trace"><summary>命中名单 ${trace.blacklist_matches.length} 条</summary>${trace.blacklist_matches.map(r => `<p><b>${escapeHtml(r.subject)}</b> · ${escapeHtml(r.reason || '未填写原因')}</p>`).join('')}</details>`;
    if (trace.related_applications) return renderRelatedApplications(trace);
    if (!Array.isArray(trace.related_subjects)) return '';
    const related = trace.related_subjects;
    const phone = trace?.trigger?.phone || "";
    const applications = new Set(related.map((item) => item.application_no).filter(Boolean)).size;
    return `<section class="card-audit-trace"><header><strong>关联业务记录</strong><span>${related.length} 条 · ${applications} 张申请单</span></header><div class="card-audit-trace-trigger">触发号码：${escapeHtml(maskPhone(phone))}</div><div class="card-audit-trace-list">${related.map((item) => `<article><span class="${item.relation === "CURRENT" ? "current" : "history"}">${item.relation === "CURRENT" ? "当前申请" : "历史关联"}</span><strong>${escapeHtml(item.name || "未识别人员")}</strong><small>${escapeHtml(item.role || "人员")} · ${escapeHtml(item.application_no || "未提供")}</small><p>${escapeHtml(item.company_name || "公司名称未提供")}</p></article>`).join("") || "<em>暂无关联记录</em>"}</div></section>`;
  };

  let businessType = "NEW";

  const root = document.createElement("section");
  root.id = ROOT_ID;
  root.setAttribute("aria-label", "制卡审核助手");
  root.innerHTML = `
    <aside class="card-audit-panel needs-auth" aria-hidden="true">
      <header class="card-audit-header" title="按住此处可拖动审核助手">
        <span class="card-audit-avatar">审</span>
        <div><strong>制卡审核助手</strong><small class="card-audit-service-status"><i></i>正在连接审核服务</small></div>
        <button class="card-audit-signout" type="button">退出</button>
        <button class="card-audit-close" type="button" aria-label="关闭审核助手">×</button>
      </header>
      <form class="card-audit-login">
        <div class="card-audit-login-mark" aria-hidden="true">关</div>
        <h3>登录审核服务</h3>
        <p>使用审核系统管理员账号继续。</p>
        <label for="card-audit-login-username">账号</label>
        <input id="card-audit-login-username" type="text" value="root" autocomplete="username" autocapitalize="none" required maxlength="64" />
        <label for="card-audit-login-password">密码</label>
        <input id="card-audit-login-password" type="password" autocomplete="current-password" required maxlength="128" />
        <p class="card-audit-login-feedback" role="status" aria-live="polite"></p>
        <button class="card-audit-login-submit" type="submit">登录</button>
        <small>登录会话只保存在当前浏览器会话中。</small>
      </form>
      <div class="card-audit-types" role="group" aria-label="选择业务类型">
        <button class="active" type="button" data-card-audit-type="NEW" aria-pressed="true">新办业务</button>
        <button type="button" data-card-audit-type="CANCEL" aria-pressed="false">注销业务</button>
        <button type="button" data-card-audit-type="REPLACE" aria-pressed="false">补办业务</button>
        <button type="button" data-card-audit-type="CHANGE" aria-pressed="false">变更业务</button>
      </div>
      <div class="card-audit-messages" role="log" aria-live="polite">
        <article class="card-audit-message bot"><span>审核助手</span><div>您好，请选择业务类型并输入申请单编号。我会调用已配置的审核服务，只返回命中、未核验或异常规则。</div></article>
      </div>
      <form class="card-audit-form">
        <label for="card-audit-application-no">申请单编号</label>
        <div><input id="card-audit-application-no" autocomplete="off" placeholder="请输入新办申请单编号" required /><button type="submit">发送</button></div>
      </form>
      <p class="card-audit-note">本扩展不读取当前页面数据；审核建议须由人工确认。</p>
    </aside>
    <button class="card-audit-launcher" type="button" aria-label="打开制卡审核助手" aria-expanded="false" title="拖动可调整位置，点击打开审核助手"><b>审</b><span>审核助手</span></button>`;
  document.documentElement.append(root);

  const panel = root.querySelector(".card-audit-panel");
  const launcher = root.querySelector(".card-audit-launcher");
  const closeButton = root.querySelector(".card-audit-close");
  const messages = root.querySelector(".card-audit-messages");
  const form = root.querySelector(".card-audit-form");
  const input = root.querySelector("#card-audit-application-no");
  const sendButton = form.querySelector('button[type="submit"]');
  const serviceStatus = root.querySelector(".card-audit-service-status");
  const loginForm = root.querySelector(".card-audit-login");
  const loginUsername = root.querySelector("#card-audit-login-username");
  const loginPassword = root.querySelector("#card-audit-login-password");
  const loginFeedback = root.querySelector(".card-audit-login-feedback");
  const loginSubmit = root.querySelector(".card-audit-login-submit");
  const logoutButton = root.querySelector(".card-audit-signout");

  function showAuthRequired(message = "请输入管理员账号和密码以继续。") {
    panel.classList.add("needs-auth");
    messages.replaceChildren();
    loginPassword.value = "";
    loginFeedback.textContent = message;
    serviceStatus.classList.remove("online");
    serviceStatus.classList.add("offline");
    serviceStatus.innerHTML = "<i></i>需要登录审核服务";
  }

  function showWorkspace() {
    panel.classList.remove("needs-auth");
    messages.innerHTML = '<article class="card-audit-message bot"><span>审核助手</span><div>您好，请选择业务类型并输入申请单编号。我会调用已配置的审核服务，只返回命中、未核验或异常规则。</div></article>';
    loginFeedback.textContent = "";
    serviceStatus.classList.remove("offline");
    serviceStatus.classList.add("online");
    serviceStatus.innerHTML = "<i></i>审核服务已连接";
  }

  function enableDragging() {
    const header = root.querySelector(".card-audit-header");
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
      root.style.setProperty("--card-audit-offset-x", `${offsetX}px`);
      root.style.setProperty("--card-audit-offset-y", `${offsetY}px`);
    };

    const keepInViewport = () => {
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
    window.addEventListener("resize", keepInViewport);
    return keepInViewport;
  }

  const keepInViewport = enableDragging();

  function setOpen(open) {
    panel.classList.toggle("open", open);
    panel.setAttribute("aria-hidden", String(!open));
    launcher.setAttribute("aria-expanded", String(open));
    launcher.setAttribute("aria-label", open ? "收起制卡审核助手" : "打开制卡审核助手");
    if (open) {
      window.setTimeout(() => {
        keepInViewport();
        (panel.classList.contains("needs-auth") ? loginUsername : input).focus();
      }, 190);
    }
  }

  function appendMessage(role, html, pending = false) {
    const item = document.createElement("article");
    item.className = `card-audit-message ${role}${pending ? " pending" : ""}`;
    item.innerHTML = `<span>${role === "user" ? "您" : "审核助手"}</span><div>${html}</div>`;
    messages.append(item);
    messages.scrollTop = messages.scrollHeight;
    return item;
  }

  function ruleFactText(item) {
    const evidence = item.evidence || [];
    const counted = evidence.find((e) => Number.isFinite(e.count) && e.related_applications);
    if (counted) {
      const [label, unit] = countUnit(counted);
      return `${label} <b>${counted.incomplete ? '至少 ' : ''}${escapeHtml(counted.count)}</b> ${unit}${counted.threshold !== undefined ? ` · 阈值 ≥ ${escapeHtml(counted.threshold)}` : ''}`;
    }
    const blacklist = evidence.find((e) => e.blacklist_matches);
    if (blacklist) return `命中名单 <b>${blacklist.blacklist_matches.length}</b> 条`;
    const enterprise = evidence.find((e) => e.evidence_type === 'enterprise_risk');
    if (enterprise) {
      const total = (part) => ((part || {}).records || []).length;
      return `经营异常 <b>${total(enterprise.abnormal)}</b> · 失信 <b>${total(enterprise.dishonest)}</b> · 被执行 <b>${total(enterprise.enforcement)}</b>`;
    }
    return escapeHtml(item.summary || '');
  }

  function ruleRowHtml(item) {
    const hit = item.status === 'HIT';
    const label = hit ? riskText(item.risk_level).replace('提醒', '') : statusText(item.status);
    const labelClass = hit ? `risk-${escapeHtml(item.risk_level)}` : `status-${escapeHtml(item.status)}`;
    const structured = (item.evidence || []).some((e) => e.related_applications || e.blacklist_matches || e.evidence_type === 'enterprise_risk');
    return `<details class="card-audit-rule-detail" data-rule-id="${escapeHtml(item.rule_id)}"><summary><span class="card-audit-r1"><b class="card-audit-rid">${escapeHtml(item.rule_id)}</b><span class="card-audit-rname">${escapeHtml(item.subject_role ? `${item.rule_name}（${item.subject_role}）` : item.rule_name)}</span><em class="${labelClass}">${escapeHtml(label)}</em></span><span class="card-audit-r2"><span class="card-audit-fact">${ruleFactText(item)}</span><span class="card-audit-detail-toggle"><span class="when-closed">查看关联详情</span><span class="when-open">收起</span><i aria-hidden="true"></i></span></span></summary><div class="card-audit-rule-body">${structured ? '' : `<p>${escapeHtml(item.summary)}</p>`}${(item.evidence || []).map(renderTrace).join("")}</div></details>`;
  }

  function stageHtml(stage) {
    if (stage.applicable === false) return '';
    const attention = (stage.rule_results || []).filter(isAttentionStatus);
    if (!attention.length) return '';
    const hits = attention.filter((item) => item.status === 'HIT').length;
    let content;
    if (stage.operator_results?.length) {
      const scoped = new Set(stage.operator_results.map((o) => `operator:${o.sequence}`));
      content = stage.operator_results.map((o) => {
        const rows = (o.rule_results || []).filter(isAttentionStatus);
        return rows.length ? `<div class="card-audit-subject">操作员${escapeHtml(o.sequence)} · ${escapeHtml(o.name || '姓名未提供')}<small>${escapeHtml(o.person_id || '证件未提供')}</small></div>${rows.map(ruleRowHtml).join('')}` : '';
      }).join('') + attention.filter((item) => !scoped.has(item.subject_ref)).map(ruleRowHtml).join('');
    } else content = attention.map(ruleRowHtml).join('');
    return `<section class="card-audit-stage"><h4 class="card-audit-stage-title">${escapeHtml(stage.stage_name)}${hits ? `<em>命中 ${hits} 项</em>` : '<em class="pending">待核验</em>'}</h4>${content}</section>`;
  }

  function summaryBlockHtml(summary) {
    if (!summary?.risk_summary) return '';
    const by = String(summary.generated_by || 'rules');
    const llm = by.startsWith('llm:');
    const note = by === 'rules:model_fallback' ? '模型调用失败，已改用规则生成' : by === 'rules:model_url_missing' ? '未配置模型，使用规则生成' : '';
    const tip = [llm ? `模型生成 · ${by.slice(4)}` : '规则生成', note].filter(Boolean).join(' · ');
    return `<div class="card-audit-ai-bar ${llm ? 'llm' : 'rules'}" title="${escapeHtml(tip)}"><em>${llm ? 'AI 摘要' : '审核摘要'}</em><span>${escapeHtml(summary.risk_summary)}</span></div>`;
  }

  function resultHtml(result) {
    const stages = result.stage_results?.length ? result.stage_results : [{
      stage_name: result.business_type === "CANCEL" ? "公司审核" : "综合审核",
      risk_level: result.risk_level,
      opinion: result.summary?.risk_summary || "审核已完成",
      rule_results: result.rule_results || [],
    }];
    const attentionCount = (result.rule_results || []).filter(isAttentionStatus).length;
    const body = stages.map(stageHtml).join("");
    const clear = !body ? (result.risk_level === "UNKNOWN"
      ? '<div class="card-audit-pending-note"><b>待核验</b>存在尚未完成的核验项，未命中不等于无风险，请补充资料后重新审核。</div>'
      : '<div class="card-audit-stage-pass">已执行的审核规则未命中任何风险</div>') : '';
    return `
      <div class="card-audit-result-head"><div><b>${escapeHtml(result.company_name || "企业名称未保存")}</b><span>${escapeHtml(result.application_no)} · ${businessTypeText(result.business_type)}</span></div><em class="risk-${escapeHtml(result.risk_level)}">${escapeHtml(riskText(result.risk_level))}</em></div>
      ${summaryBlockHtml(result.summary) || '<p class="card-audit-summary">审核已完成</p>'}
      <strong class="card-audit-caption">分阶段审核意见 · 需关注规则 ${attentionCount} 项</strong>
      <div class="card-audit-stage-list">${body}${clear}</div>`;
  }

  const pendingHtml = () => '<div class="card-audit-progress"><div class="card-audit-progress-head"><i class="card-audit-loading"></i>正在审核，请稍候…</div><ol><li>读取申请单信息</li><li>经办人审核</li><li>公司审核</li><li>操作员审核</li><li>AI 摘要</li></ol></div>';

  function callExtension(message) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage(message, (response) => {
        if (chrome.runtime.lastError) {
          reject(new Error("扩展通信失败，请重新加载扩展后重试。"));
          return;
        }
        if (!response?.ok) {
          const error = new Error(response?.error || "审核请求失败");
          error.needsLogin = Boolean(response?.needsLogin);
          reject(error);
          return;
        }
        resolve(response.data);
      });
    });
  }

  messages.addEventListener("click", (event) => {
    const button = event.target.closest("[data-card-audit-more]");
    if (!button) return;
    const info = relatedStore.get(button.dataset.cardAuditMore);
    if (!info) return;
    const end = Math.min(info.rows.length, info.shown + 25);
    messages.querySelector(`#${button.dataset.cardAuditMore}`).insertAdjacentHTML("beforeend", info.rows.slice(info.shown, end).map(relatedCardHtml).join(""));
    info.shown = end;
    if (end >= info.rows.length) button.remove();
    else button.textContent = `继续显示关联记录（${end} / ${info.rows.length}）`;
  });
  launcher.addEventListener("click", () => setOpen(!panel.classList.contains("open")));
  closeButton.addEventListener("click", () => setOpen(false));
  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!loginForm.reportValidity()) return;
    loginSubmit.disabled = true;
    loginSubmit.textContent = "正在登录…";
    loginFeedback.textContent = "";
    try {
      await callExtension({type: "login", username: loginUsername.value.trim(), password: loginPassword.value});
      loginPassword.value = "";
      showWorkspace();
    } catch (error) {
      showAuthRequired(error.message);
      loginUsername.focus();
    } finally {
      loginSubmit.disabled = false;
      loginSubmit.textContent = "登录";
    }
  });
  logoutButton.addEventListener("click", async () => {
    logoutButton.disabled = true;
    try {
      await callExtension({type: "logout"});
      showAuthRequired("已退出审核服务，请重新登录后继续。");
    } catch (error) {
      showAuthRequired(error.message);
    } finally {
      logoutButton.disabled = false;
    }
  });
  root.querySelectorAll("[data-card-audit-type]").forEach((button) => {
    button.addEventListener("click", () => {
      businessType = button.dataset.cardAuditType;
      root.querySelectorAll("[data-card-audit-type]").forEach((item) => {
        const active = item === button;
        item.classList.toggle("active", active);
        item.setAttribute("aria-pressed", String(active));
      });
      input.placeholder = `请输入${businessTypeText(businessType)}申请单编号`;
      input.focus();
    });
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const applicationNo = input.value.replace(/\s+/g, "");
    if (!applicationNo) return;
    appendMessage("user", `${businessTypeText(businessType)} · ${escapeHtml(applicationNo)}`);
    const pending = appendMessage("bot", pendingHtml(), true);
    input.value = "";
    input.disabled = true;
    sendButton.disabled = true;
    sendButton.textContent = "审核中";
    try {
      const result = await callExtension({ type: "audit", applicationNo, businessType });
      pending.classList.remove("pending");
      pending.querySelector("div").innerHTML = resultHtml(result);
    } catch (error) {
      pending.classList.remove("pending");
      pending.classList.add("error");
      pending.querySelector("div").innerHTML = `<b>本次审核未完成</b><p>${escapeHtml(error.message)}</p><small>请检查审核服务连接、业务类型、申请编号以及业务数据导入状态。</small>`;
      if (error.needsLogin) showAuthRequired(error.message);
    } finally {
      input.disabled = false;
      sendButton.disabled = false;
      sendButton.textContent = "发送";
      messages.scrollTop = messages.scrollHeight;
      input.focus();
    }
  });

  callExtension({ type: "health" })
    .then(showWorkspace)
    .catch((error) => {
      if (error.needsLogin) {
        showAuthRequired("请登录审核系统管理员账号后使用扩展。");
        return;
      }
      serviceStatus.classList.add("offline");
      serviceStatus.innerHTML = "<i></i>审核服务连接失败";
      serviceStatus.title = error.message;
      appendMessage("bot", `<b>审核服务连接失败</b><p>${escapeHtml(error.message)}</p>`);
    });
})();
