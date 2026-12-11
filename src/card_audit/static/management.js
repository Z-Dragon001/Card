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

/* ---- Real-time review: show only hit rules, grouped by stage, each with expandable related evidence ---- */
function ruleFactText(item) {
  const evidence = item.evidence || [];
  const counted = evidence.find(e => Number.isFinite(e.count));
  if (counted) {
    const [label,unit] = counted.company_count !== undefined ? ['关联企业','家']
      : counted.phone_count !== undefined ? ['关联号码','个']
      : counted.legal_person_count !== undefined ? ['关联法人','人'] : ['关联人员','人'];
    return `${label} <b>${counted.incomplete ? '至少 ' : ''}${counted.count}</b> ${unit} · 阈值 ≥ ${escapeHtml(counted.threshold)}`;
  }
  const blacklist = evidence.find(e => e.blacklist_matches);
  if (blacklist) return `命中名单 <b>${blacklist.blacklist_matches.length}</b> 条`;
  const enterprise = evidence.find(e => e.evidence_type === 'enterprise_risk');
  if (enterprise) {
    const total = part => (part?.records || []).length;
    return `经营异常 <b>${total(enterprise.abnormal)}</b> · 失信 <b>${total(enterprise.dishonest)}</b> · 被执行 <b>${total(enterprise.enforcement)}</b>`;
  }
  return escapeHtml(item.summary || '');
}

function hitRuleHtml(item) {
  return `<details class="hit-rule" data-rule-id="${escapeHtml(item.rule_id)}"><summary class="hit-rule-summary"><span class="hit-rule-id">${escapeHtml(item.rule_id)}</span><span class="hit-rule-name">${escapeHtml(item.rule_name)}</span>${riskIndicator(item.risk_level,true)}<span class="hit-rule-fact">${ruleFactText(item)}</span><span class="hit-rule-toggle"><span class="when-closed">查看关联详情</span><span class="when-open">收起</span><i aria-hidden="true"></i></span></summary><div class="hit-rule-body">${ruleConclusionHtml(item)}${ruleEvidenceHtml(item)}</div></details>`;
}

function hitStageGroupHtml(stage) {
  if (stage.applicable === false) return '';
  const hits = (stage.rule_results || []).filter(r => r.status === 'HIT');
  if (!hits.length) return '';
  let content = '';
  if (stage.operator_results?.length) {
    const scoped = new Set(stage.operator_results.map(o => `operator:${o.sequence}`));
    content = stage.operator_results.map(o => {
      const rows = (o.rule_results || []).filter(r => r.status === 'HIT');
      return rows.length ? `<div class="hit-subject">操作员${escapeHtml(o.sequence)} · ${escapeHtml(o.name || '姓名未提供')}<small>${escapeHtml(o.person_id || '证件未提供')}</small></div>${rows.map(hitRuleHtml).join('')}` : '';
    }).join('') + hits.filter(r => !scoped.has(r.subject_ref)).map(hitRuleHtml).join('');
  } else content = hits.map(hitRuleHtml).join('');
  return `<section class="hit-group"><h3>${escapeHtml(stage.stage_name)}<em>命中 ${hits.length} 项</em></h3>${content}</section>`;
}

function pendingChecksHtml(result) {
  const items = [];
  (result.stage_results || []).forEach(stage => {
    if (stage.applicable === false) return;
    (stage.rule_results || []).forEach(rule => {
      if (['NOT_EVALUATED','ERROR'].includes(rule.status)) items.push(`${stage.stage_name} · ${rule.rule_name}：${rule.summary}`);
    });
  });
  const unique = [...new Set(items)];
  return unique.length ? `<div class="pending-checks"><b>待核验 ${unique.length} 项</b><ul>${unique.map(t => `<li>${escapeHtml(t)}</li>`).join('')}</ul><p>未命中不等于无风险，请补充资料或启用规则后重新审核。</p></div>` : '';
}

function summarySourceInfo(summary) {
  const by = String(summary?.generated_by || 'rules');
  if (by.startsWith('llm:')) return {kind:'llm',title:'AI 摘要',badge:`模型生成 · ${by.slice(4)}`,note:''};
  if (by === 'rules:model_fallback') return {kind:'rules',title:'审核摘要',badge:'规则生成',note:'模型调用失败，已改用规则生成。'};
  if (by === 'rules:model_url_missing') return {kind:'rules',title:'审核摘要',badge:'规则生成',note:'未配置模型，使用规则生成。'};
  return {kind:'rules',title:'审核摘要',badge:'规则生成',note:''};
}

function aiSummaryHtml(result) {
  const text = result.summary?.risk_summary;
  if (!text) return '';
  const info = summarySourceInfo(result.summary);
  const tip = [info.badge, info.note].filter(Boolean).join(' · ');
  return `<div class="ai-bar ai-bar-${info.kind}" title="${escapeHtml(tip)}"><em>${info.title}</em><span>${escapeHtml(text)}</span></div>`;
}

function conclusionHtml(result) {
  const level = ['HIGH','MEDIUM_HIGH','LOW','NONE','UNKNOWN'].includes(result.risk_level) ? result.risk_level : 'UNKNOWN';
  const manual = result.human_review;
  const seen = new Map();
  (result.stage_results || []).forEach(stage => (stage.rule_results || []).filter(r => r.status === 'HIT').forEach(r => { if (!seen.has(r.rule_id)) seen.set(r.rule_id,r.rule_name); }));
  const chips = seen.size ? [...seen].map(([id,name]) => `<span class="concl-hit"><b>${escapeHtml(id)}</b>${escapeHtml(name)}</span>`).join('') : '<span class="concl-none">未命中风险规则</span>';
  const opinion = manual?.active
    ? `<p class="concl-opinion"><span class="manual-opinion-status">已人工复核</span> · ${escapeHtml(manual.decision === '无异常' ? '无明显风险' : manual.decision)} · ${escapeHtml(manual.reviewer)} · ${escapeHtml(formatDate(manual.created_at))}${manual.comment ? ` · ${escapeHtml(manual.comment)}` : ''}</p>`
    : manual?.stale
      ? `<p class="concl-opinion"><span class="manual-opinion-status stale">待重新认定</span> · ${escapeHtml(manual.message || '原人工结论不再沿用，请重新认定。')}</p>`
      : '';
  return `<section class="concl concl-${level}"><div class="concl-level"><b>${escapeHtml(riskText(level))}</b><small>${manual?.active ? '人工结论' : '规则初判'}</small></div><div class="concl-main"><h3>命中规则</h3><div class="concl-hits">${chips}</div>${opinion || (seen.size ? `<p class="concl-opinion">共命中 ${seen.size} 项规则，请展开下方规则核对关联申请单。</p>` : '')}${manual?.active ? '' : aiSummaryHtml(result)}</div></section>`;
}

function singleResultHtml(result, decisions = [], reviewState = null) {
  const hasHit = (result.stage_results || []).some(stage => stage.applicable !== false && (stage.rule_results || []).some(r => r.status === 'HIT'));
  const groups = (result.stage_results || []).map(hitStageGroupHtml).join('');
  const pending = pendingChecksHtml(result);
  const clear = !hasHit && !pending ? '<div class="no-hit-box">已执行的审核规则未命中任何风险</div>' : '';
  const history = decisions.length ? `<section class="decision-history"><strong>人工处理记录</strong>${decisions.map(d => `<p>${escapeHtml(formatDate(d.created_at))} · ${escapeHtml(d.reviewer)} · ${escapeHtml(d.decision)} ${escapeHtml(d.comment)}</p>`).join('')}</section>` : '';
  return `${reviewStateNotice(reviewState)}${syncInfoHtml(result)}${conclusionHtml(result)}${groups}${clear}${pending}${history}`;
}

function auditPendingHtml() {
  const steps = ['读取申请单信息','经办人审核','公司审核','操作员审核','AI 摘要'];
  return `<div class="audit-pending" role="status" aria-live="polite"><div class="audit-pending-head"><i class="audit-spinner" aria-hidden="true"></i><strong>正在审核，请稍候…</strong></div><ol class="audit-pending-steps">${steps.map((t,i) => `<li><span>${i+1}</span>${t}</li>`).join('')}</ol><p>审核服务将按以上顺序依次执行，企业核验和 AI 摘要耗时较长。</p></div>`;
}

function historyItemHtml(item, origin, selectedId) {
  const source = origin === 'BATCH' ? '批量' : '单笔';
  const attribute = origin === 'BATCH' ? 'data-batch-audit' : 'data-audit-id';
  return `<button type="button" class="application-item history-item ${selectedId === item.audit_id ? 'active' : ''}" ${attribute}="${escapeHtml(item.audit_id)}"><span class="history-item-top"><b class="item-no">${escapeHtml(item.application_no)} · ${businessTypeText(item.business_type)}</b>${riskIndicator(item.risk_level,true)}</span><strong>${escapeHtml(item.company_name || '企业名称未保存')}</strong><span><i class="history-origin">${source}审核</i> ${escapeHtml(item.application_status || '状态未提供')} · ${item.audit_count} 次</span><span>审核 ${escapeHtml(formatDate(item.created_at))}${item.human_review?.active ? '<i class="human-review-tag">已人工复核</i>' : ''}${item.human_review?.new_facts ? '<i class="history-stale">出现新事实</i>' : ''}${item.human_review?.stale ? '<i class="history-stale">待重新认定</i>' : ''}</span></button>`;
}

function historyPagerHtml(page,total,size,kind,unit='张') {
  const pages=Math.max(1,Math.ceil(total/size));
  return `<button data-${kind}-page="${page-1}" ${page<=1 ? 'disabled' : ''}>上一页</button><span>${page} / ${pages} 页 · ${total} ${unit}</span><button data-${kind}-page="${page+1}" ${page>=pages ? 'disabled' : ''}>下一页</button>`;
}

function reviewStateNotice(reviewState) {
  if (reviewState?.redetermine) return `<div class="review-state-notice new-facts-notice"><strong>待重新认定</strong><span>${escapeHtml(reviewState.message)}</span></div>`;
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

function syncInfoHtml(result) {
  const context=result.sync_context,meta=result.application_snapshot?.sync_metadata || {};
  return context?.live_enabled ? `<div class="audit-sync-context"><span>审核时数据版本 ${escapeHtml(result.reference_version || '—')}</span><span>状态核对 ${escapeHtml(meta.status_checked_at?formatDate(meta.status_checked_at):'待核对')}</span><span>详情核对 ${escapeHtml(meta.detail_checked_at?formatDate(meta.detail_checked_at):'待补齐')}</span><span>历史范围 ${escapeHtml(context.history_start_date || '未配置')} 至 ${escapeHtml(context.history_end_date || '—')} · ${context.reference_coverage_complete?'已对齐':'尚有资料待核验'}</span></div>` : '';
}

function auditContentHtml(result, decisions = [], editable = false, prefix = '') {
  const hits = result.rule_results.filter(r => r.status === 'HIT').length;
  const source = result.origin === 'BATCH' ? '批量' : '单笔';
  const selectId = prefix ? `${prefix}DecisionSelect` : 'decisionSelect';
  const commentId = prefix ? `${prefix}DecisionComment` : 'decisionComment';
  const buttonId = prefix ? `${prefix}SaveDecision` : 'saveDecision';
  const decisionSelect = editable ? riskSelectorHtml(result,selectId,`${source}审核综合风险等级，选择后保存人工结论`) : riskIndicator(result.risk_level);
  const decisionHtml = editable ? `<div class="decision-box"><input id="${prefix ? `${prefix}DecisionReviewer` : 'decisionReviewer'}" class="reviewer-input" aria-label="复核人员" value="海关审核人员"/><input id="${commentId}" placeholder="填写人工审核意见（可选）"/><button id="${buttonId}" class="primary-button">保存人工结论</button></div>` : '';
  const syncInfo=syncInfoHtml(result);
  const manual=result.human_review;
  const overallOpinion = manual?.active
    ? `<section class="overall-opinion human-reviewed-opinion"><strong>综合辅助意见</strong><p><span class="manual-opinion-status">已人工复核</span> · ${escapeHtml(manual.decision === '无异常' ? '无明显风险' : manual.decision)} · ${escapeHtml(manual.reviewer)} · ${escapeHtml(formatDate(manual.created_at))}${manual.comment ? ` · ${escapeHtml(manual.comment)}` : ''}</p></section>`
    : `<section class="overall-opinion"><strong>综合辅助意见</strong><p>${escapeHtml(result.summary.risk_summary)}</p><small>意见来源：${escapeHtml(result.summary.generated_by?.startsWith('llm:') ? '模型分析' : '规则分析')}</small></section>`;
  return `<div class="result-head"><div><strong>${result.business_type === 'NEW' ? '三阶段辅助审核结果' : `${businessTypeText(result.business_type)}业务辅助审核结果`}</strong><div class="meta-row"><span>命中 ${hits} 项规则</span><span>${source}第 ${result.origin_sequence || 1} 次审核</span><span>${source}审核</span></div></div>${decisionSelect}</div>${syncInfo}<div class="audit-stage-list">${(result.stage_results || []).map(stageDetailHtml).join('')}</div>${overallOpinion}${decisions.length ? `<section class="decision-history"><strong>人工处理记录</strong>${decisions.map(d => `<p>${escapeHtml(formatDate(d.created_at))} · ${escapeHtml(d.reviewer)} · ${escapeHtml(d.decision)} ${escapeHtml(d.comment)}</p>`).join('')}</section>` : ''}${decisionHtml}`;
}

function auditDialogNav(auditId) {
  const rows = batchVisibleRows || [];
  return {rows, idx: rows.findIndex(row => row.audit_id === auditId)};
}

function auditDialogHeadHtml(r, batch, nav) {
  const meta = [[batch ? '历史批量审核' : '实时辅助审核','source'],[businessTypeText(r.business_type)],[r.application_status],[`申请 ${formatDate(r.application_time)}`],[`审核 ${formatDate(r.created_at)}`]]
    .filter(([text]) => text).map(([text,cls]) => `<span${cls ? ` class="${cls}"` : ''}>${escapeHtml(text)}</span>`).join('');
  const {rows,idx} = nav;
  const tools = batch ? `<button type="button" id="auditDialogPrev" aria-label="上一条" ${idx <= 0 ? 'disabled' : ''}>‹</button>${idx >= 0 ? `<span class="audit-dialog-pos" title="本页第 ${idx + 1} 条，共 ${rows.length} 条">${idx + 1} / ${rows.length}</span>` : ''}<button type="button" id="auditDialogNext" aria-label="下一条" ${idx < 0 || idx >= rows.length - 1 ? 'disabled' : ''}>›</button>` : '';
  return `<div class="audit-dialog-head"><div><p class="eyebrow">${escapeHtml(r.application_no)}</p><h2>${escapeHtml(r.company_name || '企业名称未保存')}</h2><div class="audit-dialog-meta">${meta}<select id="modalAuditVersionSelect" aria-label="选择${batch ? '批量' : '单笔'}历史审核版本"></select></div></div><div class="audit-dialog-tools">${tools}<button type="button" class="audit-dialog-close" data-close-dialog aria-label="关闭">×</button></div></div>`;
}

function auditDialogDecisionHtml(r) {
  return `<div class="decision-bar"><label for="batchDecisionSelect">人工结论</label><select id="batchDecisionSelect" aria-label="人工复核风险等级"><option value="">请选择风险等级</option><option value="无异常">无明显风险</option><option value="低风险">低风险</option><option value="中风险">中风险</option><option value="高风险">高风险</option>${r.human_review?.active ? '<option value="撤销人工结论">撤销人工结论</option>' : ''}</select><input id="batchDecisionComment" placeholder="填写人工审核意见（可选）" aria-label="人工审核意见"/><input id="batchDecisionReviewer" class="reviewer-input" aria-label="复核人员" value="海关审核人员"/><button id="batchSaveDecision" class="secondary-button" type="button">保存</button><button id="batchSaveDecisionNext" class="primary-button" type="button">保存并查看下一条 ›</button></div>`;
}

async function openAuditDetail(auditId, expectedOrigin = '') {
  const sequence = ++batchDetailSequence;
  const dialog = $('#auditDetailDialog');
  const box = $('#modalAuditContent');
  box.innerHTML = '<div class="empty-list">正在读取审核详情…</div>';
  if (!dialog.open) dialog.showModal();
  try {
    const data = await api(`/api/audits/${encodeURIComponent(auditId)}`);
    if (sequence !== batchDetailSequence || !dialog.open) return;
    const r = data.result;
    if (expectedOrigin && r.origin !== expectedOrigin) throw new Error('请在实时审核记录中查看该记录');
    const batch = r.origin === 'BATCH';
    if (batch) state.batchAudit = r;
    const nav = auditDialogNav(auditId);
    box.innerHTML = `${auditDialogHeadHtml(r,batch,nav)}<div class="audit-dialog-body">${singleResultHtml(r,data.decisions || [],data.review_state)}</div>${batch ? auditDialogDecisionHtml(r) : ''}`;
    $('#modalAuditVersionSelect').addEventListener('change',event => openAuditDetail(event.target.value,r.origin));
    if (batch) {
      const go = index => { const row = nav.rows[index]; if (row) selectBatchHistory(row.audit_id); };
      $('#auditDialogPrev').addEventListener('click',() => go(nav.idx - 1));
      $('#auditDialogNext').addEventListener('click',() => go(nav.idx + 1));
      $('#batchSaveDecision').addEventListener('click',() => saveBatchDecision(false));
      $('#batchSaveDecisionNext').addEventListener('click',() => saveBatchDecision(true));
    }
    $$('[data-batch-audit]').forEach(button=>button.classList.toggle('active',button.dataset.batchAudit===auditId));
    await loadAuditVersions(r,'#modalAuditVersionSelect');
  } catch (error) { if (sequence === batchDetailSequence && dialog.open) box.textContent = error.message; }
}

const ruleThresholdUnits = {'N-A01':'个','N-A02':'人','N-A03':'家','N-C01':'家','N-C02':'家','N-C04':'家','N-C05':'个','N-C06':'人','N-C07':'家','N-O01':'家','N-O04':'个','N-O05':'人','N-O06':'家','N-O07':'家'};
const ruleThresholdKeys = ['low','medium','high'];

function ruleThresholdProblem(values) {
  const list = ruleThresholdKeys.map(key => Number(values[key]));
  if (!list.every(v => Number.isInteger(v) && v > 0)) return '请输入正整数';
  if (!(list[0] < list[1] && list[1] < list[2])) return '须满足 低 < 中 < 高';
  return '';
}

function ruleThresholdDirty(rule, draft) {
  return ruleThresholdKeys.some(key => Number(draft?.[key]) !== Number(rule.threshold?.[key]));
}

function ruleCardStatus(rule, draft) {
  const dirty = ruleThresholdDirty(rule, draft);
  const problem = dirty ? ruleThresholdProblem(draft) : '';
  return {dirty, problem, text: problem || (dirty ? '未保存' : ''), cls: problem ? 'err' : dirty ? 'dirty' : ''};
}

function renderRuleCard(rule) {
  const draft = ruleDrafts.get(rule.id) || rule.threshold;
  const fixedDescription = {'B-C02':'该企业在黑名单中。','B-C03':'该地区在黑名单中。'}[rule.id] || '该用户在黑名单中。';
  const external=rule.executor==='enterprise_risk';
  const description = `<p class="rule-card-description" title="${escapeHtml(rule.fixed_risk && !external ? fixedDescription : rule.description)}">${escapeHtml(rule.fixed_risk && !external ? fixedDescription : rule.description)}</p>`;
  let parameters;
  let actions;

  if (rule.implemented && !rule.fixed_risk) {
    const unit = ruleThresholdUnits[rule.id] || '次';
    const status = ruleCardStatus(rule, draft);
    parameters = `<section class="rule-parameter-row tiered-rule-parameters ${status.problem ? 'rule-invalid' : ''}" aria-label="${escapeHtml(rule.name)}风险阈值">
      ${[['low','低风险','LOW'],['medium','中风险','MEDIUM_HIGH'],['high','高风险','HIGH']].map(([key,label,level])=>`<label class="rule-parameter-item risk-${level}"><span><i></i>${label}</span><div class="rule-parameter-value"><small>≥</small><input type="number" min="1" step="1" inputmode="numeric" data-threshold-rule="${escapeHtml(rule.id)}" data-threshold-key="${key}" aria-label="${escapeHtml(rule.name)}${label}阈值" value="${escapeHtml(draft[key])}"/><em>${unit}</em></div></label>`).join('')}
    </section>`;
    actions = `<div class="rule-card-actions editable-rule-actions"><span class="rule-save-state ${status.cls}" data-rule-state="${escapeHtml(rule.id)}">${escapeHtml(status.text)}</span><div><button class="text-button" data-reset-threshold="${escapeHtml(rule.id)}">恢复默认</button><button class="primary-button rule-save-button" data-save-threshold="${escapeHtml(rule.id)}" ${status.dirty ? '' : 'hidden'} ${status.problem || ruleSavePending.has(rule.id) ? 'disabled' : ''}>保存</button></div></div>`;
  } else if (rule.fixed_risk) {
    parameters = `<section class="rule-parameter-row fixed-rule-parameters" aria-label="${escapeHtml(rule.name)}风险等级"><b class="rule-fixed-pill">固定高风险</b><span>${external ? '审核时查询企查查，任一风险命中' : '由风险名单自动判定'}</span></section>`;
    actions = `<div class="rule-card-actions fixed-rule-actions"></div>`;
  } else {
    parameters = `<section class="rule-parameter-row pending-rule-parameters"><b class="rule-fixed-pill pending">待完善</b><span>当前暂不参与审核</span></section>`;
    actions = `<div class="rule-card-actions fixed-rule-actions"></div>`;
  }

  return `<article class="rule-card ${rule.enabled ? '' : 'rule-disabled'}" data-rule-card="${escapeHtml(rule.id)}">
    <div class="rule-card-head"><strong class="rule-code">${escapeHtml(rule.id)}</strong><h4 title="${escapeHtml(rule.name)}">${escapeHtml(rule.name)}</h4><label class="switch"><input type="checkbox" data-rule-toggle="${escapeHtml(rule.id)}" ${rule.enabled ? 'checked' : ''} ${rule.implemented ? '' : 'disabled'} aria-label="启用${escapeHtml(rule.name)}"/><span></span></label></div>
    <div class="rule-card-body">${description}${parameters}</div>
    ${actions}
  </article>`;
}

function updateRuleCardState(id) {
  const card = document.querySelector(`[data-rule-card="${id}"]`);
  const rule = state.rules.find(r => r.id === id);
  if (!card || !rule) return;
  const draft = Object.fromEntries($$(`[data-threshold-rule="${id}"]`).map(el => [el.dataset.thresholdKey,el.value]));
  const status = ruleCardStatus(rule,draft);
  const label = card.querySelector('[data-rule-state]');
  if (label) { label.textContent = status.text; label.className = `rule-save-state ${status.cls}`; }
  const save = card.querySelector('[data-save-threshold]');
  if (save) { save.hidden = !status.dirty; save.disabled = Boolean(status.problem) || ruleSavePending.has(id); }
  card.querySelector('.rule-parameter-row')?.classList.toggle('rule-invalid',Boolean(status.problem));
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
      updateRuleCardState(id);
    }));
    $$('[data-reset-threshold]').forEach(button=>button.addEventListener('click',()=>{
      const id=button.dataset.resetThreshold, threshold={low:['N-C02','N-C04','N-C07','N-O06','N-O07'].includes(id)?2:3,medium:5,high:10};
      ruleDrafts.set(id,threshold);
      $$(`[data-threshold-rule="${id}"]`).forEach(input=>{input.value=threshold[input.dataset.thresholdKey];});
      updateRuleCardState(id);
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

const riskKinds = ['USER','REGION','COMPANY'];

function riskRowHtml(r) {
  return `<tr class="${r.enabled ? '' : 'risk-row-off'}"><td class="risk-cell-subject"><strong>${escapeHtml(r.subject)}</strong></td><td class="risk-cell-category">${r.category ? `<span class="risk-category">${escapeHtml(r.category)}</span>` : '<span class="risk-muted">—</span>'}</td><td class="risk-cell-id"><span class="risk-id">${escapeHtml(r.identifier || '—')}</span></td><td class="risk-cell-reason"><div class="risk-reason" title="${escapeHtml(r.reason || '')}">${escapeHtml(r.reason || '—')}</div></td><td><label class="switch"><input type="checkbox" data-risk-toggle="${escapeHtml(r.id)}" ${r.enabled ? 'checked' : ''} aria-label="启用${escapeHtml(r.subject)}"/><span></span></label></td><td class="risk-time" title="${escapeHtml(formatDate(r.updated_at))}">${escapeHtml(shortDateTime(r.updated_at))}</td><td><div class="risk-actions"><button type="button" data-edit-risk="${escapeHtml(r.id)}">编辑</button><button type="button" class="risk-delete" data-delete-risk="${escapeHtml(r.id)}">删除</button></div></td></tr>`;
}

function riskTableHtml(data, meta) {
  if (!data.all_count) {
    return `<div class="risk-empty"><h3>${escapeHtml(meta.label)}还是空的</h3><p>可以逐条添加，也可以下载模板填好后一次性上传。</p><div class="risk-empty-actions"><button type="button" class="secondary-button" data-risk-action="upload">上传名单文件</button><button type="button" class="primary-button" data-risk-action="add">＋ 添加一条</button></div></div>`;
  }
  if (!data.items.length) return '<div class="risk-empty"><h3>没有符合条件的记录</h3><p>换个关键词或筛选条件试试。</p></div>';
  return `<table class="risk-table"><thead><tr><th>名单主体</th><th>分类</th><th>${escapeHtml(meta.identifier)}</th><th>纳入原因</th><th>启用</th><th>更新时间</th><th>操作</th></tr></thead><tbody>${data.items.map(riskRowHtml).join('')}</tbody></table>`;
}

async function loadRiskCounts(skipKind) {
  await Promise.all(riskKinds.filter(k => k !== skipKind).map(async kind => {
    try { const data = await api(`/api/risk-lists/${kind}`); $(`#riskCount${kind}`).textContent = data.all_count; }
    catch { /* counts are a convenience; the active list reports its own errors */ }
  }));
}

async function renderRiskList() {
  const sequence = ++riskLoadSequence, kind = state.riskTab, meta = riskTabMeta[kind];
  const params = new URLSearchParams({query:$('#riskSearch').value.trim()});
  if (state.riskStatus) params.set('enabled',state.riskStatus === 'ACTIVE');
  try {
    const data = await api(`/api/risk-lists/${kind}?${params}`);
    if (sequence !== riskLoadSequence) return;
    riskRows = data.items;
    $(`#riskCount${kind}`).textContent = data.all_count;
    $('#riskStat').innerHTML = `共 <b>${data.all_count}</b> 条 · 启用 <b>${data.active_count}</b> 条`;
    $('#riskGlobalToggle').checked = data.enabled;
    $('#riskGlobalState').textContent = data.enabled ? '名单已启用' : '名单已停用';
    $('#riskOffNote').hidden = data.enabled;
    $('#riskTemplate').href = `/api/risk-lists/${kind}/template`;
    $('#riskTemplateFoot').href = `/api/risk-lists/${kind}/template`;
    $('#riskTableWrap').innerHTML = riskTableHtml(data,meta);
    $$('[data-risk-tab]').forEach(b => { const active = b.dataset.riskTab === kind; b.classList.toggle('active',active); b.setAttribute('aria-pressed',String(active)); });
    $$('[data-risk-status]').forEach(b => { const active = b.dataset.riskStatus === state.riskStatus; b.classList.toggle('active',active); b.setAttribute('aria-pressed',String(active)); });
    loadRiskCounts(kind);
  } catch (error) { toast(error.message); }
}

function editRisk(row = {}) {
  const meta = riskTabMeta[state.riskTab];
  $('#riskEditorTitle').textContent = `${row.id ? '编辑' : '添加'}${meta.label}`;
  $('#riskEditId').value = row.id || '';
  $('#riskSubject').value = row.subject || ''; $('#riskCategory').value = row.category || '';
  $('#riskIdentifier').value = row.identifier || '';
  $('#riskIdentifier').placeholder = meta.identifier;
  $('#riskIdentifierLabel').innerHTML = `${escapeHtml(meta.identifier)}${state.riskTab === 'REGION' ? '' : '<b class="risk-required">*</b>'}`;
  $('#riskReason').value = row.reason || ''; $('#riskEntryEnabled').checked = row.enabled !== false;
  $('#riskEditorError').textContent = '';
  $('#riskEditor').showModal(); $('#riskSubject').focus();
}

async function saveRisk(event) {
  event.preventDefault();
  const id = $('#riskEditId').value, meta = riskTabMeta[state.riskTab];
  const payload = {subject:$('#riskSubject').value.trim(),category:$('#riskCategory').value.trim(),identifier:$('#riskIdentifier').value.trim(),reason:$('#riskReason').value.trim(),enabled:$('#riskEntryEnabled').checked};
  const fail = message => { $('#riskEditorError').textContent = message; };
  if (!payload.subject) return fail('请填写名单主体');
  if (state.riskTab !== 'REGION' && !payload.identifier) return fail(`请填写${meta.identifier}`);
  try {
    await api(`/api/risk-lists/${state.riskTab}${id ? `/entries/${id}` : ''}`,{method:id ? 'PATCH' : 'POST',body:JSON.stringify(payload)});
    $('#riskEditor').close(); await renderRiskList(); toast('名单已保存');
  } catch (error) { fail(error.message); }
}

let riskDeleteTarget = null;

function askDeleteRisk(id) {
  const row = riskRows.find(r => r.id === id);
  if (!row) return;
  riskDeleteTarget = row;
  $('#riskDeleteMessage').textContent = `确定删除「${row.subject}」吗？删除后该记录将不再参与审核。`;
  $('#riskDeleteDialog').showModal();
}

async function confirmDeleteRisk() {
  if (!riskDeleteTarget) return;
  const id = riskDeleteTarget.id, button = $('#riskDeleteConfirm');
  button.disabled = true;
  try {
    await api(`/api/risk-lists/${state.riskTab}/entries/${id}`,{method:'DELETE'});
    $('#riskDeleteDialog').close(); riskDeleteTarget = null; toast('已删除'); await renderRiskList();
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
}

async function toggleRiskEntry(id, enabled) {
  try { await api(`/api/risk-lists/${state.riskTab}/entries/${id}`,{method:'PATCH',body:JSON.stringify({enabled})}); }
  catch (error) { toast(error.message); }
  await renderRiskList();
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

const BATCH_CALLS_PER_COMPANY = 4;

function batchConfirmSummary() {
  const enterprise = $('#batchEnterpriseCheck');
  const available = pendingBatch?.business_type === 'NEW';     // the enterprise rule only exists for 新办
  enterprise.disabled = !available;
  if (!available) enterprise.checked = false;
  const on = enterprise.checked;
  $('#batchEnterpriseOption').classList.toggle('on',on);
  $('#batchEnterpriseOption').classList.toggle('disabled',!available);
  $('#batchEnterpriseHint').textContent = available ? `登记状态、经营异常、失信、被执行，每张申请单约 ${BATCH_CALLS_PER_COMPANY} 次调用。` : '企业核验只适用于新办业务。';
  $('#batchCostCalls').innerHTML = `${(batchFilterTotal * BATCH_CALLS_PER_COMPANY).toLocaleString()}<i>次</i>`;
  $('#batchCostApps').innerHTML = `${batchFilterTotal.toLocaleString()}<i>张</i>`;
  $('#batchCostPer').innerHTML = `${BATCH_CALLS_PER_COMPANY}<i>次</i>`;
  $('#batchEnterpriseCost').hidden = !on;
  $('#batchEnterpriseTip').hidden = !on;
  $('#batchEnterpriseOff').hidden = on || !available;
}

async function startBatch() {
  await loadBatchApplications();
  if (!batchFilterTotal) return toast('当前筛选没有可审核申请单');
  pendingBatch = {...batchFilters(),include_enterprise_check:true,include_llm_summary:$('#batchBusinessType').value === 'NEW'};
  $('#batchConfirmCount').textContent = batchFilterTotal.toLocaleString();
  $('#batchConfirmChips').innerHTML = [`${businessTypeText(pendingBatch.business_type)}业务`,pendingBatch.application_status || '全部状态',
    ...(pendingBatch.date_from || pendingBatch.date_to ? [`${pendingBatch.date_from || '不限'} 至 ${pendingBatch.date_to || '不限'}`] : []),
    ...(pendingBatch.query ? [`关键词：${pendingBatch.query}`] : [])].map(t => `<span>${escapeHtml(t)}</span>`).join('');
  $('#batchEnterpriseCheck').checked = true;
  batchConfirmSummary();
  $('#batchConfirmDialog').showModal();
}

async function confirmBatch() {
  if (!pendingBatch) return;
  const button = $('#confirmStartBatch');button.disabled = true;
  try {
    pendingBatch.include_enterprise_check = $('#batchEnterpriseCheck').checked && !$('#batchEnterpriseCheck').disabled;
    const job = await api('/api/audits/batch',{method:'POST',body:JSON.stringify(pendingBatch)});
    $('#batchConfirmDialog').close();pendingBatch = null;
    toast(`批量任务已创建，共 ${job.total} 张`);batchHistoryPage = 1;
    await loadJobs();await showJob(job.job_id);pollJob(job.job_id);
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
}

const BATCH_PAUSE_REASONS = {quota:'企查查余额或调用次数不足',not_purchased:'企查查接口未购买或套餐已失效',permission:'企查查密钥无效或没有访问权限',rate_limited:'企查查请求过于频繁，被限流',not_configured:'企查查 Key 或 SecretKey 未配置'};

async function pollJob(jobId) {
  try {
    const data = await api(`/api/audit-jobs/${jobId}?include_audits=false`);
    await loadBatchWorkspace();
    if (['PENDING','RUNNING'].includes(data.job.status)) setTimeout(() => pollJob(jobId),1800);
    else if (data.job.status === 'PAUSED_ACCOUNT') { await loadHistory(); toast(`批量审核已暂停：${BATCH_PAUSE_REASONS[data.job.pause_reason] || '企查查账户异常'}。已完成 ${data.job.completed} 张，剩余 ${batchLeft(data.job)} 张，处理好后点「继续」。`); }
    else { await loadHistory(); toast(`历史批量审核${data.job.status === 'INTERRUPTED' ? '已中断' : '已结束'}：成功 ${data.job.completed-data.job.failed} 张，失败 ${data.job.failed} 张`); }
  } catch (error) { toast(error.message); }
}

function batchLeft(job) { return (job.pending_nos || []).length + (job.unverified_nos || []).length; }

async function resumeBatch(jobId) {
  try {
    const job = await api(`/api/audit-jobs/${encodeURIComponent(jobId)}/resume`,{method:'POST'});
    toast(`继续审核剩余 ${batchLeft(job)} 张`);
    await loadJobs();pollJob(jobId);
  } catch (error) { toast(error.message);await loadJobs(); }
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
    const labels = {PENDING:'等待开始',RUNNING:'审核中',COMPLETED:'已完成',COMPLETED_WITH_ERRORS:'部分失败',INTERRUPTED:'已中断',PAUSED_ACCOUNT:'已暂停'};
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
      const left = batchLeft(job);
      const resumable = ['PAUSED_ACCOUNT','INTERRUPTED'].includes(job.status) && left > 0;
      const pauseNote = job.status === 'PAUSED_ACCOUNT' ? `<p class="job-pause"><b>${escapeHtml(BATCH_PAUSE_REASONS[job.pause_reason] || job.pause_message || '企查查账户异常')}</b>已完成的审核结果已保存，剩余 ${left} 张未完成。</p>`
        : job.status === 'INTERRUPTED' && left ? `<p class="job-pause"><b>服务重启时任务中断</b>剩余 ${left} 张未审核，可以继续。</p>` : '';
      const resume = resumable ? `<div class="job-resume"><button type="button" class="primary-button" data-resume-job="${escapeHtml(job.job_id)}">继续审核剩余 ${left} 张</button>${job.status === 'PAUSED_ACCOUNT' ? '<small>请先确认企查查已充值再继续；已审核完成的申请单不会重复调用。</small>' : ''}</div>` : '';
      return `<article class="job-card ${batchHistoryJob === job.job_id ? 'selected' : ''}"><button type="button" class="job-open" data-job-id="${escapeHtml(job.job_id)}" aria-pressed="${batchHistoryJob === job.job_id}"><div class="job-top"><strong>${businessTypeText(job.business_type)}业务 · ${job.total} 张</strong><span class="job-status job-status-${escapeHtml(job.status)}">${labels[job.status] || escapeHtml(job.status)}</span></div><time class="job-time">${escapeHtml(formatDate(job.created_at))}</time>${scope ? `<small class="job-scope">${escapeHtml(scope)}</small>` : ''}${progress}<div class="job-meta"><span class="job-done">${job.completed} / ${job.total} 已完成${failed}</span><span class="job-risk-count ${job.high_risk ? 'has-risk' : ''}" title="规则初判高风险">高风险 ${job.high_risk}</span></div></button>${pauseNote}${resume}${job.errors.length ? `<details class="job-errors"><summary>失败原因（${job.errors.length}）</summary>${job.errors.map(e => `<p>${escapeHtml(e.application_no)}：${escapeHtml(e.error)}</p>`).join('')}</details>` : ''}</article>`;
    }).join('') : '<div class="empty-list">暂无历史批量审核任务。设置筛选条件后开始审核。</div>';
    $$('[data-job-id]').forEach(b => b.addEventListener('click',() => showJob(b.dataset.jobId)));
    $$('[data-resume-job]').forEach(b => b.addEventListener('click',() => { b.disabled = true; resumeBatch(b.dataset.resumeJob); }));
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

function shortDateTime(value) {
  const d = value ? new Date(value) : null;
  if (!d || Number.isNaN(d.getTime())) return '—';
  const two = n => String(n).padStart(2,'0');
  return `${two(d.getMonth()+1)}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}`;
}

function batchResultStatus(item) {
  if (item.human_review?.stale) return {cls:'warn',text:'待重新认定'};
  if (item.human_review?.new_facts) return {cls:'warn',text:'出现新事实'};
  if (item.human_review?.active) return {cls:'info',text:'已人工复核'};
  if (item.risk_level === 'HIGH' || item.risk_level === 'MEDIUM_HIGH') return {cls:'warn',text:'待人工复核'};
  if (item.risk_level === 'UNKNOWN' || item.verification_status !== 'COMPLETE') return {cls:'muted',text:'待核验'};
  return {cls:'ok',text:'审核通过'};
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
  const hitList = [...hits.values()];
  const ruleLabel = rule => `${rule.id && rule.id !== rule.name ? `${escapeHtml(rule.id)} ` : ''}${escapeHtml(rule.name)}`;
  let ruleCell;
  if (hitList.length) {
    const [first,...rest] = hitList;
    const title = hitList.map(rule => `${rule.id && rule.id !== rule.name ? `${rule.id} ` : ''}${rule.name}`).join('；');
    ruleCell = `<span class="rule-hits" title="${escapeHtml(title)}"><span class="rule-chip">${first.id && first.id !== first.name ? `<b>${escapeHtml(first.id)}</b>` : ''}<em>${escapeHtml(first.name)}</em></span>${rest.length ? `<span class="rule-more">+${rest.length}</span>` : ''}<span class="sr-only">${hitList.map(ruleLabel).join('；')}</span></span>`;
  } else ruleCell = `<span class="rule-empty">${hasRuleDetails ? '—' : '历史记录未提供规则明细'}</span>`;
  const status = batchResultStatus(item);
  const pending = item.verification_status !== 'COMPLETE' ? `<small class="batch-cell-note">${item.verification_status==='HISTORY_UNKNOWN'?'历史核验情况待确认':`待核验检查 ${item.risk_counts?.pending || 0} 项`}</small>` : '';
  const auditId = escapeHtml(item.audit_id);
  return `<tr class="batch-row-item" data-batch-row="${auditId}"><td class="col-select"><input type="checkbox" data-select-batch-audit="${auditId}" aria-label="选择${escapeHtml(item.application_no)}人工复核"/></td><td class="col-no"><span class="batch-result-number">${escapeHtml(item.application_no)}</span></td><td class="col-company"><strong title="${escapeHtml(item.company_name || '')}">${escapeHtml(item.company_name || '企业名称未保存')}</strong></td><td class="col-risk" title="审核意见：${escapeHtml(riskText(item.risk_level))}">${riskIndicator(item.risk_level,true)}</td><td class="col-rules">${ruleCell}</td><td class="col-status"><span class="batch-status batch-status-${status.cls}"><i aria-hidden="true"></i>${status.text}</span>${item.human_review?.active && item.human_review?.new_facts ? '<small class="batch-cell-note">已复核</small>' : ''}${pending}</td><td class="col-time" title="${escapeHtml(formatDate(item.created_at))}">${escapeHtml(shortDateTime(item.created_at))}</td><td class="col-action"><button type="button" class="link-button" data-audit-detail="${auditId}">查看详情</button></td></tr>`;
}

function numberPagerHtml(page,total,size,kind) {
  const pages=Math.max(1,Math.ceil(total/size));
  const set=new Set([1,pages,page-1,page,page+1]);
  if (page<=3) [2,3].forEach(n=>set.add(n));
  if (page>=pages-2) [pages-1,pages-2].forEach(n=>set.add(n));
  const nums=[...set].filter(n=>n>=1&&n<=pages).sort((x,y)=>x-y);
  let html=`<button type="button" data-${kind}-page="${page-1}" aria-label="上一页" ${page<=1?'disabled':''}>‹</button>`,last=0;
  nums.forEach(n=>{
    if(n-last>1) html+='<span class="pager-gap">…</span>';
    html+=`<button type="button" data-${kind}-page="${n}" ${n===page?'class="active" aria-current="page"':''}>${n}</button>`;last=n;
  });
  return html+`<button type="button" data-${kind}-page="${page+1}" aria-label="下一页" ${page>=pages?'disabled':''}>›</button>`;
}

async function loadBatchResults() {
  const sequence = ++batchResultsSequence;
  $('#batchResultsList').setAttribute('aria-busy','true');
  try {
    const params = batchResultFilters();params.set('page',batchResultsPage);params.set('page_size',20);
    const data = await api(`/api/batch-history?${params}`);
    if (sequence !== batchResultsSequence) return;
    $('#batchResultsCount').textContent = data.total;$('#batchResultsTotal').textContent = data.total;
    batchVisibleRows=data.items;selectedBatchAudits.clear();updateBulkSelection();
    $('#batchResultsList').innerHTML = data.items.length ? data.items.map(batchResultRowHtml).join('') : '<tr class="batch-empty-row"><td colspan="8"><div class="empty-list compact-empty">暂无符合条件的历史批量审核结果，请调整筛选条件。</div></td></tr>';
    $$('[data-select-batch-audit]').forEach(input=>input.addEventListener('change',()=>{if(input.checked)selectedBatchAudits.add(input.dataset.selectBatchAudit);else selectedBatchAudits.delete(input.dataset.selectBatchAudit);updateBulkSelection();}));
    $('#batchResultsPager').innerHTML = numberPagerHtml(batchResultsPage,data.total,20,'batch-result');
    $$('[data-batch-result-page]').forEach(button => button.addEventListener('click',() => {batchResultsPage=Number(button.dataset.batchResultPage);loadBatchResults();}));
  } catch(error) {
    if (sequence !== batchResultsSequence) return;
    $('#batchResultsCount').textContent = '0';$('#batchResultsTotal').textContent = '0';$('#batchResultsPager').innerHTML = '';
    $('#batchResultsList').innerHTML = `<tr class="batch-empty-row"><td colspan="8"><div class="empty-list">读取审核历史失败：${escapeHtml(error.message)}</div></td></tr>`;
    toast(error.message);
  } finally {if(sequence===batchResultsSequence)$('#batchResultsList').removeAttribute('aria-busy');}
}

function updateBulkSelection() {
  $('#bulkReviewCount').textContent=selectedBatchAudits.size;
  $('#bulkSelectedText').textContent=selectedBatchAudits.size;
  $('#openBulkReview').disabled=!selectedBatchAudits.size;
  $$('[data-batch-row]').forEach(row=>row.classList.toggle('selected',selectedBatchAudits.has(row.dataset.batchRow)));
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

async function saveBatchDecision(goNext = false) {
  if (!state.batchAudit) return;
  if (!$('#batchDecisionSelect').value) return toast('请选择人工复核风险等级');
  const reviewed=state.batchAudit, auditId=reviewed.audit_id;
  const {rows,idx}=auditDialogNav(auditId);
  const nextId = goNext === true && idx >= 0 ? (rows[idx + 1]?.audit_id || '') : '';
  try {
    await api(`/api/audits/${encodeURIComponent(auditId)}/decision`,{method:'POST',body:JSON.stringify({decision:$('#batchDecisionSelect').value,comment:$('#batchDecisionComment').value,reviewer:$('#batchDecisionReviewer').value.trim() || '海关审核人员'})});
    toast('人工审核结论已保存');
    await Promise.all([loadBatchResults(),loadHistory(),refreshAssistantReviews(reviewed)]);
    if (!$('#auditDetailDialog').open) return;
    if (nextId) return await selectBatchHistory(nextId);
    if (goNext === true) toast('本页已无更多记录');
    if (state.batchAudit?.audit_id===auditId) await selectBatchHistory(auditId);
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
    current.innerHTML = versions.items.map(r => `<option value="${escapeHtml(r.audit_id)}" ${r.audit_id===result.audit_id?'selected':''}>${source}第${r.origin_sequence}次 · ${escapeHtml(shortDateTime(r.created_at))} · ${riskText(r.risk_level)}</option>`).join('');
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
  $('#riskTableWrap').addEventListener('change',event => {
    const toggle = event.target.closest('[data-risk-toggle]'); if (toggle) toggleRiskEntry(toggle.dataset.riskToggle,toggle.checked);
  });
  $('#riskTableWrap').addEventListener('click',event => {
    const edit = event.target.closest('[data-edit-risk]'); if (edit) return editRisk(riskRows.find(r => r.id === edit.dataset.editRisk));
    const del = event.target.closest('[data-delete-risk]'); if (del) return askDeleteRisk(del.dataset.deleteRisk);
    const action = event.target.closest('[data-risk-action]');
    if (action) { if (action.dataset.riskAction === 'add') editRisk(); else $('#riskUploadInput').click(); }
  });
  $('#riskDeleteConfirm').addEventListener('click',confirmDeleteRisk);
  $('#riskGlobalToggle').addEventListener('change',async event => {
    try { await api(`/api/risk-lists/${state.riskTab}/settings`,{method:'PATCH',body:JSON.stringify({enabled:event.target.checked})});toast('名单整体开关已保存'); }
    catch (e) { toast(e.message); } await renderRiskList();
  });
  $('#confirmStartBatch').addEventListener('click',confirmBatch);
  $('#batchEnterpriseCheck').addEventListener('change',batchConfirmSummary);
  document.addEventListener('keydown',event => {
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && $('#auditDetailDialog')?.open && $('#batchSaveDecisionNext')) {
      event.preventDefault();saveBatchDecision(true);
    }
  });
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
  $('#toggleBatchAdvanced').addEventListener('click',event => {
    const panel=$('#batchAdvancedFilters'),open=panel.hidden;panel.hidden=!open;
    event.currentTarget.setAttribute('aria-expanded',String(open));event.currentTarget.textContent=open?'收起筛选 ‹':'高级筛选 ›';
  });
  ['batchHistoryRisk','riskBusinessType','riskApplicationStatus','riskDateFrom','riskDateTo','batchReviewedFrom','batchReviewedTo'].forEach(id => $(`#${id}`).addEventListener('change',() => {batchResultsPage=1;loadBatchResults();}));
  ['batchBusinessType','batchDateFrom','batchDateTo','batchStatus'].forEach(id => $(`#${id}`).addEventListener('change',loadBatchApplications));
  let batchQueryTimer;
  $('#batchQuery').addEventListener('input',() => {clearTimeout(batchQueryTimer);batchQueryTimer=setTimeout(loadBatchApplications,220);});
  $('#batchQuery').addEventListener('keydown',event => {if(event.key==='Enter'){event.preventDefault();clearTimeout(batchQueryTimer);loadBatchApplications();}});
}
