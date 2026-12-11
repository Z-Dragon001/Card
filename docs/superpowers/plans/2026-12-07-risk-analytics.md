# 风险分析（快闪型企业 / 三异企业）实施计划

> **实施状态（2026-12-07）：已实现，未提交。** 代码在 `src/card_audit/risk_analytics/`、`static/risk.js`；数据口径与获取方式见 `docs/风险分析数据获取说明.md`。与本计划的差异：① 模块合并为 schema/builders/three_anomaly/flash/service/enrichment/api，测试合并为 `test_risk_*.py`、`test_human_review_carry.py`；② 额外表 `application_daily_counts`（覆盖率分母）、`enterprise_check_jobs/items`，时间线增加 `first_application_no`；③ 新增 `/overview` 接口，三异默认范围为最近 365 天；④ 人工复核采用方案 B（命中签名一致才沿用，否则「待重新认定」）；⑤ 未做：风险报告按钮；Task 0（真实注销样本）仍待用户提供企业并同意调用。**2026-12-08 已补做 Task 8**：业务分析按预览重构为「总览 / 趋势 / 地区 / 行业」四个标签（`static/charts.js`），分析报告改为右侧抽屉。

> **给执行智能体：** 先完整阅读 `docs/superpowers/specs/2026-12-07-risk-analytics-design.md`（以下简称「设计」）。本计划按任务拆分，用 `- [ ]` 跟踪。设计里的口径、表结构、接口示例是**需求**，不得自行改动；若发现与代码现状冲突，先停下来记录，不要擅自改口径。

**Goal:** 在数据分析页面新增「风险分析」（风险总览、快闪型企业、三异企业），并把原业务分析整理为「业务分析」部分。

**Architecture:** 在 `audit_v2.db` 增加衍生表（`three_anomaly_facts`、`company_card_timeline`、`company_cancellations`、`enterprise_status_facts` 及设置 / 刷新状态表），由新包 `src/card_audit/risk_analytics/` 构建与查询；快闪判定是可单元测试的纯函数；前端新增 `static/risk.js`，通过现有 `api()` 调用新接口。

**Tech Stack:** Python 3.12、FastAPI、SQLite（WAL）、原生 JS（无构建）、pytest + Node `vm` 前端测试。

**界面参照：** `preview/risk-analytics-proposal.html`（风险分析）、`preview/analytics-proposal.html`（业务分析）。样式、文案、交互以预览为准。

## 全局约束

- **不得改变现有行为**：现有接口、现有表、现有审核结果、N-C08 判定、人工复核流程都保持不变。新增表只能 `CREATE TABLE IF NOT EXISTS`。
- **不得自动调用企查查**（收费接口）。仅第三期的手动补查任务可以调用，且必须有调用次数上限。分析页面与报告只读数据库。
- 项目是 `src` 布局，Python 要求 3.12。在沙箱里用：
  `UV_PROJECT_ENVIRONMENT=/tmp/cardenv PYTHONPATH=. uv run --python 3.12 --extra dev pytest tests -q -p no:cacheprovider`
  （`PYTHONPATH=.` 是为了让 `tests/test_delivery_manager.py` 能导入 `deploy`）。
- **回归基线**：在未修改的 `HEAD` 上，全量测试已有 81 个失败（与本功能无关；失败信息大多是接口返回 401 需要登录，少数原因未逐个核查）。完成后用 `git archive HEAD | tar -x -C /tmp/base` 在干净副本上跑一遍，对失败清单做差集，**不得出现新增失败**。
- 前端要点见设计 9.4：所有动态内容 `escapeHtml`；请求用序号守卫防竞态；输入防抖；重绘不丢焦点；空数据必须同时展示覆盖率。
- 颜色沿用审核页风险胶囊配色，不新增色系。
- 不要提交 git，除非用户要求。
- 前端静态资源改动后，递增 `index.html` 里对应 `?v=` 版本号。

## 复核重点

- 三异：后来一次不带企查查的审核**不能**覆盖更早的企查查证据。
- 三异不包含「登记状态为注销」。
- 快闪：严格小于阈值；注销早于起始被忽略；核验早于观察期结束不算正常；快闪率分母不含观察期内与待核验。
- 覆盖率低时快闪率必须带「仅供参考」，且空结果不得显示成「没有风险」。
- 衍生表可重建、幂等；重建失败保留旧数据。
- 非 spider 数据源不报错（功能降级）。

---

### Task 0：确认数据样本（开发前，需要人参与）

**目的：** 解决设计第 13 章的 Q1、Q2。不写业务代码。

- [ ] 对 1–2 家**已知已注销**的企业各调用一次企查查 2001（共 ≤ 2 次收费调用），把完整响应保存到 `data/qcc_official_fields/<日期>/` 同类目录。**这一步需要用户提供企业并明确同意调用，不得自行选择企业。**
- [ ] 记录 `Result.Data.Status`、`RevokeInfo.CancelDate`、`RevokeDate` 的真实格式（日期字符串长什么样、已注销企业 `RevokeInfo` 是否填充）。
- [ ] 开启「注销」业务的采集，取一批注销申请单，确认：`cancellation_time` 是否有值、是否带卡号、状态含义。
- [ ] 把结论写回设计的第 13 章（改 Q1、Q2 的状态），并据此调整 Task 5 的解析与 Task 6 的 `cancel_time_fallback` 默认值。

**验收：** 样本文件入库；设计 13 章 Q1、Q2 有结论。若用户暂时无法提供样本，第 1 期（三异）可以先做，快闪的企查查注销日期解析先按「日期缺失」兜底并在界面标注。

---

### Task 1：衍生表与设置（存储层）

**Files:**
- Create: `src/card_audit/risk_analytics/__init__.py`
- Create: `src/card_audit/risk_analytics/store.py`
- Modify: `src/card_audit/store.py`（仅在 `_initialize` 里调用新模块的建表函数）
- Test: `tests/test_risk_analytics_store.py`

**Interfaces:**
- `ensure_schema(connection)`：创建设计 4.2 的六张表和索引，幂等。
- `get_settings(connection) -> dict` / `save_settings(connection, values, updated_by)`：读写设计 3.1 的参数；读时用默认值补全；写时校验范围（`flash_threshold_days` 1–720；`flash_since` 为合法日期；`rate_min_coverage` 0–1；状态列表为非空字符串列表；`cancel_match_mode` ∈ `AUTO|COMPANY|STRICT`；`cancel_time_fallback` ∈ `APPLICATION_TIME|NONE`）。
- `settings_hash(settings) -> str`：只取影响事实表构建的项（`new_card_statuses`、`cancel_statuses`、`cancel_time_fallback`）。

**Steps:**
- [ ] 写失败测试：建表幂等（连续调用两次不报错）；默认设置完整；非法值抛 `ValueError`；`settings_hash` 对无关项不变。
- [ ] 实现 `store.py`；建表语句直接取自设计 4.2（已在真实审核库结构上执行验证）。
- [ ] 在 `AuditStore._initialize` 里于 `outcomes.initialize(...)` 之后调用 `ensure_schema`。
- [ ] 运行测试，确认通过且全量无新增失败。

**验收：** 对一份**真实审核库的副本**执行 `ensure_schema` 成功，原有表数据不变。

---

### Task 2：三异事实 —— 解析、入库钩子、回填

**Files:**
- Create: `src/card_audit/risk_analytics/three_anomaly.py`（本任务只做 `parse_evidence`、`save_fact`、`backfill`）
- Modify: `src/card_audit/store.py`（`save_audit` 事务内在 `outcomes.save_dimensions(connection,result)` 之后一行调用；`_initialize` 里 `outcomes.initialize` 之后调用回填）
- Test: `tests/test_three_anomaly_facts.py`

**Interfaces:**
- `parse_evidence(evidence: dict) -> dict`：设计附录 B。
- `save_fact(connection, audit) -> bool`：设计 5.4 的 1–6 步。返回是否写入。
- `backfill(connection, result_reader)`：按 `created_at` 升序对所有 NEW 审核逐条应用 `save_fact`；用 `schema_migrations` 记录 `risk-analytics-three-anomaly-v1`，只执行一次。

**Steps:**
- [ ] 失败测试（构造 `AuditResult` 与 N-C08 证据，参考 `tests/test_enterprise_risk.py` 的构造方式）：
  - 命中任一类型 → `is_three_anomaly=1`、`verified=1`、计数正确。
  - 三项都完整且无命中 → `verified=1`、`is_three_anomaly=0`。
  - 一项未完成且无命中 → 不写入。
  - 仅 `registration` 命中（登记状态注销）而三项无命中 → `is_three_anomaly=0`。
  - 先有企查查审核、后有「未执行企业核验」的批量审核 → 旧行**保留**。
  - 先后两次都可用 → 保留 `checked_at` 较新的一次，`audit_id` 随之更新。
  - 非 NEW 业务、没有 N-C08 证据 → 不写入。
  - 回填幂等：连续两次执行结果相同。
- [ ] 实现；`save_fact` 与审核入库在同一事务内，失败不得影响审核结果保存（捕获并记录，不抛出，除非是数据库级错误）。
- [ ] 在真实审核库**副本**上回填，核对：写入行数 = 有可用 N-C08 证据的申请单数；命中数与 `audit_rule_findings` 里 N-C08 且三项任一 `hit` 的申请单数一致（快照中应为 1 张申请单命中）。
- [ ] 全量测试，无新增失败。

---

### Task 3：三异 —— 查询与接口

**Files:**
- Modify: `src/card_audit/risk_analytics/three_anomaly.py`（汇总 / 趋势 / 列表查询）
- Modify: `src/card_audit/data_sources/spider.py` 及基类 / 通用数据源（新增只读方法 `application_time_counts`，设计 6.5）
- Create: `src/card_audit/risk_analytics/api.py`（先放三异路由与设置、状态路由）
- Modify: `src/card_audit/main.py`（`include_router`）
- Test: `tests/test_three_anomaly_api.py`

**Interfaces（响应形状见设计 6.4）：**
- `GET /api/risk-analytics/three-anomaly/summary`
- `GET /api/risk-analytics/three-anomaly/trend`
- `GET /api/risk-analytics/three-anomaly/applications`
- `GET /api/risk-analytics/three-anomaly/applications/{application_no}`
- `GET /api/risk-analytics/three-anomaly/applications/export`
- `GET/PUT /api/risk-analytics/settings`、`GET /api/risk-analytics/status`

**Steps:**
- [ ] 失败测试：用合成数据（多月份、多类型、含重复企业、含未核验）手算期望：
  - 汇总：三异申请单数、企业数（去重）、各类型数、多类数、交叉分布、覆盖率。
  - `types` 多选取并集；`mode=company` 每企业一行，取申请时间最晚的一张，并带 `app_count`。
  - 趋势按申请月份补零；`date_from>date_to` → 422。
  - 衍生表为空 → 200 且计数为 0，覆盖率仍返回。
  - 未登录 → 401（沿用现有保护）。
- [ ] 实现查询：只读 `three_anomaly_facts`；`total_applications` 用 `application_time_counts`（不跨库联表）。
- [ ] 非 spider 数据源的 `application_time_counts` 通用回退（遍历 `get_all_for_analysis`），不报错。
- [ ] 导出 Excel：沿用 `exports.py` 的风格；包含企业名称、信用代码、申请单号、申请时间、命中类型与条数、核验时间。
- [ ] 全量测试，无新增失败。

**验收：** 三异接口在真实库副本上返回与 `audit_rule_findings` 一致的命中数；空库返回 200。

---

### Task 4：前端 —— 页面骨架与三异页

**Files:**
- Modify: `src/card_audit/static/index.html`（重写 `#businessStatsView`，侧栏文字改为「数据分析」，保留 `data-view="businessStats"`）
- Create: `src/card_audit/static/risk.js`
- Modify: `src/card_audit/static/charts.js`、`app.js`、`workspace.css`
- Test: `tests/test_risk_frontend.py`

**范围（本任务）：** 头部「业务分析 / 风险分析」切换、二级标签、筛选条、抽屉、**三异企业页**、**风险总览里的三异卡片**。业务分析原有四个标签先**保持原样**搬进「业务分析」部分，不在本任务里重构。

**Steps:**
- [ ] 失败测试（Node `vm`，参考 `tests/test_frontend_presentations.py`）：覆盖率警示色（< 50%）、空状态含覆盖率、企业名转义、类型多选取并集、口径切换、请求竞态（旧响应不覆盖新结果）、详情抽屉渲染三类记录表。
- [ ] 实现渲染与事件，对照预览页逐项还原：覆盖条、4 张卡片、堆叠趋势与类型交叉、明细表、详情抽屉、导出。
- [ ] 「打开新办审核详情」调用现有 `openAuditDetail(auditId)`。
- [ ] 补查按钮本期只弹出说明（Task 9 才接通），不得发起任何企查查调用。
- [ ] 手工与模拟浏览器核对：切换部分与标签、筛选、分页、搜索不丢焦点、窄屏布局。
- [ ] 全量测试，无新增失败；递增静态资源版本号。

---

### Task 5：企业状态与注销单事实 —— 构建器

**Files:**
- Create: `src/card_audit/risk_analytics/builders.py`
- Create: `src/card_audit/risk_analytics/service.py`
- Modify: `src/card_audit/enterprise_profiles.py`（`save` 成功提交后调用失效回调；回调可选，未注册时无影响）
- Test: `tests/test_risk_builders.py`

**Interfaces:**
- `build_company_card_timeline(records, card_statuses) -> list[dict]`（设计 5.1；输入为 `ApplicationRecord` 列表，便于测试）
- `build_company_cancellations(records, settings) -> list[dict]`（设计 5.2）
- `build_enterprise_status_facts(profiles) -> list[dict]`（设计 5.3；**复用** `enterprise_risk.py` 判断「注销」的正则，不要另写）
- `RiskAnalyticsService.ensure_fresh()` / `rebuild(names=None)`：设计 5.5–5.6；重建在事务内整表替换，进程内锁防并发。

**Steps:**
- [ ] 失败测试：
  - 时间线：同企业多申请单取最新；并列取申请单号较大；无信用代码 / 无申请时间的不参与；状态不在 `new_card_statuses` 的不参与；卡号合并法人卡与全部操作员卡。
  - 注销单：`cancel_card_at` 缺失按设置回退或不回退，`cancel_time_source` 正确。
  - 企业状态：「注销」「注销（简易注销）」→ 已注销；「吊销，未注销」「存续」「注销申请中」→ 否；`RevokeInfo` 缺失 / `None` / 非字典 / 日期多种格式（`2026-05-30`、`2026-05-30 00:00:00`、空串、乱码）→ 规范化或按「日期缺失」，**不得抛异常**。
  - `ensure_fresh`：源数据指纹未变不重建；变化后重建；重建失败保留旧数据并记录原因。
- [ ] 实现；在真实库副本上全量重建，记录耗时（应在数秒内；超过 5 秒则改增量）。
- [ ] 全量测试，无新增失败。

---

### Task 6：快闪型 —— 判定与接口

**Files:**
- Create: `src/card_audit/risk_analytics/flash.py`
- Modify: `src/card_audit/risk_analytics/api.py`（快闪路由）
- Test: `tests/test_flash_classify.py`、`tests/test_flash_api.py`

**Interfaces（形状见设计 6.3）：**
- `classify(timeline, cancels, status, params)`：以设计附录 A 为准。
- `GET /flash/summary`、`/flash/trend`、`/flash/distribution`、`/flash/companies`、`/flash/companies/{credit_code}`、`/flash/companies/export`

**Steps:**
- [ ] 把附录 A 的 17 个用例**原样**写成 pytest（参数化），先确认全部失败再实现。
- [ ] 追加用例：阈值 `T-1 / T / T+1`；起始日恰好等于 `since`；`card_match` 三种模式；同一天新办注销（间隔 0）为快闪；观察期恰好结束当天。
- [ ] 实现汇总：快闪 / 观察期内 / 待核验 / 已注销·超阈值 / 正常 / 数据异常计数；快闪率 = 快闪 ÷（快闪 + 已注销·超阈值 + 正常）；`rate_reliable = 企查查覆盖率 >= rate_min_coverage`。
- [ ] 实现趋势：`basis=cancel` 取事件日期（较早的注销日期）按月计数；`basis=start` 按起始月份分状态计数，并计算每月快闪率。月份补零。
- [ ] 实现间隔分布：桶宽随阈值（≤60→10、≤120→15、≤240→30、其余 60），范围 0 至 2×阈值。
- [ ] 实现列表：状态 / 判定依据 / 搜索 / 排序（默认间隔升序）/ 分页；详情返回时间线所需字段与逐项判定过程。
- [ ] 导出 Excel。
- [ ] 全量测试，无新增失败。

**验收：** 合成数据覆盖 8 种状态；接口对参数非法返回 422；衍生表为空返回 200。

---

### Task 7：前端 —— 快闪型企业页

**Files:** `static/risk.js`、`static/workspace.css`、`tests/test_risk_frontend.py`

**Steps:**
- [ ] 失败测试：快闪率「仅供参考」标记（覆盖 < `rate_min_coverage`）、阈值非法回退（0、负数、> 720、非数字）、状态芯片计数、判定依据筛选、详情抽屉的判定过程文案（含「< 阈值 ✓」、「早于起始时间，不计入」、「无注销申请单」）、两种时间维度的图表数据、转义。
- [ ] 实现：分析起点与阈值控件（预设 30/60/90/180/365，步进，输入框）、覆盖条、4 张卡片、趋势（可切换）、间隔直方图（红色虚线阈值）、明细表、时间线抽屉、口径说明块、「保存为默认」（调用 `PUT /settings`）。
- [ ] 补查按钮本期只弹出说明。
- [ ] 风险总览补上「快闪型企业」卡片（可点击跳转）。
- [ ] 手工核对：阈值连续调整不卡顿、不丢焦点；窄屏布局。
- [ ] 全量测试，无新增失败。

---

### Task 8：业务分析重构（可独立进行）

**Files:** `static/index.html`、`charts.js`、`workspace.css`；后端 `management_api.py` / `analytics.py` 为可选。

**Steps:**
- [ ] 按 `preview/risk-analytics-proposal.html`（业务分析部分）重构业务分析四个标签；业务总览去掉风险相关卡片与列（已移至风险总览）。
- [ ] **口径已更正且后端、现有页面已落地（不要回退）**：不再有「成功办理」，只用「已处理」；「日均申请」改「今日申请」；趋势在「全部业务」下按四个业务着色。重构时沿用现有接口字段（见设计第 7 章末尾的字段变化），不要重新引入 `success`、`daily_average`。
- [ ] 筛选条只在趋势 / 地区 / 行业显示；去掉「查询」按钮，日期与业务类型变化自动刷新（防抖）。
- [ ] 地区页用排名替代整张长表；行业页覆盖率横幅替代侧栏与重复说明；报告改为右侧抽屉。
- [ ] **可选后端瘦身**（单独提交、保持向后兼容）：`/api/analytics` 增加 `view` 参数；去掉 `composition`、`definitions`；报告接口复用同一次统计结果。改动前先确认前端不再读取这些字段。
- [ ] 更新受影响的现有前端测试（`tests/test_frontend_presentations.py` 中依赖 `statsKpis`、`businessMixChart`、`statsReviewCoverage` 的断言）。
- [ ] 全量测试，无新增失败。

---

### Task 9：补查任务（第三期，受控付费调用）

**前置：** Task 0 已完成；用户已确认设计第 8 章，尤其是「第一版只做快闪的登记状态补查」。

**Files:**
- Create: `src/card_audit/risk_analytics/enrichment.py`
- Modify: `store.py`（补查任务表）、`api.py`（补查路由）、`enterprise_risk.py` 或 `enterprise_profiles.py`（只新增「仅更新登记状态」的方法，不改现有 `check`）
- Modify: `static/risk.js`（补查弹窗接通）
- Test: `tests/test_enrichment.py`

**Steps:**
- [ ] 失败测试：用假的 QCC 客户端（参考 `tests/test_qcc.py` 的 `httpx.MockTransport`）验证：调用次数不超过 `max_calls`；达到上限后剩余项保持待处理；取消生效；失败项不自动重试；不绕过 `enterprise_cache` 的缓存与调用日志；未配置企查查返回 409；重启后运行中任务标记为中断。
- [ ] 实现优先级：有注销申请单的企业 → 近期新办 → 其他；预估调用次数在创建前返回。
- [ ] 弹窗展示：待补查企业数、每家调用次数、预计总数、上限输入、收费提示；确认后才创建任务。
- [ ] 补查成功后刷新对应企业的 `enterprise_status_facts`。
- [ ] 全量测试，无新增失败。

**验收：** 全程没有任何自动触发的企查查调用；测试里用假客户端断言调用次数。

---

### Task 10：收尾验证

- [ ] 在干净副本上跑基线，与改动后的失败清单做差集，确认无新增失败。
- [ ] 在真实库副本上：全量重建耗时记录；三异命中数与 `audit_rule_findings` 一致；快闪各状态计数之和 = 范围内企业数。
- [ ] 用模拟浏览器（jsdom）把风险分析所有标签和交互点一遍，无报错；窄屏布局检查。
- [ ] 更新 `README.md`：新增页面说明、两项指标的口径与覆盖率提示、补查任务的费用提醒。
- [ ] 向用户交付：已完成的内容、与设计的偏差（如有）、仍未解决的待确认事项。

---

## 任务依赖

```
Task 0 ─┬─► Task 5 ─► Task 6 ─► Task 7 ─► Task 9
        │
Task 1 ─┼─► Task 2 ─► Task 3 ─► Task 4
        │
        └─► Task 8（可独立，建议最后）
Task 10 在所有任务之后
```

建议交付顺序：**Task 1 → 2 → 3 → 4（三异上线）→ 0 → 5 → 6 → 7（快闪上线）→ 8 → 9 → 10**。三异不依赖任何待确认的外部样本，可以先做。
