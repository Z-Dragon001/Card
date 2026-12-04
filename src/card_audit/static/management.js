/* Persistent rule, watchlist and batch workflows. Shared rendering with single audits. */
const businessLabels = { NEW: '新办', REPLACE: '补办', CANCEL: '注销', CHANGE: '变更' };
const allApplicationStatuses = ['已处理','受理中','已提交','制卡中','需提供介质','暂存','导入中','退单','强制办结'];
const riskTabMeta = {
  USER: { label: '用户黑名单', identifier: '证件号（支持护照）' },
  REGION: { label: '地区黑名单', identifier: '地区编码（可选）' },
  COMPANY: { label: '公司黑名单', identifier: '统一社会信用代码' },
};
let riskRows = [], riskLoadSequence = 0, ruleSavePending = new Set(), pendingBatch = null;
let batchHistoryPage = 1, batchResultsPage = 1, batchHistoryJob = '', batchFilterTotal = 0;
let batchFilterSequence = 0, batchJobsSequence = 0, batchResultsSequence = 0, batchDetailSequence = 0;
const evidencePages = new Map();
const ruleDrafts = new Map();
let batchVisibleRows = [];
const selectedBatchAudits = new Set();
let evidenceSequence = 0;

function personCell(name, id, phoneValue) {
  return `<strong>${escapeHtml(name || '—')}</strong><small>${escapeHtml(id || '证件未提供')}</small><small>${escapeHtml(phoneValue || '电话未提供')}</small>`;
}

function relatedRowsHtml(rows) {
  return rows.map(r => `<tr class="${r.is_current ? 'current-evidence-row' : ''}"><td><strong>${escapeHtml(r.application_no)}</strong>${r.is_current ? '<span class="current-application-tag">当前申请单</span>' : ''}<small>${escapeHtml(r.application_status || '')}</small><small>${escapeHtml(formatDate(r.application_time))}</small></td><td><strong>${escapeHtml(r.company_name)}</strong><small>${escapeHtml(r.unified_social_credit_code)}</small><small>${escapeHtml(r.company_address)}</small></td><td>${personCell(r.agent_name,r.agent_id,r.agent_phone)}</td><td>${personCell(r.legal_person_name,r.legal_person_id,r.legal_person_phone)}</td><td>${(r.operators || []).map(o => `<div class="person-occurrence">${personCell(o.name,o.person_id,o.phone)}</div>`).join('') || '—'}</td></tr>`).join('');
}

function ruleConclusionHtml(item) {
  const evidence = item.evidence?.find(e => Number.isFinite(e.count));
  let conclusion = '';
  if (item.status === 'HIT' && evidence) {
    const [label,unit] = evidence.company_count !== undefined ? ['关联企业','家']
      : evidence.phone_count !== undefined ? ['关联号码','个']
      : evidence.legal_person_count !== undefined ? ['关联法人','人'] : ['关联人员','人'];
    conclusion = `<div class="rule-facts"><span><small>${label}</small><strong>${evidence.incomplete ? '至少 ' : ''}${evidence.count}<small>${unit}</small></strong></span><span><small>触发阈值</small><strong>≥ ${evidence.threshold}<small>${unit}</small></strong></span><span class="fact-note">${item.rule_id === 'N-O03' ? '已核对跨企业双向关系' : '计数含本申请单'}</span></div>${evidence.thresholds ? `<p class="threshold-explanation">低风险 ≥ ${evidence.thresholds.low} · 中风险 ≥ ${evidence.thresholds.medium} · 高风险 ≥ ${evidence.thresholds.high}</p>` : ''}${evidence.incomplete ? '<p class="incomplete-evidence-note">待核验：部分计数字段缺失，以上为已确认的最低数量，仍需补充核验。</p>' : ''}`;
  } else if (!item.evidence?.some(e => e.blacklist_matches?.length)) {
    conclusion = `<p class="rule-summary-text">${escapeHtml(item.summary)}</p>`;
  }
  if (item.model_analysis?.generated_by?.startsWith('llm:')) {
    conclusion += `<div class="rule-model-opinion"><strong>辅助意见</strong><p>${escapeHtml(item.model_analysis.explanation)}</p></div>`;
  }
  return conclusion;
}

function stageOpinionText(stage) {
  if (stage.applicable === false) return stage.opinion;
  if (stage.operator_results?.length) {
    const operators = stage.operator_results;
    const risky = operators.filter(o => ['HIGH','MEDIUM_HIGH','LOW'].includes(o.risk_level)).length;
    const pending = operators.filter(o => o.risk_level === 'UNKNOWN').length;
    const clear = operators.length - risky - pending;
    return [`共 ${operators.length} 名操作员`,risky ? `${risky} 名存在风险提示` : '',pending ? `${pending} 名待补充核验` : '',clear ? `${clear} 名未发现明显风险` : ''].filter(Boolean).join('，') + '。逐人结果见下方。';
  }
  const rows = stage.rule_results || [];
  const hits = rows.filter(r => r.status === 'HIT').length;
  const pending = new Set(rows.filter(r => ['NOT_EVALUATED','ERROR'].includes(r.status) || r.evidence?.some(e=>e.incomplete)).map(r=>r.rule_id)).size;
  if (hits) return `命中 ${hits} 项风险提示${pending ? `，另有 ${pending} 项待核验` : ''}。请核对下方规则及关联申请单。`;
  if (pending) return `有 ${pending} 项检查尚未完成，请补充资料后复核。`;
  return stage.opinion;
}

function enterpriseEvidenceHtml(e) {
  const registration=e.registration || {};
  const status=part => part.complete ? (part.hit ? '发现风险' : '已核验') : '未完成核验';
  const notice=part => !part.complete ? `<p class="incomplete-evidence-note">未完成核验：${escapeHtml(part.message || '部分资料尚未获取')}</p>` : '';
  const fieldClass=key => ['Amount','Biaodi'].includes(key) ? 'enterprise-cell-amount'
    : ['AddDate','Liandate','Publicdate'].includes(key) ? 'enterprise-cell-date'
    : ['Anno','Executeno'].includes(key) ? 'enterprise-cell-case' : 'enterprise-cell-text';
  const fieldValue=value => value == null || String(value).trim()==='' ? '未提供' : value;
  const sections=[
    ['经营异常',e.abnormal,[['AddReason','列入原因'],['AddDate','列入日期'],['DecisionOffice','作出决定机关']]],
    ['失信核查',e.dishonest,[['Anno','案号'],['Liandate','立案日期'],['Executegov','执行法院'],['Executestatus','履行情况'],['ActionRemark','失信行为'],['Amount','涉案金额（元）'],['Publicdate','发布日期'],['Executeno','执行依据文号']]],
    ['被执行人核查',e.enforcement,[['Anno','案号'],['Liandate','立案时间'],['ExecuteGov','执行法院'],['Biaodi','执行标的（元）'],['SuspectedApplicant','申请执行人']]],
  ];
  return `<div class="enterprise-evidence"><p class="enterprise-check-time">企查查核验时间：${escapeHtml(e.queried_at ? formatDate(e.queried_at) : '未执行')} · 以下为本次审核证据</p>
    <section class="enterprise-evidence-section"><div class="enterprise-section-head"><h4>公司登记状态</h4><span>${status(registration)}</span></div>
      <div class="enterprise-registration-scroll" role="region" aria-label="公司登记信息" tabindex="0"><dl class="enterprise-registration">${[['公司名称',registration.company_name],['统一社会信用代码',registration.credit_code],['登记状态',registration.status]].map(([name,value])=>`<div><dt>${name}</dt><dd>${escapeHtml(value || '未核验')}</dd></div>`).join('')}</dl></div>${notice(registration)}</section>
    ${sections.map(([title,part,fields])=>{part=part||{complete:false};const rows=part.records||[];
      return `<section class="enterprise-evidence-section"><div class="enterprise-section-head"><h4>${title}</h4><span>${status(part)}${rows.length ? ` · ${rows.length} 条` : ''}</span></div>${notice(part)}
        ${rows.length ? `<div class="enterprise-table-scroll" role="region" aria-label="${title}记录" tabindex="0"><table class="enterprise-record-table"><caption class="sr-only">${title}明细（本次审核快照）</caption><thead><tr>${fields.map(([key,label])=>`<th scope="col" class="${fieldClass(key)}">${label}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${fields.map(([key])=>`<td class="${fieldClass(key)}">${escapeHtml(fieldValue(row[key]))}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`
        : `<p class="enterprise-empty">${part.complete ? (title==='经营异常' ? '未发现尚未移出的经营异常记录' : '未发现相关记录') : '暂无已确认记录，不能据此认定无风险'}</p>`}</section>`;
    }).join('')}</div>`;
}

function ruleEvidenceHtml(item) {
  return (item.evidence || []).map(e => {
    if (e.evidence_type === 'enterprise_risk') return enterpriseEvidenceHtml(e);
    if (e.blacklist_matches) return `<section class="rule-evidence"><div class="table-scroll"><table class="associated-table"><caption class="sr-only">命中名单明细</caption><thead><tr><th>名单主体</th><th>识别号</th><th>纳入原因</th></tr></thead><tbody>${e.blacklist_matches.map(r => `<tr><td>${escapeHtml(r.subject)}</td><td>${escapeHtml(r.identifier)}</td><td>${escapeHtml(r.reason || '未填写')}</td></tr>`).join('')}</tbody></table></div></section>`;
    if (!e.related_applications) return '';
    const rows = e.related_applications;
    const key = `evidence-${++evidenceSequence}`;
    evidencePages.set(key,{rows,shown:25});
    return `<section class="rule-evidence"><div class="table-scroll"><table class="associated-table"><caption class="sr-only">关联明细（以当前审核时的快照为准）</caption><thead><tr><th>申请单 / 时间</th><th>公司 / 信用代码 / 地址</th><th>经办人 / 证件 / 电话</th><th>法人 / 证件 / 电话</th><th>操作员 / 证件 / 电话</th></tr></thead><tbody id="${key}">${relatedRowsHtml(rows.slice(0,25)) || '<tr><td colspan="5">当前主体内部角色关联，无其他申请单</td></tr>'}</tbody></table></div>${rows.length > 25 ? `<button type="button" class="evidence-more secondary-button" data-more-evidence="${key}">继续显示关联记录（25 / ${rows.length}）</button>` : ''}</section>`;
  }).join('');
}

function stageDetailHtml(stage) {
  const attention = (stage.rule_results || []).filter(isAttentionStatus);
  let content = '';
  if (stage.operator_results?.length) {
    content = stage.operator_results.map(o => `<section class="operator-result"><div class="operator-result-head"><h4>操作员${o.sequence} · ${escapeHtml(o.name || '姓名未提供')}</h4>${riskIndicator(o.risk_level,true)}</div><small>${escapeHtml(o.person_id || '证件未提供')}</small><p>${escapeHtml(stageOpinionText(o))}</p><ul class="stage-rule-items">${o.rule_results.filter(isAttentionStatus).map(renderStageRuleItem).join('')}</ul></section>`).join('');
    content += `<ul class="stage-rule-items">${attention.filter(r => !r.subject_ref).map(renderStageRuleItem).join('')}</ul>`;
  } else if (attention.length) content = `<ul class="stage-rule-items">${attention.map(renderStageRuleItem).join('')}</ul>`;
  return `<section class="audit-stage-card"><div class="stage-title-row"><h3>${escapeHtml(stage.stage_name)}</h3>${stageRiskIndicator(stage)}</div><p class="stage-opinion">${escapeHtml(stageOpinionText(stage))}</p>${content}</section>`;
}

function historyItemHtml(item, origin, selectedId) {
  const source = origin === 'BATCH' ? '批量' : '单笔';
  const attribute = origin === 'BATCH' ? 'data-batch-audit' : 'data-audit-id';
  return `<button type="button" class="application-item history-item ${selectedId === item.audit_id ? 'active' : ''}" ${attribute}="${escapeHtml(item.audit_id)}"><span class="history-item-top"><b class="item-no">${escapeHtml(item.application_no)} · ${businessTypeText(item.business_type)}</b>${riskIndicator(item.risk_level,true)}</span><strong>${escapeHtml(item.company_name || '企业名称未保存')}</strong><span><i class="history-origin">${source}审核</i> ${escapeHtml(item.application_status || '状态未提供')} · ${item.audit_count} 次</span><span>审核 ${escapeHtml(formatDate(item.created_at))}${item.human_review?.active ? '<i class="human-review-tag">已人工复核</i>' : ''}${item.human_review?.new_facts ? '<i class="history-stale">出现新事实</i>' : ''}</span></button>`;
}

function historyPagerHtml(page,total,size,kind,unit='张') {
  const pages=Math.max(1,Math.ceil(total/size));
  return `<button data-${kind}-page="${page-1}" ${page<=1 ? 'disabled' : ''}>上一页</button><span>${page} / ${pages} 页 · ${total} ${unit}</span><button data-${kind}-page="${page+1}" ${page>=pages ? 'disabled' : ''}>下一页</button>`;
}

function reviewStateNotice(reviewState) {
  if (reviewState?.new_facts) return `<div class="review-state-notice new-facts-notice"><strong>出现新事实</strong><span>${escapeHtml(reviewState.message)}</span></div>`;
  return '';
}

function bindRiskSelector(selector) {
  const select = typeof selector === 'string' ? $(selector) : selector;
  if (!select) return;
  select.addEventListener('change', () => {
    const badge = select.closest('.risk-selector');
    const levels = {'无异常':'NONE','低风险':'LOW','中风险':'MEDIUM_HIGH','高风险':'HIGH'};
    const level = levels[select.value] || select.dataset.revokeRisk || 'UNKNOWN';
    badge.classList.remove('risk-NONE','risk-LOW','risk-MEDIUM_HIGH','risk-HIGH','risk-UNKNOWN');
    badge.classList.add(`risk-${level}`, 'is-pending');
    badge.querySelector('.risk-selector-text').textContent = select.selectedOptions[0].textContent;
  });
}

function riskSelectorHtml(result, selectId, label, compact = false) {
  const safeRisk = ['HIGH','MEDIUM_HIGH','LOW','NONE','UNKNOWN'].includes(result.risk_level) ? result.risk_level : 'UNKNOWN';
  const revokeRisk = ['HIGH','MEDIUM_HIGH','LOW','NONE','UNKNOWN'].includes(result.computed_risk_level) ? result.computed_risk_level : 'UNKNOWN';
  return `<label class="risk-indicator risk-${safeRisk} risk-selector${compact ? ' compact' : ''}" title="点击更改风险等级"><i aria-hidden="true"></i><span class="risk-selector-text" aria-hidden="true">${escapeHtml(riskText(safeRisk))}</span><small class="risk-selector-pending" aria-hidden="true">未保存</small><span class="risk-selector-chevron" aria-hidden="true"></span><select${selectId ? ` id="${escapeHtml(selectId)}"` : ''} aria-label="${escapeHtml(label)}" data-revoke-risk="${revokeRisk}"><option value="" selected disabled>${escapeHtml(riskText(safeRisk))}</option><option value="无异常">无明显风险</option><option>低风险</option><option>中风险</option><option>高风险</option>${result.human_review?.active ? '<option>撤销人工结论</option>' : ''}</select></label>`;
}

function auditContentHtml(result, decisions = [], editable = false, prefix = '') {
  const hits = result.rule_results.filter(r => r.status === 'HIT').length;
  const source = result.origin === 'BATCH' ? '批量' : '单笔';
  const selectId = prefix ? `${prefix}DecisionSelect` : 'decisionSelect';
  const commentId = prefix ? `${prefix}DecisionComment` : 'decisionComment';
  const buttonId = prefix ? `${prefix}SaveDecision` : 'saveDecision';
  const decisionSelect = editable ? riskSelectorHtml(result,selectId,`${source}审核综合风险等级，选择后保存人工结论`) : riskIndicator(result.risk_level);
  const decisionHtml = editable ? `<div class="decision-box"><input id="${prefix ? `${prefix}DecisionReviewer` : 'decisionReviewer'}" class="reviewer-input" aria-label="复核人员" value="海关审核人员"/><input id="${commentId}" placeholder="填写人工审核意见（可选）"/><button id="${buttonId}" class="primary-button">保存人工结论</button></div>` : '';
  const context=result.sync_context,meta=result.application_snapshot?.sync_metadata || {};
  const syncInfo=context?.live_enabled ? `<div class="audit-sync-context"><span>审核时数据版本 ${escapeHtml(result.reference_version || '—')}</span><span>状态核对 ${escapeHtml(meta.status_checked_at?formatDate(meta.status_checked_at):'待核对')}</span><span>详情核对 ${escapeHtml(meta.detail_checked_at?formatDate(meta.detail_checked_at):'待补齐')}</span><span>历史范围 ${escapeHtml(context.history_start_date || '未配置')} 至 ${escapeHtml(context.history_end_date || '—')} · ${context.reference_coverage_complete?'已对齐':'尚有资料待核验'}</span></div>` : '';
  const manual=result.human_review;
  const overallOpinion = manual?.active
    ? `<section class="overall-opinion human-reviewed-opinion"><strong>综合辅助意见</strong><p><span class="manual-opinion-status">已人工复核</span> · ${escapeHtml(manual.decision === '无异常' ? '无明显风险' : manual.decision)} · ${escapeHtml(manual.reviewer)} · ${escapeHtml(formatDate(manual.created_at))}${manual.comment ? ` · ${escapeHtml(manual.comment)}` : ''}</p></section>`
    : `<section class="overall-opinion"><strong>综合辅助意见</strong><p>${escapeHtml(result.summary.risk_summary)}</p><small>意见来源：${escapeHtml(result.summary.generated_by?.startsWith('llm:') ? '模型分析' : '规则分析')}</small></section>`;
  return `<div class="result-head"><div><strong>${result.business_type === 'NEW' ? '三阶段辅助审核结果' : `${businessTypeText(result.business_type)}业务辅助审核结果`}</strong><div class="meta-row"><span>命中 ${hits} 项规则</span><span>${source}第 ${result.origin_sequence || 1} 次审核</span><span>${source}审核</span></div></div>${decisionSelect}</div>${syncInfo}<div class="audit-stage-list">${(result.stage_results || []).map(stageDetailHtml).join('')}</div>${overallOpinion}${decisions.length ? `<section class="decision-history"><strong>人工处理记录</strong>${decisions.map(d => `<p>${escapeHtml(formatDate(d.created_at))} · ${escapeHtml(d.reviewer)} · ${escapeHtml(d.decision)} ${escapeHtml(d.comment)}</p>`).join('')}</section>` : ''}${decisionHtml}`;
}

async function openAuditDetail(auditId, expectedOrigin = '') {
  const sequence = ++batchDetailSequence;
  const dialog = $('#auditDetailDialog');
  $('#modalAuditContent').innerHTML = '<div class="empty-list">正在读取审核详情…</div>';
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
  try {
    const data = await api(`/api/audits/${encodeURIComponent(auditId)}`);
    if (sequence !== batchDetailSequence || !dialog.open) return;
    const r = data.result;
    if (expectedOrigin && r.origin !== expectedOrigin) throw new Error('请在实时审核记录中查看该记录');
    const batch = r.origin === 'BATCH';
    if (batch) state.batchAudit = r;
    $('#modalAuditContent').innerHTML = `<div class="modal-application"><p class="eyebrow">${escapeHtml(r.application_no)}</p><h2>${escapeHtml(r.company_name || '企业名称未保存')}</h2><div class="meta-row">${[batch ? '历史批量审核' : '实时辅助审核',businessTypeText(r.business_type),r.application_status,`申请 ${formatDate(r.application_time)}`,`审核 ${formatDate(r.created_at)}`].map(value=>`<span>${escapeHtml(value)}</span>`).join('')}</div><label class="modal-version">历史版本<select id="modalAuditVersionSelect" aria-label="选择${batch ? '批量' : '单笔'}历史审核版本"></select></label></div>${reviewStateNotice(data.review_state)}${auditContentHtml(r,data.decisions || [],batch,'batch')}`;
    $('#modalAuditVersionSelect').addEventListener('change',event => openAuditDetail(event.target.value,r.origin));
    if (batch) { bindRiskSelector('#batchDecisionSelect'); $('#batchSaveDecision').addEventListener('click',saveBatchDecision); }
    $$('[data-batch-audit]').forEach(button=>button.classList.toggle('active',button.dataset.batchAudit===auditId));
    await loadAuditVersions(r,'#modalAuditVersionSelect');
  } catch (error) { if (sequence === batchDetailSequence && dialog.open) $('#modalAuditContent').textContent = error.message; }
}

function renderRuleCard(rule) {
  const draft = ruleDrafts.get(rule.id) || rule.threshold;
  const fixedDescription = {'B-C02':'该企业在黑名单中。','B-C03':'该地区在黑名单中。'}[rule.id] || '该用户在黑名单中。';
  const external=rule.executor==='enterprise_risk';
  const description = `<p class="rule-card-description">${escapeHtml(rule.fixed_risk && !external ? fixedDescription : rule.description)}</p>`;
  let parameters;
  let actions;

  if (rule.implemented && !rule.fixed_risk) {
    parameters = `<section class="rule-parameter-row tiered-rule-parameters" aria-label="${escapeHtml(rule.name)}风险阈值">
      ${[['low','低风险','LOW'],['medium','中风险','MEDIUM_HIGH'],['high','高风险','HIGH']].map(([key,label,level])=>`<label class="rule-parameter-item risk-${level}"><span><i></i>${label}</span><small>≥</small><input type="number" min="1" step="1" inputmode="numeric" data-threshold-rule="${escapeHtml(rule.id)}" data-threshold-key="${key}" aria-label="${escapeHtml(rule.name)}${label}阈值" value="${draft[key]}"/></label>`).join('')}
    </section>`;
    actions = `<div class="rule-card-actions editable-rule-actions"><div><button class="text-button" data-reset-threshold="${rule.id}">恢复默认</button><button class="secondary-button rule-save-button" data-save-threshold="${rule.id}" ${ruleSavePending.has(rule.id)?'disabled':''}>保存</button></div></div>`;
  } else if (rule.fixed_risk) {
    parameters = `<section class="rule-parameter-row fixed-rule-parameters" aria-label="${escapeHtml(rule.name)}风险等级">${riskIndicator('HIGH',true)}</section>`;
    actions = `<div class="rule-card-actions fixed-rule-actions"><small>${external ? '审核时查询企查查，任一风险命中' : '由风险名单自动判定'}</small></div>`;
  } else {
    parameters = `<section class="rule-parameter-row pending-rule-parameters"><span>规则功能待完善</span></section>`;
    actions = `<div class="rule-card-actions fixed-rule-actions"><small>当前暂不参与审核</small></div>`;
  }

  return `<article class="rule-card ${rule.enabled ? '' : 'rule-disabled'}" data-rule-card="${escapeHtml(rule.id)}">
    <div class="rule-card-head"><strong class="rule-code">${escapeHtml(rule.id)}</strong><label class="switch"><input type="checkbox" data-rule-toggle="${escapeHtml(rule.id)}" ${rule.enabled ? 'checked' : ''} ${rule.implemented ? '' : 'disabled'} aria-label="启用${escapeHtml(rule.name)}"/><span></span></label></div>
    <div class="rule-card-body"><h4>${escapeHtml(rule.name)}</h4>${description}${parameters}</div>
    ${actions}
  </article>`;
}

async function loadRules() {
  try {
    const data = await api('/api/rules'); state.rules = data.rules;
    const newRules = state.rules.filter(r => r.business_types.includes('NEW'));
    const cancelRules = state.rules.filter(r => r.business_types.includes('CANCEL'));
    const replaceRules = state.rules.filter(r => r.business_types.includes('REPLACE'));
    const changeRules = state.rules.filter(r => r.business_types.includes('CHANGE'));
    const newStages = ['AGENT','COMPANY','OPERATOR'].map((stage,i) => {
      const rules = newRules.filter(r => r.stage === stage);
      return `<section class="rule-group"><div class="rule-group-title"><h3><span class="stage-number">0${i+1}</span> ${['经办人审核','公司审核','操作员审核'][i]}</h3><span>${rules.filter(r => r.enabled).length} / ${rules.length} 项启用</span></div><div class="rule-group-grid rule-count-${rules.length}">${rules.map(renderRuleCard).join('')}</div></section>`;
    }).join('');
    const cancelPending = !cancelRules.some(r => r.implemented);
    const pendingPanel = (type,label,rules) => `<section id="rulesBusiness${type}" class="rule-business-panel" data-rule-business-panel="${type}" aria-labelledby="rulesHeading${type}" ${state.ruleBusinessType === type ? '' : 'hidden'}>
      <header class="rule-business-heading"><div><h2 id="rulesHeading${type}">${label}业务</h2><p>${label}业务审核规则尚未实现，当前不能依据规则形成审核结论。</p></div><span class="rule-business-status pending">规则待完善</span></header>
      ${rules.length ? `<div class="rule-group-grid rule-count-${rules.length}">${rules.map(rule => renderRuleCard({...rule,enabled:false,implemented:false,fixed_risk:false})).join('')}</div>` : `<div class="rules-empty-state"><div class="rules-empty-icon" aria-hidden="true">规</div><strong>暂无${label}审核规则</strong><p>规则和审核逻辑将在业务要求明确后补充。</p></div>`}
    </section>`;
    $('#rulesGrid').innerHTML = `<div class="rule-business-toolbar">
      <nav class="rule-business-switch" aria-label="业务规则分类">${[['NEW','新办业务',newRules],['REPLACE','补办业务',replaceRules],['CANCEL','注销业务',cancelRules],['CHANGE','变更业务',changeRules]].map(([type,label,rules]) => `<button type="button" class="rule-business-button ${state.ruleBusinessType === type ? 'active' : ''}" data-rules-business="${type}" aria-controls="rulesBusiness${type}" aria-pressed="${state.ruleBusinessType === type}">${label}<span>${rules.length} 项</span></button>`).join('')}</nav>
      <div class="rules-version">规则版本 ${escapeHtml(data.version)}<small>阈值保存后用于下一次审核；运行中的批次沿用创建时的规则</small></div>
    </div>
    <section id="rulesBusinessNEW" class="rule-business-panel" data-rule-business-panel="NEW" aria-labelledby="newRulesHeading" ${state.ruleBusinessType === 'NEW' ? '' : 'hidden'}>
      <header class="rule-business-heading"><div><h2 id="newRulesHeading">新办业务</h2><p>经办人审核 → 公司审核 → 操作员审核</p></div><span class="rule-business-status">${newRules.filter(r => r.enabled && r.implemented).length} / ${newRules.length} 项启用</span></header>
      ${newStages}
    </section>
    <section id="rulesBusinessCANCEL" class="rule-business-panel" data-rule-business-panel="CANCEL" aria-labelledby="cancelRulesHeading" ${state.ruleBusinessType === 'CANCEL' ? '' : 'hidden'}>
      <header class="rule-business-heading"><div><h2 id="cancelRulesHeading">注销业务</h2><p>${cancelPending ? '以下为预留规则，审核功能待完善。' : '维护注销业务适用的审核规则。'}</p></div><span class="rule-business-status ${cancelPending ? 'pending' : ''}">${cancelPending ? '功能待完善' : `${cancelRules.filter(r => r.enabled && r.implemented).length} / ${cancelRules.length} 项启用`}</span></header>
      <h3 class="sr-only">注销审核规则</h3>
      <div class="rule-group-grid rule-count-${cancelRules.length}">${cancelRules.map(renderRuleCard).join('')}</div>
    </section>
    ${pendingPanel('REPLACE','补办',replaceRules)}
    ${pendingPanel('CHANGE','变更',changeRules)}`;
    $$('[data-rules-business]').forEach(button => button.addEventListener('click', () => {
      state.ruleBusinessType = button.dataset.rulesBusiness;
      $$('[data-rules-business]').forEach(tab => {
        const active = tab.dataset.rulesBusiness === state.ruleBusinessType;
        tab.classList.toggle('active',active); tab.setAttribute('aria-pressed',String(active));
      });
      $$('[data-rule-business-panel]').forEach(panel => { panel.hidden = panel.dataset.ruleBusinessPanel !== state.ruleBusinessType; });
    }));
    $('#statRules').textContent = state.rules.filter(r => r.enabled && r.implemented).length;
    $$('[data-rule-toggle]').forEach(input => input.addEventListener('change', () => saveRule(input.dataset.ruleToggle,{enabled:input.checked})));
    $$('[data-threshold-rule]').forEach(input=>input.addEventListener('input',()=>{
      const id=input.dataset.thresholdRule;
      ruleDrafts.set(id,Object.fromEntries($$(`[data-threshold-rule="${id}"]`).map(el=>[el.dataset.thresholdKey,Number(el.value)])));
    }));
    $$('[data-reset-threshold]').forEach(button=>button.addEventListener('click',()=>{
      const id=button.dataset.resetThreshold, threshold={low:['N-C02','N-C04','N-C07','N-O06','N-O07'].includes(id)?2:3,medium:5,high:10};
      ruleDrafts.set(id,threshold);
      $$(`[data-threshold-rule="${id}"]`).forEach(input=>{input.value=threshold[input.dataset.thresholdKey];});
      toast('已填入默认值，保存阈值后生效');
    }));
    $$('[data-save-threshold]').forEach(button=>button.addEventListener('click',()=>{
      const id=button.dataset.saveThreshold;
      const threshold=Object.fromEntries($$(`[data-threshold-rule="${id}"]`).map(el=>[el.dataset.thresholdKey,Number(el.value)]));
      if(![threshold.low,threshold.medium,threshold.high].every(v=>Number.isInteger(v)&&v>0) || !(threshold.low<threshold.medium&&threshold.medium<threshold.high))return toast('请输入依次增大的三个正整数阈值');
      saveRule(id,{threshold});
    }));
  } catch (error) { toast(error.message); }
}

async function saveRule(id, changes) {
  if (ruleSavePending.has(id)) return;
  ruleSavePending.add(id);
  try { await api(`/api/rules/${encodeURIComponent(id)}`,{method:'PATCH',body:JSON.stringify(changes)}); if(changes.threshold)ruleDrafts.delete(id);toast('规则设置已保存'); }
  catch (error) { toast(error.message); }
  finally { ruleSavePending.delete(id); await loadRules(); }
}

async function renderRiskList() {
  const sequence = ++riskLoadSequence, kind = state.riskTab, meta = riskTabMeta[kind];
  const params = new URLSearchParams({query:$('#riskSearch').value.trim()});
  if ($('#riskStatus').value) params.set('enabled',$('#riskStatus').value === 'ACTIVE');
  try {
    const data = await api(`/api/risk-lists/${kind}?${params}`);
    if (sequence !== riskLoadSequence) return;
    riskRows = data.items;
    $('#riskCurrentCategory').textContent = meta.label;
    $('#riskTotalCount').textContent = data.all_count;
    $('#riskActiveCount').textContent = data.active_count;
    $('#riskGlobalToggle').checked = data.enabled;
    $('#riskGlobalState').textContent = data.enabled ? '已启用' : '已停用';
    $('#riskTemplate').href = `/api/risk-lists/${kind}/template`;
    $('#riskTableHead').innerHTML = `<tr><th>名单主体</th><th>分类</th><th>${escapeHtml(meta.identifier)}</th><th>纳入原因</th><th>启用</th><th>更新时间</th><th>操作</th></tr>`;
    $('#riskTableBody').innerHTML = data.items.length ? data.items.map(r => `<tr><td><strong>${escapeHtml(r.subject)}</strong></td><td>${escapeHtml(r.category || '—')}</td><td><code>${escapeHtml(r.identifier || '—')}</code></td><td>${escapeHtml(r.reason || '—')}</td><td><label class="switch"><input type="checkbox" data-risk-toggle="${escapeHtml(r.id)}" ${r.enabled ? 'checked' : ''} aria-label="启用${escapeHtml(r.subject)}"/><span></span></label></td><td>${escapeHtml(formatDate(r.updated_at))}</td><td><button class="text-button" data-edit-risk="${escapeHtml(r.id)}">编辑</button><button class="text-button danger-text" data-delete-risk="${escapeHtml(r.id)}">删除</button></td></tr>`).join('') : '<tr><td colspan="7" class="table-empty">当前名单为空，可添加一条记录或上传模板文件。</td></tr>';
    $$('[data-risk-tab]').forEach(b => b.classList.toggle('active',b.dataset.riskTab === kind));
    $$('[data-risk-toggle]').forEach(i => i.addEventListener('change',async () => {
      try { await api(`/api/risk-lists/${kind}/entries/${i.dataset.riskToggle}`,{method:'PATCH',body:JSON.stringify({enabled:i.checked})}); }
      catch (e) { toast(e.message); } await renderRiskList();
    }));
    $$('[data-edit-risk]').forEach(b => b.addEventListener('click',() => editRisk(riskRows.find(r => r.id === b.dataset.editRisk))));
    $$('[data-delete-risk]').forEach(b => b.addEventListener('click',async () => {
      if (!window.confirm('确定删除此名单记录？')) return;
      try { await api(`/api/risk-lists/${kind}/entries/${b.dataset.deleteRisk}`,{method:'DELETE'}); await renderRiskList(); }
      catch (e) { toast(e.message); }
    }));
  } catch (error) { toast(error.message); }
}

function editRisk(row = {}) {
  $('#riskEditorTitle').textContent = `${row.id ? '编辑' : '添加'}${riskTabMeta[state.riskTab].label}`;
  $('#riskEditId').value = row.id || '';
  $('#riskSubject').value = row.subject || ''; $('#riskCategory').value = row.category || '';
  $('#riskIdentifier').value = row.identifier || ''; $('#riskIdentifier').required = state.riskTab !== 'REGION';
  $('#riskIdentifier').placeholder = riskTabMeta[state.riskTab].identifier;
  $('#riskReason').value = row.reason || ''; $('#riskEntryEnabled').checked = row.enabled !== false;
  $('#riskEditor').showModal(); $('#riskSubject').focus();
}

async function saveRisk(event) {
  event.preventDefault();
  const id = $('#riskEditId').value;
  const payload = {subject:$('#riskSubject').value,category:$('#riskCategory').value,identifier:$('#riskIdentifier').value,reason:$('#riskReason').value,enabled:$('#riskEntryEnabled').checked};
  try {
    await api(`/api/risk-lists/${state.riskTab}${id ? `/entries/${id}` : ''}`,{method:id ? 'PATCH' : 'POST',body:JSON.stringify(payload)});
    $('#riskEditor').close(); await renderRiskList(); toast('名单已保存');
  } catch (error) { toast(error.message); }
}

async function uploadRisks(event) {
  const file = event.target.files?.[0]; if (!file) return;
  const form = new FormData(); form.append('file',file);
  $('#riskUploadButton').disabled = true;
  try { const result = await api(`/api/risk-lists/${state.riskTab}/import`,{method:'POST',body:form}); await renderRiskList(); toast(`已导入 ${result.imported} 条，重复主体已合并`); }
  catch (error) { toast(error.message); }
  finally { event.target.value = ''; $('#riskUploadButton').disabled = false; }
}

function batchFilters() {
  const payload = {business_type:$('#batchBusinessType').value,query:$('#batchQuery').value.trim(),application_status:$('#batchStatus').value};
  if ($('#batchDateFrom').value) payload.date_from = $('#batchDateFrom').value;
  if ($('#batchDateTo').value) payload.date_to = $('#batchDateTo').value;
  return payload;
}

async function loadBatchApplications() {
  const sequence = ++batchFilterSequence;
  try {
    const params = new URLSearchParams({...batchFilters(),page_size:1});
    const result = await api(`/api/applications?${params}`);
    if (sequence !== batchFilterSequence) return;
    batchFilterTotal = result.total;
    $('#batchFilterSummary').textContent = `当前筛选：${businessTypeText($('#batchBusinessType').value)} · ${$('#batchStatus').value || '全部状态'} · ${result.total} 张申请单。开始审核后将生成独立任务记录。`;
  } catch (error) { batchFilterTotal = 0; $('#batchFilterSummary').textContent = error.message; }
}

async function startBatch() {
  await loadBatchApplications();
  if (!batchFilterTotal) return toast('当前筛选没有可审核申请单');
  pendingBatch = {...batchFilters(),include_enterprise_check:false,include_llm_summary:$('#batchBusinessType').value === 'NEW'};
  $('#batchConfirmText').textContent = `即将审核 ${businessTypeText(pendingBatch.business_type)}业务 ${batchFilterTotal} 张申请单，状态为${pendingBatch.application_status || '全部状态'}。是否开始？`;
  $('#batchConfirmDialog').showModal();
}

async function confirmBatch() {
  if (!pendingBatch) return;
  const button = $('#confirmStartBatch');button.disabled = true;
  try {
    const job = await api('/api/audits/batch',{method:'POST',body:JSON.stringify(pendingBatch)});
    $('#batchConfirmDialog').close();pendingBatch = null;
    toast(`批量任务已创建，共 ${job.total} 张`);batchHistoryPage = 1;
    await loadJobs();await showJob(job.job_id);pollJob(job.job_id);
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
}

async function pollJob(jobId) {
  try {
    const data = await api(`/api/audit-jobs/${jobId}?include_audits=false`);
    await loadBatchWorkspace();
    if (['PENDING','RUNNING'].includes(data.job.status)) setTimeout(() => pollJob(jobId),1800);
    else { await loadHistory(); toast(`历史批量审核${data.job.status === 'INTERRUPTED' ? '已中断' : '已结束'}：成功 ${data.job.completed-data.job.failed} 张，失败 ${data.job.failed} 张`); }
  } catch (error) { toast(error.message); }
}

async function showJob(jobId) {
  if (batchHistoryJob !== jobId) $('#batchResultFilters').reset();
  batchHistoryJob = jobId;batchResultsPage = 1;
  renderBatchJobs();await loadBatchResults();
}

async function loadBatchWorkspace() { await loadJobs();await loadBatchResults(); }

async function loadJobs() {
  const sequence = ++batchJobsSequence;
  try {
    const data = await api(`/api/audit-jobs?limit=20&page=${batchHistoryPage}`);
    if (sequence !== batchJobsSequence) return;
    state.jobs = data.items;
    $('#batchJobCount').textContent = String(data.total);
    $('#batchJobsPager').innerHTML = historyPagerHtml(batchHistoryPage,data.total,20,'jobs','批');
    $$('[data-jobs-page]').forEach(button => button.addEventListener('click',() => {batchHistoryPage=Number(button.dataset.jobsPage);loadJobs();}));
    renderBatchJobs();
  } catch (error) { if (sequence === batchJobsSequence) { $('#batchJobs').innerHTML = `<div class="empty-list">读取批次记录失败：${escapeHtml(error.message)}</div>`;toast(error.message); } }
}

function renderBatchJobs() {
    const labels = {PENDING:'等待开始',RUNNING:'审核中',COMPLETED:'已完成',COMPLETED_WITH_ERRORS:'部分失败',INTERRUPTED:'已中断'};
    $('#batchAllJobs').classList.toggle('active',!batchHistoryJob);
    $('#batchAllJobs').setAttribute('aria-pressed',String(!batchHistoryJob));
    $('#batchJobs').innerHTML = state.jobs.length ? state.jobs.map(job => {
      const percent = job.total ? Math.min(100,Math.round(job.completed/job.total*100)) : 0;
      const filters = job.filters || {};
      const scope = [filters.application_status,filters.date_from || filters.date_to ? `${filters.date_from || '不限'} 至 ${filters.date_to || '不限'}` : '',filters.query].filter(Boolean).join(' · ');
      const active = ['PENDING','RUNNING'].includes(job.status);
      // Running batches expose live progress; finished batches keep a decorative bar only.
      const progress = active
        ? `<div class="progress job-progress job-progress-${escapeHtml(job.status)}" role="progressbar" aria-label="批次审核进度" aria-valuenow="${percent}" aria-valuemin="0" aria-valuemax="100"><b style="width:${percent}%"></b></div>`
        : `<div class="progress job-progress job-progress-${escapeHtml(job.status)}" aria-hidden="true"><b style="width:${percent}%"></b></div>`;
      const failed = job.failed ? `<span class="job-failed">${job.failed} 失败</span>` : '';
      return `<article class="job-card ${batchHistoryJob === job.job_id ? 'selected' : ''}"><button type="button" class="job-open" data-job-id="${escapeHtml(job.job_id)}" aria-pressed="${batchHistoryJob === job.job_id}"><div class="job-top"><strong>${businessTypeText(job.business_type)}业务 · ${job.total} 张</strong><span class="job-status job-status-${escapeHtml(job.status)}">${labels[job.status] || escapeHtml(job.status)}</span></div><time class="job-time">${escapeHtml(formatDate(job.created_at))}</time>${scope ? `<small class="job-scope">${escapeHtml(scope)}</small>` : ''}${progress}<div class="job-meta"><span class="job-done">${job.completed} / ${job.total} 已完成${failed}</span><span class="job-risk-count ${job.high_risk ? 'has-risk' : ''}" title="规则初判高风险">规则初判高风险 ${job.high_risk}</span></div></button>${job.errors.length ? `<details class="job-errors"><summary>失败原因（${job.errors.length}）</summary>${job.errors.map(e => `<p>${escapeHtml(e.application_no)}：${escapeHtml(e.error)}</p>`).join('')}</details>` : ''}</article>`;
    }).join('') : '<div class="empty-list">暂无历史批量审核任务。设置筛选条件后开始审核。</div>';
    $$('[data-job-id]').forEach(b => b.addEventListener('click',() => showJob(b.dataset.jobId)));
}

function batchResultFilters() {
  const params = new URLSearchParams();
  [['business_type','riskBusinessType'],['application_status','riskApplicationStatus'],['date_from','riskDateFrom'],['date_to','riskDateTo'],['reviewed_from','batchReviewedFrom'],['reviewed_to','batchReviewedTo']].forEach(([key,id]) => { if ($(`#${id}`).value) params.set(key,$(`#${id}`).value); });
  if (batchHistoryJob) params.set('job_id',batchHistoryJob);
  if ($('#batchResultQuery').value.trim()) params.set('query',$('#batchResultQuery').value.trim());
  const risk = $('#batchHistoryRisk').value;
  if (risk === 'RISK') params.set('risk_only','true');
  else if (risk==='MID_PLUS') params.set('risk_preset','MID_PLUS');
  else if (risk) params.set('risk_level',risk);
  [['manual_status','batchManualStatus'],['verification_status','batchVerification'],['finding_risk','batchFindingRisk'],['stage','batchFindingStage'],['rule_ids','batchRuleIds'],['rule_mode','batchRuleMode'],['sort','batchSort'],['conclusion_source','batchConclusionSource'],['blacklist_status','batchBlacklistStatus']].forEach(([key,id])=>{if($(`#${id}`).value)params.set(key,$(`#${id}`).value);});
  const grades=$$('[data-risk-level]:checked').map(input=>input.dataset.riskLevel);if(grades.length)params.set('risk_levels',grades.join(','));
  return params;
}

function exportBatchHistoryResults() {
  window.location.href = `/api/batch-history/export?${batchResultFilters()}`;
}

function batchResultRowHtml(item) {
  const stages = item.stage_results || [];
  const hits = new Map();
  let hasRuleDetails = false;
  stages.forEach(stage => {
    const rows = [...(stage.rule_results || []),...(stage.operator_results || []).flatMap(operator => operator.rule_results || [])];
    if (rows.length || stage.hit_rule_ids?.length) hasRuleDetails = true;
    rows.filter(rule => rule.status === 'HIT').forEach(rule => {
      const key = `${stage.stage || ''}:${rule.rule_id || rule.rule_name}`;
      if (!hits.has(key)) hits.set(key,{id:rule.rule_id || '',name:rule.rule_name || rule.rule_id || '未命名规则'});
    });
    (stage.hit_rule_ids || []).forEach(id => {
      const key = `${stage.stage || ''}:${id}`;
      if (!hits.has(key)) hits.set(key,{id,name:id});
    });
  });
  const ruleText = hits.size ? [...hits.values()].map(rule => `${rule.id && rule.id !== rule.name ? `${escapeHtml(rule.id)} ` : ''}${escapeHtml(rule.name)}`).join('；')
    : hasRuleDetails ? '未命中风险规则' : '历史记录未提供规则明细';
  const sequence = item.audit_count ?? item.origin_sequence ?? item.audit_number ?? 1;
  return `<article class="risk-result-row"><label class="batch-row-select"><input type="checkbox" data-select-batch-audit="${escapeHtml(item.audit_id)}" aria-label="选择${escapeHtml(item.application_no)}人工复核"/></label><div class="batch-result-content"><strong>${escapeHtml(item.company_name || '企业名称未保存')}</strong><div class="history-result-meta"><span class="batch-result-number">${escapeHtml(item.application_no)}</span><span>${escapeHtml(businessTypeText(item.business_type))} · ${escapeHtml(item.application_status || '状态未提供')}</span><span>申请 ${escapeHtml(formatDate(item.application_time))}</span><span>审核 ${escapeHtml(formatDate(item.created_at))}</span><span>批量审核 ${escapeHtml(sequence)} 次</span></div><p class="batch-result-rules"><span>命中规则：</span>${ruleText}</p><p class="batch-result-opinion"><span>审核意见：</span>${escapeHtml(riskText(item.risk_level))}</p></div><div>${riskIndicator(item.risk_level,true)}${item.human_review?.active ? '<span class="human-review-tag">已人工复核</span>' : ''}${item.human_review?.new_facts ? '<span class="history-stale">出现新事实</span>' : ''}${item.verification_status!=='COMPLETE' ? `<small>${item.verification_status==='HISTORY_UNKNOWN'?'历史核验情况待确认':`待核验检查 ${item.risk_counts?.pending || 0} 项`}</small>` : ''}<button type="button" class="secondary-button" data-audit-detail="${escapeHtml(item.audit_id)}">查看详情</button></div></article>`;
}

async function loadBatchResults() {
  const sequence = ++batchResultsSequence;
  $('#batchResultsList').setAttribute('aria-busy','true');
  try {
    const params = batchResultFilters();params.set('page',batchResultsPage);params.set('page_size',20);
    const data = await api(`/api/batch-history?${params}`);
    if (sequence !== batchResultsSequence) return;
    $('#batchResultsCount').textContent = data.total;
    batchVisibleRows=data.items;selectedBatchAudits.clear();updateBulkSelection();
    $('#batchResultsList').innerHTML = data.items.length ? data.items.map(batchResultRowHtml).join('') : '<div class="empty-list compact-empty">暂无符合条件的历史批量审核结果，请调整筛选条件。</div>';
    $$('[data-select-batch-audit]').forEach(input=>input.addEventListener('change',()=>{if(input.checked)selectedBatchAudits.add(input.dataset.selectBatchAudit);else selectedBatchAudits.delete(input.dataset.selectBatchAudit);updateBulkSelection();}));
    $('#batchResultsPager').innerHTML = historyPagerHtml(batchResultsPage,data.total,20,'batch-result');
    $$('[data-batch-result-page]').forEach(button => button.addEventListener('click',() => {batchResultsPage=Number(button.dataset.batchResultPage);loadBatchResults();}));
  } catch(error) {
    if (sequence !== batchResultsSequence) return;
    $('#batchResultsCount').textContent = '0';$('#batchResultsPager').innerHTML = '';
    $('#batchResultsList').innerHTML = `<div class="empty-list">读取审核历史失败：${escapeHtml(error.message)}</div>`;
    toast(error.message);
  } finally {if(sequence===batchResultsSequence)$('#batchResultsList').removeAttribute('aria-busy');}
}

function updateBulkSelection() {
  $('#bulkReviewCount').textContent=selectedBatchAudits.size;
  $('#openBulkReview').disabled=!selectedBatchAudits.size;
  $('#selectBatchPage').checked=!!batchVisibleRows.length && selectedBatchAudits.size===batchVisibleRows.length;
}

function openBulkReview() {
  const rows=batchVisibleRows.filter(r=>selectedBatchAudits.has(r.audit_id));
  if(!rows.length)return;
  $('#bulkReviewApplications').innerHTML=rows.map(r=>`<li><strong>${escapeHtml(r.application_no)}</strong> ${escapeHtml(r.company_name)}</li>`).join('');
  $('#bulkReviewDialog').showModal();
}

async function saveBulkReview() {
  const button=$('#saveBulkReview');button.disabled=true;
  try {
    const response=await api('/api/reviews/bulk',{method:'POST',body:JSON.stringify({audit_ids:[...selectedBatchAudits],decision:$('#bulkReviewDecision').value,comment:$('#bulkReviewComment').value,reviewer:$('#bulkReviewReviewer').value.trim() || '海关审核人员'})});
    $('#bulkReviewDialog').close();toast(`已保存 ${response.updated} 张申请单的人工结论`);
    await Promise.all([loadBatchResults(),loadHistory()]);
  } catch(error){toast(error.message);}finally{button.disabled=false;}
}

async function selectBatchHistory(auditId) {
  await openAuditDetail(auditId,'BATCH');
}

async function saveBatchDecision() {
  if (!state.batchAudit) return;
  if (!$('#batchDecisionSelect').value) return toast('请选择人工复核风险等级');
  const reviewed=state.batchAudit, auditId=reviewed.audit_id;
  try {
    await api(`/api/audits/${encodeURIComponent(auditId)}/decision`,{method:'POST',body:JSON.stringify({decision:$('#batchDecisionSelect').value,comment:$('#batchDecisionComment').value,reviewer:$('#batchDecisionReviewer').value.trim() || '海关审核人员'})});
    toast('人工审核结论已保存');await Promise.all([loadBatchResults(),loadHistory(),refreshAssistantReviews(reviewed)]);if(state.batchAudit?.audit_id===auditId && $('#auditDetailDialog').open)await selectBatchHistory(auditId);
  } catch(error) {toast(error.message);}
}

async function loadAuditVersions(result, selector = '#auditVersionSelect') {
  const target = $(selector);if (!target) return;
  target.dataset.currentAudit=result.audit_id;
  target.innerHTML=`<option value="${escapeHtml(result.audit_id)}">正在读取历史版本…</option>`;
  try {
    const versions = await api(`/api/audits/by-application/${encodeURIComponent(result.application_no)}?business_type=${result.business_type}&origin=${result.origin}`);
    const current=$(selector);if (!current || current.dataset.currentAudit!==result.audit_id) return;
    const source=result.origin==='BATCH'?'批量':'单笔';
    current.innerHTML = versions.items.map(r => `<option value="${escapeHtml(r.audit_id)}" ${r.audit_id===result.audit_id?'selected':''}>${source}第${r.origin_sequence}次 · ${escapeHtml(formatDate(r.created_at))} · ${riskText(r.risk_level)}</option>`).join('');
  } catch (error) { toast(error.message); }
}

function bindManagementEvents() {
  ['batchStatus','riskApplicationStatus'].forEach(id => allApplicationStatuses.forEach(v => $(`#${id}`).add(new Option(v,v))));
  document.addEventListener('click',event => {
    const close = event.target.closest('[data-close-dialog]');if (close) close.closest('dialog').close();
    const detail = event.target.closest('[data-audit-detail]');if (detail) openAuditDetail(detail.dataset.auditDetail);
    const more = event.target.closest('[data-more-evidence]');
    if (more) { const info=evidencePages.get(more.dataset.moreEvidence); if (!info) return; const end=info.shown+25; $(`#${more.dataset.moreEvidence}`).insertAdjacentHTML('beforeend',relatedRowsHtml(info.rows.slice(info.shown,end)));info.shown=Math.min(end,info.rows.length);more.textContent=`继续显示关联记录（${info.shown} / ${info.rows.length}）`;if (info.shown>=info.rows.length) more.remove(); }
  });
  $('#addRiskButton').addEventListener('click',() => editRisk());$('#riskEditorForm').addEventListener('submit',saveRisk);
  $('#riskGlobalToggle').addEventListener('change',async event => {
    try { await api(`/api/risk-lists/${state.riskTab}/settings`,{method:'PATCH',body:JSON.stringify({enabled:event.target.checked})});toast('名单整体开关已保存'); }
    catch (e) { toast(e.message); } await renderRiskList();
  });
  $('#confirmStartBatch').addEventListener('click',confirmBatch);
  $('#openBulkReview').addEventListener('click',openBulkReview);
  $('#saveBulkReview').addEventListener('click',saveBulkReview);
  $('#selectBatchPage').addEventListener('change',event=>{
    selectedBatchAudits.clear();if(event.target.checked)batchVisibleRows.forEach(r=>selectedBatchAudits.add(r.audit_id));
    $$('[data-select-batch-audit]').forEach(input=>{input.checked=selectedBatchAudits.has(input.dataset.selectBatchAudit);});updateBulkSelection();
  });
  $('#batchAllJobs').addEventListener('click',() => showJob(''));
  $('#batchResultFilters').addEventListener('submit',event => {event.preventDefault();batchResultsPage=1;loadBatchResults();});
  $('#resetBatchResults').addEventListener('click',() => {$('#batchResultFilters').reset();batchResultsPage=1;loadBatchResults();});
  $('#exportBatchHistory').addEventListener('click',exportBatchHistoryResults);
  ['batchHistoryRisk','riskBusinessType','riskApplicationStatus','riskDateFrom','riskDateTo','batchReviewedFrom','batchReviewedTo'].forEach(id => $(`#${id}`).addEventListener('change',() => {batchResultsPage=1;loadBatchResults();}));
  ['batchBusinessType','batchDateFrom','batchDateTo','batchStatus'].forEach(id => $(`#${id}`).addEventListener('change',loadBatchApplications));
  let batchQueryTimer;
  $('#batchQuery').addEventListener('input',() => {clearTimeout(batchQueryTimer);batchQueryTimer=setTimeout(loadBatchApplications,220);});
  $('#batchQuery').addEventListener('keydown',event => {if(event.key==='Enter'){event.preventDefault();clearTimeout(batchQueryTimer);loadBatchApplications();}});
}
