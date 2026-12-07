/* 预览用模拟数据：拦截 fetch，使页面在没有后端时也能展示"实时辅助审核"。仅用于预览，不属于正式代码。 */
(function () {
  const rule = (id, name, status, risk, summary, evidence) => ({ rule_id: id, rule_name: name, status, risk_level: risk, summary, evidence: evidence || [] });
  const related = [
    { application_no: 'XB20261125008', application_status: '已处理', application_time: '2026-11-25T10:20:00', company_name: '武汉某某贸易有限公司', unified_social_credit_code: '91420100MA4K0001XX', company_address: '武汉市江汉区某某路 18 号', agent_name: '张三', agent_id: '4201************12', agent_phone: '138****1234', legal_person_name: '李四', legal_person_id: '4201************34', legal_person_phone: '139****5678', operators: [{ name: '王五', person_id: '4201************56', phone: '137****0001' }] },
    { application_no: 'XB20261128015', application_status: '制卡中', application_time: '2026-11-28T14:05:00', company_name: '湖北某某科技有限公司', unified_social_credit_code: '91420100MA4K0002XX', company_address: '武汉市武昌区某某大道 66 号', agent_name: '张三', agent_id: '4201************12', agent_phone: '138****1234', legal_person_name: '赵六', legal_person_id: '4201************78', legal_person_phone: '136****9999', operators: [] },
  ];
  const stages = [
    { stage_name: '经办人审核', applicable: true, risk_level: 'MEDIUM_HIGH', opinion: '经办人关联企业数量偏多。', rule_results: [
      rule('N-A01', '经办人·一人多号', 'NOT_HIT', 'NONE', '未发现异常'),
      rule('N-A03', '经办人·一人多企', 'HIT', 'MEDIUM_HIGH', '该经办人关联多家企业', [{ count: 6, company_count: 6, threshold: 5, thresholds: { low: 3, medium: 5, high: 10 }, related_applications: related }]),
    ] },
    { stage_name: '公司审核', applicable: true, risk_level: 'HIGH', opinion: '企业登记与经营司法风险命中。', rule_results: [
      rule('N-C02', '企业·同址多企', 'NOT_HIT', 'NONE', '未发现异常'),
      rule('N-C08', '企业登记与经营司法风险', 'HIT', 'HIGH', '发现未移出的经营异常记录', []),
    ] },
    { stage_name: '操作员审核', applicable: true, risk_level: 'LOW', opinion: '', rule_results: [],
      operator_results: [
        { sequence: 1, name: '王五', person_id: '4201************56', risk_level: 'LOW', opinion: '', rule_results: [rule('N-O01', '操作员·一人多企', 'HIT', 'LOW', '关联企业 3 家', [{ count: 3, company_count: 3, threshold: 3, thresholds: { low: 3, medium: 5, high: 10 }, related_applications: related.slice(0, 1) }])] },
        { sequence: 2, name: '孙七', person_id: '4201************90', risk_level: 'NONE', opinion: '', rule_results: [] },
      ] },
  ];
  const mkResult = (id, no, company, risk, status) => ({
    audit_id: id, application_no: no, company_name: company, business_type: 'NEW', application_status: status,
    application_time: '2026-12-01T09:30:00', created_at: '2026-12-03T15:42:00', risk_level: risk, computed_risk_level: risk,
    origin: 'SINGLE', origin_sequence: 1, human_review: null,
    rule_results: stages.flatMap(s => s.rule_results.concat((s.operator_results || []).flatMap(o => o.rule_results))),
    stage_results: stages, summary: { risk_summary: '公司阶段命中企业经营异常（高风险）；经办人关联 6 家企业（中风险）；操作员王五关联 3 家企业（低风险）。建议重点核对公司经营状态后再行决定。', generated_by: 'rules' },
    sync_context: { live_enabled: true, history_start_date: '2026-09-01', history_end_date: '2026-12-03', reference_coverage_complete: true },
    application_snapshot: { sync_metadata: { status_checked_at: '2026-12-03T15:30:00', detail_checked_at: '2026-12-03T15:20:00' } },
    reference_version: 'a1b2c3d4',
  });
  const items = [
    ['a1', 'XB20261201001', '武汉鑫达进出口贸易有限公司', 'HIGH', '制卡中'],
    ['a2', 'XB20261201002', '宜昌恒信物流有限公司', 'MEDIUM_HIGH', '受理中'],
    ['a3', 'XB20261130017', '襄阳远航国际货运代理有限公司', 'LOW', '已处理'],
    ['a4', 'XB20261130009', '荆州天成电子科技有限公司', 'NONE', '已处理'],
    ['a5', 'XB20261129021', '黄石新亚报关服务有限公司', 'UNKNOWN', '已提交'],
    ['a6', 'XB20261129003', '十堰东风配件供应链有限公司', 'NONE', '已处理'],
  ];
  const list = items.map(([id, no, name, risk, st], i) => ({ audit_id: id, application_no: no, business_type: 'NEW', company_name: name, application_status: st, risk_level: risk, audit_count: 1 + (i % 3), created_at: `2026-12-0${3 - (i > 3 ? 1 : 0)}T1${i}:20:00`, human_review: i === 2 ? { active: true } : null }));
  const json = (body) => Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }));
  const realFetch = window.fetch.bind(window);
  window.fetch = (url, opts = {}) => {
    const u = String(url);
    if (!u.startsWith('/api/')) return realFetch(url, opts);
    if (u.startsWith('/api/health')) return json({ version: '1.0.4', sync_available: true, live_sync: true, data_source: { available: true, record_count: 3294, source_version: 'a1b2c3d4e5f6', path: '' } });
    if (u.startsWith('/api/audits/history/search')) return json({ items: list, total: 128 });
    if (u.startsWith('/api/audits/by-application/')) return json({ items: [{ audit_id: 'a1', origin_sequence: 1, created_at: '2026-12-03T15:42:00', risk_level: 'HIGH' }] });
    if (u.startsWith('/api/audits/single')) return json(mkResult('a1', 'XB20261201001', '武汉鑫达进出口贸易有限公司', 'HIGH', '制卡中'));
    const m = u.match(/^\/api\/audits\/([^/?]+)$/);
    if (m) { const it = items.find(x => x[0] === m[1]) || items[0]; return json({ result: mkResult(it[0], it[1], it[2], it[3], it[4]), decisions: [], review_state: null }); }
    if (u.startsWith('/api/rules')) return json({ rules: Array.from({ length: 20 }, (_, i) => ({ id: 'N-X' + i, name: '示例规则 ' + i, description: '示例', stage: ['AGENT', 'COMPANY', 'OPERATOR'][i % 3], business_types: ['NEW'], enabled: true, implemented: true, fixed_risk: false, threshold: { low: 3, medium: 5, high: 10 } })) });
    return json({ items: [], total: 0 });
  };
  /* 打开页面后自动选中第一条记录，便于直接看到完整结果 */
  window.addEventListener('load', () => setTimeout(() => { const b = document.querySelector('#historyList [data-audit-id]'); if (b && location.hash !== '#empty' && !window.__EMPTY) b.click(); }, 400));
})();
