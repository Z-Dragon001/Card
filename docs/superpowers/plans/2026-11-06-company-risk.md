# 企业风险与行业统计 Implementation Plan

**Goal:** 实现审核时企业风险核验、唯一企业资料更新、只读行业统计及详情界面。

**Architecture:** QccClient 负责请求；EnterpriseRiskService 负责四项采集与判定；EnterpriseProfileStore 负责最新资料和不可变检查快照。审核规则消费结构化证据，分析仅按信用代码连接本地资料。

**Tech Stack:** 现有 Python / FastAPI / SQLite / 原生 JavaScript，不增加依赖。

**Spec:** ../specs/2026-11-06-company-risk-design.md

按用户“完成整体代码开发和测试”的授权在当前会话执行；不另建工作聊天，不提交未要求的 Git 提交。

## Global Constraints

- 新办公司规则 N-C08，默认高风险；其余业务规则保持现状。
- 审核强制刷新四个接口，分析和报告不调用外部接口。
- 凭证不进入资料、测试夹具、日志及前端。
- 历史审核证据不可被最新企业资料覆盖。

## Review Focus

- 有风险且另一个接口失败仍是高风险，并明确未核验项。
- 739 移出字段部分填写、空白字段，不能展示已移出条目。
- 740/741 分页不一致或重复，不误判为全部完成。
- 相同公司重复审核更新唯一资料，旧写入不能覆盖新结果。
- 人工结论保留，但新司法证据要标记新事实；分类缺失不计为已覆盖。

## Task 1 企业检查与存储

Files: 新增 enterprise_profiles.py、enterprise_risk.py、tests/test_enterprise_risk.py。

Interfaces: EnterpriseProfileStore(path).save(check, profile), .profiles()；EnterpriseRiskService(client, store, max_pages=100).check(record) -> EnterpriseCheck。check.raw 是结构化证据，含四部分、完整性及 check_id。

- [x] 添加失败测试：四类风险、全部移出、空结果、缺失状态、信用代码不符、页数完整性、失效页、唯一更新与旧写保护。
- [x] 运行新测试观察失败。
- [x] 实现 SQLite 建表/事务、状态解释、刷新调用及分页采集。
- [x] 运行上述测试通过。

## Task 2 审核与人工结论

Files: main.py、audit_service.py、rules.py、review_outcomes.py、store.py、config/rules.json；tests/test_enterprise_audit.py。

Interfaces: AuditService 新增可选 enterprise_risk_service；RuleEngine 使用 EnterpriseCheck.raw；风险来源 QICHACHA。

- [x] 添加失败测试：默认高风险、单次/批量相同规则、禁用与跳过不请求、历史快照不变、新事实提示。
- [x] 观察失败后接入依赖、规则和复核证据指纹。
- [x] 运行审核测试，更新受新增规则影响的旧测试断言（不降低未核验标准）。

## Task 3 只读行业统计

Files: analytics.py、management_api.py；tests/test_analytics.py。

Interfaces: build_statistics(..., enterprise_profiles=None) 新增 industries 和 industry_coverage，保留现有字段。

- [x] 添加失败测试：申请去重、企业去重、时间和业务类型筛选、未知行业、禁止 QCC 调用。
- [x] 实现按本地资料聚合，报告纳入真实行业及覆盖口径。
- [x] 运行统计及报告测试通过。

## Task 4 前端详情和行业可视化

Files: static/management.js、static/charts.js、static/styles.css；tests/test_frontend_presentations.py。

- [x] 添加实际渲染行为测试：四区字段、移出不展示、内容转义、行业筛选持续可用、空状态没有演示数字。
- [x] 实现企业证据渲染、固定规则文案、真实行业条形与覆盖说明。
- [x] Node 渲染测试、浏览器实际查看桌面及窄屏。

## Task 5 回归及真实验证

- [x] 全套 pytest、JavaScript 语法检查、git diff --check。
- [x] 一家本地公司真实审核四接口；验证档案更新、历史快照和行业查询，无批量补查。
- [x] 更新 README 与设计验收记录，报告真实测试和仍未核验部分。


## 验收记录（2026-11-06）

- 设计按 brainstorming 的 builder check 经独立复核，无关键需求遗漏。
- 全套测试 189 项通过；仅存在原有 FastAPI/Starlette 测试客户端弃用提示。前端精度调整后相关 12 项再次通过。
- 浏览器确认 N-C08 四类阳性详情、已移出异常过滤、业务类型与日期筛选及空状态；桌面面板不足720px时覆盖摘要自动下移，390px手机宽度筛选仍可用。
- 真实查询仅一次审核、四个请求。申请 G626093097771、企业信用代码 91420105MAKCHDQR9B，四接口均业务码200；登记状态存续，739/740/741无记录，N-C08未命中，完整性为完成。
- 真实企业国标门类 M/科学研究和技术服务业、大类75、中类751、小类7515已保存到 data/enterprise_cache.db。正式库只有该次真实公司资料；合成测试使用隔离临时数据库。
- 真实核查快照及验证记录：data/qcc_audit_validation/20261106-122708/。业务分析范围3294单，行业已识别1单、待补齐3293单；读取统计新增外部请求0次。
- 不自动批量补查历史公司，不改写历史审核，不提交Git。正式应用启动/重启时自动创建新增表并加载规则5.1.0。
