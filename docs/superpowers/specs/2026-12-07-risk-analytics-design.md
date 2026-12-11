# 风险分析设计方案：快闪型企业与三异企业

> 状态：**待用户确认界面**。界面预览见 `preview/risk-analytics-proposal.html`（全部为模拟数据）。
> 读者：负责开发的智能体。本文只描述设计，**不修改任何现有代码**；开发任务拆分见 `docs/superpowers/plans/2026-12-07-risk-analytics.md`。
> 本文中的表名、字段名、文件路径、数据画像都已对照代码和 2026-12-04 的数据快照核实；仍无法确认的地方集中写在「第 13 章 待确认事项」。

---

## 1. 目标与范围

把现有「业务分析」页面拆成两大部分：

- **业务分析**：总览、趋势（按时间）、地区、行业。这些都是对业务量的分析，沿用 `preview/analytics-proposal.html` 的方案（去重复展示、一屏布局）。
- **风险分析**（新增）：风险总览、**快闪型企业**、**三异企业**。原来混在业务总览里的「高风险」「审核覆盖」移到风险总览。

新增两项风险统计：

1. **快闪型企业**：企业最新一次新办卡申请之后，在很短时间内就被注销。
2. **三异企业**：新办申请单审核时，企查查核验发现经营异常、失信、被执行任意一种。

不在本期范围内：自动批量查询企查查（只提供受控的手动补查）、修改现有审核规则 N-C08 的判定、修改人工复核流程。

---

## 2. 现状盘点（已核实）

### 2.1 三个 SQLite 文件和相关表

| 文件（`config.py` 默认路径） | 相关表 / 视图 | 用途 |
| --- | --- | --- |
| `data/spider_business.db`（`spider_db_path`） | `applications`（主键 `business_type, application_no`；列 `credit_code, company_name, status, application_time, record_json`）、`application_people`（`role, card_no`）、`business_state`（`revision`） | 业务申请单事实。`record_json` 是完整 `ApplicationRecord` |
| `data/audit_v2.db`（`system_db_path`） | `audit_results`（含 `result_json`）、视图 `application_current_audits`（每单最新完成审核）、`audit_rule_findings`（`audit_id, ordinal, rule_id, stage, subject_ref, status, risk_level, evidence_json`）、`audit_outcomes`、`schema_migrations` | 审核结果快照。N-C08 的企查查证据在 `audit_rule_findings.evidence_json` |
| `data/enterprise_cache.db`（`enterprise_cache_db_path`） | `enterprise_profiles`（每企业一行，最新资料）、`enterprise_check_runs`（每次核验不可变快照）、`enterprise_api_cache` 等 | 企查查资料 |

### 2.2 与本需求直接相关的事实

| # | 事实 | 依据 |
| --- | --- | --- |
| F1 | `ApplicationRecord` 有 `application_time`、`cancellation_time`、`legal_card_no`、`operator_card_no`、`operators[].card_no`、`requested_card_types`（`LEGAL` / `OPERATOR`）、`unified_social_credit_code` | `models.py` |
| F2 | 「注销卡时间」「注销时间」「注销申请时间」都映射为 `cancellation_time`。Excel 导入路径里**仅注销业务**会让 `application_time` 与 `cancellation_time` 互相回退；爬虫同步路径（`data_sync/normalization.py`）没有这个回退，缺失就是空 | `data_sources/excel.py` `HEADER_ALIASES`、第 189–192 行；`data_sync/normalization.py` |
| F3 | 采集端已支持业务类型「注销」（`CANCEL`），但**当前 `spider_business.db` 里没有任何 CANCEL 申请单**；接口需求文档也写明「注销时间…本地样本均未填充」 | `data_sources/spider.py` `BUSINESS_LABELS`；`docs/制卡业务系统数据接口需求说明.md` 第 5.7 节 |
| F4 | 企查查「企业信息核验」（接口 2001）返回 `Result.Data.Status`、`Result.Data.RevokeInfo.CancelDate`（注销日期）、`RevokeDate`（吊销日期）。审核已经在调用 2001，`enterprise_profiles.profile_json` 保存的就是 `Result.Data` | `data/qcc_official_fields/20261106/企查查接口字段字典_官网核验版.csv`；`providers/qcc.py` 约 150–185 行；`enterprise_profiles.py` |
| F5 | N-C08 的证据结构：`evidence_type='enterprise_risk'`、`check_id`、`queried_at`（UTC）、`registration`、`abnormal`、`dishonest`、`enforcement`；后三项各含 `records[]`、`complete`、`hit`、`message`。经营异常里已移出的记录已被过滤，不进 `records` | `enterprise_risk.py` `_collect` / `_records` |
| F6 | N-C08 的 `hit` 把「登记状态为注销」也算进去了；**三异不包含登记状态**，必须只看 `abnormal`、`dishonest`、`enforcement` 三项 | `enterprise_risk.py` 第 66 行 |
| F7 | 实时审核调用企查查；**批量审核默认不调用**（前端 `startBatch` 构造的请求固定 `include_enterprise_check:false`，后端据此生成「本次未执行企业外部核验」的未核验证据） | `static/management.js` 第 558 行；`audit_service.py` 第 58–67 行 |
| F8 | 同一申请单可以有多次审核（快照不可变）；最新一次审核不一定带企查查证据 | `store.save_audit`、视图 `application_current_audits` |
| F9 | `audit_results` 没有信用代码列，信用代码在 `result_json` 的 `unified_social_credit_code` | `audit_service.py` 构造 `AuditResult` |
| F10 | 审核入库在同一事务里调用 `outcomes.save_dimensions(connection, result)`（`store.py` 第 220 行）；库初始化时调用 `outcomes.initialize(connection, self._result)` 回填缺失的衍生行（第 131 行）——**这是现成的「衍生表 + 回填」模式** | `store.py`、`review_outcomes.py` |
| F11 | 业务库有变更序号 `business_state.revision`，分析用它判断数据是否变化 | `data_sources/spider.py` `_load` |
| F12 | 申请时间在业务库里是无时区的本地时间字符串（如 `2024-08-01T07:40:24`）；企查查 `queried_at` 是带 `+00:00` 的 UTC | 数据快照 |

### 2.3 数据画像（2026-12-04 快照，仅聚合数字）

| 项目 | 数值 |
| --- | --- |
| 新办申请单 | 14,580 张，全部为「已处理」；申请时间 2024-08-01 至 2026-11-30 |
| 企业数（去重信用代码） | 14,044 家；其中 444 家有 2 张及以上新办申请单（占 3.2%） |
| 新办卡类型（抽样 3,000） | 仅法人卡 619、法人卡+操作员卡 2,164、仅操作员卡 217 |
| **注销申请单** | **0 张** |
| 企业资料 `enterprise_profiles` | 4 家（全部「存续」，`RevokeInfo` 为空对象） |
| 企查查核验记录 `enterprise_check_runs` | 5 次 |
| 审核结果 | 109 条（批量 97、实时 12）；N-C08 记录 5 条，全部来自实时审核（2 条命中，同一张申请单审核了 2 次） |

### 2.4 这些事实带来的四个直接结论

1. **两项统计现在几乎没有数据**：注销申请单为 0、企查查覆盖为 4 家 / 14,044 家、N-C08 只有 5 条。所以**覆盖率必须作为一等公民展示**，空结果不能被理解成「没有风险」。
2. **快闪型可以不依赖注销申请单**：企查查 2001 本来就返回注销日期，审核已经在调用，不需要新接口（但需要补查才能有覆盖，见第 8 章）。
3. **企业资料只保留最新一次**：`enterprise_profiles` 每企业一行，会被后来的查询覆盖，所以判定要记录「核验时间」，并用它判断结论是否过期（见 3.1 的「核验早于观察期结束」）。
4. **三异必须取「每张申请单最近一次可用的企查查证据」**，不能直接用最新一次审核（F8），否则一次不带企查查的批量审核会把之前的企查查结果覆盖掉。

---

## 3. 口径定义

### 3.1 快闪型企业

**起始时间**：企业**最新一次**新办办卡的申请时间。

- 范围：`business_type='NEW'` 且状态在 `new_card_statuses`（默认 `已处理`、`制卡中`）。`制卡中` 只有新办业务才有，所以这个口径**只用于快闪起始时间**；业务分析里已经没有「成功办理」，只按状态「已处理」统计（见第 7 章）。是否应把 `制卡中` 算作已办卡见第 13 章 Q9。
- 企业按统一社会信用代码归并。企业先申请法人卡、后申请操作员卡时，取较晚的一次（444 家企业有多张申请单）。
- 按**日期**计算，不使用时分秒。

**注销时间**（两个来源，任一满足即可）：

| 来源 | 取值 | 说明 |
| --- | --- | --- |
| 注销申请单 | `cancellation_time`（注销卡时间），缺失时取 `application_time`，并记录来源 | 状态须在 `cancel_statuses`（默认 `已处理`）；没有注销单是正常情况；只取**不早于起始日**的注销，多条取最早一条 |
| 企查查 | 登记状态为「注销」或「注销（…）」时，取 `RevokeInfo.CancelDate` | 沿用 `enterprise_risk.py` 对「注销」的判断；`吊销，未注销`、`注销申请中` 不算注销；`RevokeDate`（吊销日期）只保存，不参与判定 |

**卡片匹配**（`cancel_match_mode`，默认 `AUTO`）：

- 注销单带卡号且最新新办申请也有卡号：卡号有交集才算对应；没有交集说明注销的是更早的卡，忽略。
- 任一方没有卡号：按企业级匹配。
- `COMPANY`：始终按企业级；`STRICT`：必须卡号命中。
- **当前库里没有注销单，无法确认注销单是否带卡号**，AUTO 的行为需要实测后确认（见第 13 章）。

**间隔与判定**：

```
间隔天数 = 注销日期 − 起始日期（按天）
快闪型   = 任一来源的间隔天数  <  阈值天数（严格小于）
```

**状态集合**（互斥，按下列顺序判断）：

| 顺序 | 状态 | 条件 |
| --- | --- | --- |
| 1 | `FLASH` 快闪型 | 任一间隔 `< 阈值` |
| 2 | `ANOMALY` 数据异常 | 企查查注销日期早于起始日期（注销早于新办），不计入快闪 |
| 3 | `LATE` 已注销·超阈值 | 有注销，但所有间隔 `≥ 阈值` |
| 4 | `UNVERIFIED`（日期缺失） | 企查查显示已注销，但没有注销日期 |
| 5 | `OBSERVING` 观察期内 | 起始至今不足阈值天数，且没有注销 |
| 6 | `UNVERIFIED`（未核验） | 无注销单，且企查查没有核验 |
| 7 | `UNVERIFIED`（核验过早） | 企查查核验时间 `<` 起始日期 + 阈值天数。此时只能说明「当时没注销」，不能证明观察期内没注销 |
| 8 | `NORMAL` 正常 | 以上都不满足 |

**快闪率** = `FLASH` ÷（`FLASH` + `LATE` + `NORMAL`）。分母只含「已满观察期且可判定」的企业，`OBSERVING`、`UNVERIFIED`、`ANOMALY` 不进分母。

> **统计偏差（必须在界面上声明）**：已注销的企业天然更容易被判定（有注销单或企查查显示注销），而存续企业必须企查查核验过才算「正常」。覆盖率低时，分母里注销企业占比偏高，**快闪率会被高估**。界面在企查查覆盖低于 `rate_min_coverage`（默认 60%）时，要给快闪率打上「覆盖不足 · 仅供参考」的标记。

以上规则已写成参考实现并用 17 个边界用例验证（见附录 A）。

**自定义参数**（保存在 `risk_analysis_settings`，页面上可临时覆盖，也可「保存为默认」）：

| 参数 | 默认 | 含义 |
| --- | --- | --- |
| `flash_since` | 近 12 个月起点 | 分析起点：起始时间不早于该日期的企业才进入分析 |
| `flash_threshold_days` | 180 | 阈值，天（严格小于）。180 沿用旧设计文档中规则 R009 的阈值 |
| `new_card_statuses` | `["已处理","制卡中"]` | 哪些新办状态算「已办卡」（仅用于快闪起始时间） |
| `cancel_statuses` | `["已处理"]` | 哪些注销单状态算「已注销」；受理中等只在详情里提示，不参与判定 |
| `cancel_time_fallback` | `APPLICATION_TIME` | 缺注销卡时间时的回退：`APPLICATION_TIME` 或 `NONE` |
| `cancel_match_mode` | `AUTO` | 见上 |
| `rate_min_coverage` | 0.6 | 低于此覆盖率时给快闪率加「仅供参考」 |

### 3.2 按时间查看：推荐方案

用户未决定按哪个时间。建议页面提供切换，默认「注销发生时间」：

| 维度 | 回答的问题 | 优点 | 缺点 | 适用 |
| --- | --- | --- | --- | --- |
| **注销发生时间**（默认） | 每个月新出现多少快闪型注销？ | 不受「最近新办企业还在观察期」影响；事件发生在哪个月就算哪个月 | 看不出比例 | 监控、预警 |
| **新办申请时间（起始）** | 某个月新办的这批企业，最终有多少成为快闪型？ | 可以算快闪率，能比较批次质量 | 最近几个月还在观察期，快闪率偏低 | 评估、复盘 |

事件日期取判定依据里**较早的**注销日期。「新办申请时间」视图要同时展示「观察期内」，避免把最近几个月误读成改善。

### 3.3 三异企业

**定义**：新办申请单审核时，N-C08 的企查查核验结果中，**经营异常、失信核查、被执行核查任意一项有记录**。

- 经营异常只算「未移出」的记录（采集时已过滤）。
- 登记状态为注销**不属于三异**，在快闪型里统计。
- 类型可多选筛选：经营异常 / 失信核查 / 被执行核查；一张申请单可以同时命中多类。

**每张申请单用哪次核验**：取该申请单所有审核中，**最近一次「可用」的 N-C08 证据**。可用 = 三项核查全部 `complete` 为真，或任意一项命中。这样后来一次未调用企查查的批量审核不会覆盖之前的结果。

**统计口径**（页面可切换）：

- **按申请单**（默认）：每张申请单一条，按申请时间归属月份。
- **按企业（去重）**：同一信用代码只算一次，取其已核验申请单中申请时间最晚的一张。

**未核验**：没有可用证据的申请单不进入三异统计，也不算「正常」。页面必须显示核验覆盖率 = 已核验申请单 ÷ 范围内新办申请单，覆盖低于 50% 时用警示色。

**时间**：按新办申请单的申请时间。

---

## 4. 数据库设计

### 4.1 总体原则

- 衍生表放进 **`audit_v2.db`**（`system_db_path`）：沿用 `review_outcomes` 的「衍生表 + 回填」模式（F10），使用现有 `schema_migrations`，不新增数据库文件，不修改任何已有表。
- 业务库和企业库只读。写入由 Web 进程单写。
- 所有衍生表**可随时从源数据重建**。重建必须幂等。
- 日期统一存 `TEXT`：时间戳用 ISO 8601；日期用 `YYYY-MM-DD`。判定一律先取日期再比较。
- 命名统一前缀：企业维度用 `company_*`、`enterprise_*`，三异用 `three_anomaly_*`，设置用 `risk_*`。

### 4.2 表结构（已在真实审核库结构上执行验证建表语句）

```sql
-- ① 设置（键值，JSON）
CREATE TABLE IF NOT EXISTS risk_analysis_settings (
  key         TEXT PRIMARY KEY,
  value_json  TEXT NOT NULL,
  updated_at  TEXT NOT NULL,
  updated_by  TEXT NOT NULL DEFAULT ''
);

-- ② 衍生表刷新状态（判断是否过期）
CREATE TABLE IF NOT EXISTS risk_refresh_state (
  name         TEXT PRIMARY KEY,      -- company_card_timeline | company_cancellations | enterprise_status_facts | three_anomaly_facts
  fingerprint  TEXT NOT NULL,         -- 源数据指纹，见 6.2
  row_count    INTEGER NOT NULL,
  refreshed_at TEXT NOT NULL,
  duration_ms  INTEGER NOT NULL DEFAULT 0
);

-- ③ 企业新办时间线（每企业一行，来自业务库）
CREATE TABLE IF NOT EXISTS company_card_timeline (
  credit_code            TEXT PRIMARY KEY,
  company_name           TEXT NOT NULL DEFAULT '',
  first_apply_at         TEXT NOT NULL,      -- 最早一次新办办卡的申请时间
  latest_apply_at        TEXT NOT NULL,      -- 最新一次 = 快闪起始时间
  latest_application_no  TEXT NOT NULL,
  latest_card_types      TEXT NOT NULL DEFAULT '',   -- 如 'LEGAL,OPERATOR'
  latest_card_nos_json   TEXT NOT NULL DEFAULT '[]', -- 最新申请涉及的卡号（法人卡+操作员卡）
  application_count      INTEGER NOT NULL,
  computed_at            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cct_latest ON company_card_timeline(latest_apply_at);

-- ④ 企业注销申请单（来自业务库的 CANCEL 业务）
CREATE TABLE IF NOT EXISTS company_cancellations (
  application_no     TEXT PRIMARY KEY,
  credit_code        TEXT NOT NULL,
  company_name       TEXT NOT NULL DEFAULT '',
  application_status TEXT NOT NULL,
  applied_at         TEXT,                  -- 申请时间
  cancel_card_at     TEXT,                  -- 注销卡时间（cancellation_time）
  cancel_at          TEXT,                  -- 判定用注销时间 = COALESCE(cancel_card_at, 按设置回退 applied_at)
  cancel_time_source TEXT NOT NULL,         -- CANCEL_CARD_TIME | APPLICATION_TIME | NONE
  card_nos_json      TEXT NOT NULL DEFAULT '[]',
  computed_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cc_credit ON company_cancellations(credit_code, cancel_at);

-- ⑤ 企业登记状态事实（来自 enterprise_cache.db 的 enterprise_profiles）
CREATE TABLE IF NOT EXISTS enterprise_status_facts (
  credit_code          TEXT PRIMARY KEY,
  company_name         TEXT NOT NULL DEFAULT '',
  status_raw           TEXT NOT NULL DEFAULT '',
  is_cancelled         INTEGER NOT NULL DEFAULT 0,   -- 按 enterprise_risk 的正则：注销 / 注销（…）
  qcc_cancel_at        TEXT,                         -- RevokeInfo.CancelDate，规范化为 YYYY-MM-DD
  qcc_revoke_at        TEXT,                         -- RevokeInfo.RevokeDate，仅展示
  cancel_date_missing  INTEGER NOT NULL DEFAULT 0,   -- 已注销但无注销日期
  fetched_at           TEXT NOT NULL DEFAULT '',     -- profile_fetched_at；空 = 从未成功获取
  last_attempt_at      TEXT NOT NULL DEFAULT '',
  last_attempt_complete INTEGER NOT NULL DEFAULT 0,
  computed_at          TEXT NOT NULL
);

-- ⑥ 三异事实（每张申请单一行：取最近一次可用的 N-C08 证据）
CREATE TABLE IF NOT EXISTS three_anomaly_facts (
  business_type        TEXT NOT NULL,
  application_no       TEXT NOT NULL,
  credit_code          TEXT NOT NULL,
  company_name         TEXT NOT NULL DEFAULT '',
  application_time     TEXT,
  audit_id             TEXT NOT NULL,       -- 证据来自哪次审核，用于「查看详情」跳转
  check_id             TEXT NOT NULL DEFAULT '',
  checked_at           TEXT NOT NULL,       -- evidence.queried_at（UTC）
  abnormal_hit         INTEGER NOT NULL,  abnormal_count   INTEGER NOT NULL,  abnormal_complete   INTEGER NOT NULL,
  dishonest_hit        INTEGER NOT NULL,  dishonest_count  INTEGER NOT NULL,  dishonest_complete  INTEGER NOT NULL,
  enforcement_hit      INTEGER NOT NULL,  enforcement_count INTEGER NOT NULL, enforcement_complete INTEGER NOT NULL,
  is_three_anomaly     INTEGER NOT NULL,    -- 三项任一 hit
  verified             INTEGER NOT NULL,    -- is_three_anomaly 或 三项全部 complete
  updated_at           TEXT NOT NULL,
  PRIMARY KEY (business_type, application_no),
  FOREIGN KEY (audit_id) REFERENCES audit_results(audit_id)
);
CREATE INDEX IF NOT EXISTS idx_taf_time   ON three_anomaly_facts(application_time);
CREATE INDEX IF NOT EXISTS idx_taf_hit    ON three_anomaly_facts(is_three_anomaly, application_time);
CREATE INDEX IF NOT EXISTS idx_taf_credit ON three_anomaly_facts(credit_code);
```

补查任务表见第 8 章（第三期，可后做）。

### 4.3 设计取舍说明

| 决定 | 原因 |
| --- | --- |
| 快闪型**不物化判定结果**，只物化时间线、注销单、企业状态三张事实表 | 阈值和起点是用户可变参数，物化会失效；14,044 家企业的判定在 Python 里毫秒级，且规则要单元测试 |
| 三异物化到每张申请单 | 证据在 `audit_rule_findings.evidence_json` 里，统计时反复解析 JSON 太慢；解析一次落成列 |
| 三异不单独存证据明细 | 详情复用现有审核详情（审核快照里已有完整记录），表里只存 `audit_id` |
| `credit_code` 单独成列 | F9：审核表没有该列，从 `result_json` 取出落库后才能按企业去重 |
| 不在 `enterprise_profiles` 上加列 | 不改现有表；`enterprise_status_facts` 是它的衍生副本，随时可重建 |

---

## 5. 数据构建逻辑

### 5.1 `company_card_timeline`

来源：业务库 `applications`（`business_type='NEW'`，`status IN new_card_statuses`，`credit_code<>''`）。

```
对每个 credit_code：
  first_apply_at       = MIN(application_time)
  latest_apply_at      = MAX(application_time)
  latest_application_no= 取 latest_apply_at 对应的申请单（并列取申请单号较大者）
  latest_card_types    = 该申请单 requested_card_types
  latest_card_nos_json = 该申请单的法人卡号 + 全部操作员卡号（application_people.card_no / record_json）
  application_count    = COUNT(*)
没有 application_time 的申请单不参与（无法确定起始）。
```

### 5.2 `company_cancellations`

来源：业务库 `applications`（`business_type='CANCEL'`）。`cancel_card_at` 取 `record_json.cancellation_time`；`cancel_at` 按 `cancel_time_fallback` 决定是否回退到申请时间，并写入 `cancel_time_source`。卡号取 `legal_card_no`、`operator_card_no`、`operators[].card_no`。

### 5.3 `enterprise_status_facts`

来源：`enterprise_cache.db.enterprise_profiles`。

```
status_raw      = registration_status
is_cancelled    = 状态去空白后匹配  ^注销(?:[（(].*[）)])?$     （与 enterprise_risk.py 同一个正则，复用不要重写）
qcc_cancel_at   = profile_json.RevokeInfo.CancelDate  规范化为 YYYY-MM-DD（兼容 "2026-05-30"、"2026-05-30 00:00:00"、空串、None）
qcc_revoke_at   = profile_json.RevokeInfo.RevokeDate  同上
cancel_date_missing = is_cancelled AND qcc_cancel_at 为空
fetched_at      = profile_fetched_at
```

> 注意：目前 `profile_json.RevokeInfo` 在存续企业里是空对象；**注销企业的实际返回格式还没有真实样本**，见第 13 章。解析必须容忍字段缺失、类型不对、日期格式不一致，解析失败按「日期缺失」处理，不得抛异常。

### 5.4 `three_anomaly_facts`

**增量（审核入库时）**：在 `AuditStore.save_audit` 的同一事务里，紧跟 `outcomes.save_dimensions(connection, result)` 之后调用 `three_anomaly.save_fact(connection, result)`（参考 F10）。

```
1. 只处理 business_type='NEW' 的审核。
2. 在 result.rule_results 里找 rule_id='N-C08' 的 evidence，取 evidence_type='enterprise_risk' 的那一项。找不到就返回。
3. 解析：
   对 abnormal / dishonest / enforcement：hit=bool(sec.hit)，count=len(sec.records)，complete=bool(sec.complete)
   is_three_anomaly = 任一 hit
   verified         = is_three_anomaly OR 三项 complete 全为真
4. 不可用（verified=0）的证据：不写入，也不覆盖已有行。
5. 可用证据写入前与已有行比较：只在 checked_at 更新（或没有已有行）时覆盖。
   —— 这保证：后来一次不带企查查的批量审核，不会覆盖更早的企查查结果。
6. credit_code 取 result.unified_social_credit_code；application_time、company_name 取 result。
```

**回填**：在 `AuditStore._initialize` 里 `outcomes.initialize(...)` 之后增加一次回填，逻辑照抄 `initialize` 对 `audit_outcomes` 的写法：对每张 NEW 申请单，按 `created_at` 升序遍历其所有审核，依次应用上面第 2–6 步，最终保留最新的可用证据。用 `schema_migrations` 记录 `risk-analytics-three-anomaly-v1`，回填只做一次。

已在真实审核库的 5 条 N-C08 记录上验证了解析：2 条命中（失信 1 条、被执行 6 条），3 条核验完整且无风险；同一张申请单审核了 2 次，因此「每张申请单一行」的覆盖规则是必要的。

### 5.5 刷新编排

- 新增 `RiskAnalyticsService`，负责三张事实表（③④⑤）的重建，对外 `ensure_fresh()` 与 `rebuild(names)`。
- **懒刷新**：每个 API 请求先调用 `ensure_fresh()`：用 6.2 的指纹对比 `risk_refresh_state`，变了才重建对应表。重建加进程内锁，避免并发重复重建；重建期间旧数据仍可读（事务内整表替换）。
- **主动失效**：`EnterpriseProfileStore.save`（`enterprise_profiles.py` 第 42 行）成功提交后，让 `enterprise_status_facts` 对应企业失效（或直接 upsert 该企业一行）。
- 提供 `POST /api/risk-analytics/refresh` 供管理员手动全量重建。
- 14,044 家企业全量重建应在数秒内完成；若实测超过 5 秒，改为按变更的信用代码增量重建。

### 5.6 指纹

| 衍生表 | 指纹 |
| --- | --- |
| `company_card_timeline`、`company_cancellations` | 业务库 `business_state.revision` + 当前 `new_card_statuses` / `cancel_*` 设置的哈希 |
| `enterprise_status_facts` | `enterprise_profiles` 的 `COUNT(*)`、`MAX(last_attempt_at)` |
| `three_anomaly_facts` | 不需要指纹（入库时增量维护 + 一次回填） |

---

## 6. 后端 API 设计

新增包 `src/card_audit/risk_analytics/`，路由前缀 `/api/risk-analytics`，在 `main.py` 里与其他路由一起 `include_router`。所有接口沿用现有登录保护。

### 6.1 模块划分

| 文件 | 职责 |
| --- | --- |
| `risk_analytics/store.py` | 建表（4.2）、`schema_migrations` 迁移、设置读写 |
| `risk_analytics/builders.py` | 5.1–5.3 的重建函数（输入：数据源 / 企业库连接；输出：写衍生表） |
| `risk_analytics/flash.py` | 快闪判定纯函数 `classify()`（附录 A）、汇总、趋势、分布、列表查询 |
| `risk_analytics/three_anomaly.py` | `parse_evidence()`、`save_fact()`、回填、汇总、趋势、列表 |
| `risk_analytics/service.py` | `RiskAnalyticsService`：`ensure_fresh`、`rebuild`、覆盖率 |
| `risk_analytics/api.py` | 路由与参数校验 |

接入点（只做最小改动）：`store.py` 两处调用、`enterprise_profiles.py` 一处失效回调、`main.py` 注册路由、数据源增加一个只读方法 `application_time_counts(...)`（见 6.5）。

### 6.2 通用参数

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `since` | `date` | 快闪分析起点；缺省取设置值 |
| `threshold_days` | int，1–720 | 快闪阈值；缺省取设置值；非法返回 422 |
| `date_from`、`date_to` | `date` | 三异的申请时间范围；`date_from > date_to` 返回 422 |
| `page`、`page_size` | int | 默认 1 / 10，`page_size` 最大 200 |

### 6.3 快闪型企业

| 方法与路径 | 说明 |
| --- | --- |
| `GET /flash/summary` | 汇总卡片 + 覆盖率 |
| `GET /flash/trend?basis=cancel\|start` | 趋势 |
| `GET /flash/distribution` | 间隔分布直方图 |
| `GET /flash/companies?state=&source=&q=&sort=&page=&page_size=` | 企业明细 |
| `GET /flash/companies/{credit_code}` | 单企业时间线与判定过程 |
| `GET /flash/companies/export` | Excel 导出（沿用现有 `exports.py` 风格） |

`/flash/summary` 响应示例：

```json
{
  "params": {"since": "2026-01-01", "threshold_days": 180, "today": "2026-12-07"},
  "scope_companies": 962,
  "counts": {"flash": 70, "late": 4, "normal": 147, "observing": 476, "unverified": 265, "anomaly": 0},
  "flash_sources": {"cancel_order_only": 11, "qcc_only": 20, "both": 39},
  "decidable": 221,
  "flash_rate": 0.317,
  "coverage": {
    "qcc_checked": 355, "qcc_checked_rate": 0.369,
    "with_cancel_order": 111,
    "rate_reliable": false, "rate_min_coverage": 0.6
  }
}
```

`/flash/trend` 响应：`basis=cancel` 返回 `[{"month":"2026-04","flash":9}]`；`basis=start` 返回每月 `{"month","flash","late","normal","observing","unverified","anomaly","flash_rate"}`。月份从 `since` 所在月到当月，缺失月补 0。

`/flash/distribution`：返回 `bin_width`、`bins:[{"from":0,"to":14,"count":3,"is_flash":true}]`、`threshold_days`。桶宽随阈值自动选取（≤60 天 10、≤120 天 15、≤240 天 30，其余 60），范围 0 至 2×阈值。

`/flash/companies` 每行：

```json
{
  "credit_code": "9142…", "company_name": "…",
  "start_at": "2026-03-02", "start_application_no": "G6…", "card_types": ["LEGAL","OPERATOR"],
  "cancel_order": {"application_no": "G6…", "at": "2026-04-20", "source": "CANCEL_CARD_TIME", "status": "已处理"},
  "qcc": {"checked": true, "status": "注销", "cancel_at": "2026-05-02", "fetched_at": "2026-12-01", "cancel_date_missing": false},
  "gap_days": 50, "sources": ["CANCEL_ORDER","QCC"], "state": "FLASH", "unverified_reason": null
}
```

`state` 取值：`FLASH | OBSERVING | UNVERIFIED | LATE | NORMAL | ANOMALY`；`unverified_reason`：`NOT_CHECKED | CHECKED_BEFORE_WINDOW_END | CANCEL_DATE_MISSING`。

实现要点：先用一条 SQL 取出范围内企业及其候选注销单与企业状态（`company_card_timeline LEFT JOIN enterprise_status_facts`，注销单按企业分组一次查出），再在 Python 里逐企业调用 `classify()`（附录 A）。

```sql
SELECT t.credit_code, t.company_name, t.latest_apply_at, t.latest_application_no,
       t.latest_card_types, t.latest_card_nos_json,
       s.is_cancelled, s.qcc_cancel_at, s.cancel_date_missing, s.fetched_at, s.status_raw
FROM company_card_timeline t
LEFT JOIN enterprise_status_facts s USING (credit_code)
WHERE date(t.latest_apply_at) >= date(:since);

SELECT * FROM company_cancellations
WHERE credit_code IN (...) AND cancel_at IS NOT NULL;      -- 或整表读入后按企业分组
```

### 6.4 三异企业

| 方法与路径 | 说明 |
| --- | --- |
| `GET /three-anomaly/summary` | 汇总 + 覆盖率 |
| `GET /three-anomaly/trend` | 按申请月份、按类型的趋势 |
| `GET /three-anomaly/applications?mode=app\|company&types=&q=&page=&page_size=` | 明细 |
| `GET /three-anomaly/applications/{application_no}` | 返回 `audit_id` 与三类记录条数，详情由前端调用现有 `GET /api/audits/{audit_id}` 展示 |
| `GET /three-anomaly/applications/export` | Excel 导出 |

`types` 为逗号分隔的 `abnormal,dishonest,enforcement`，缺省 = 任一类型；多选取并集。

`/three-anomaly/summary` 响应示例：

```json
{
  "params": {"date_from": "2026-01-01", "date_to": "2026-12-07"},
  "total_applications": 3120,
  "verified": 755, "unverified": 2365, "coverage_rate": 0.242,
  "three_anomaly_applications": 129, "three_anomaly_companies": 129,
  "by_type": {"abnormal": 74, "dishonest": 31, "enforcement": 52},
  "multi_type": 13,
  "overlap": {"only_abnormal": 61, "only_dishonest": 12, "only_enforcement": 39, "two": 14, "three": 3}
}
```

`total_applications` 通过数据源的 `application_time_counts(...)`（6.5）取得，不跨库联表。

### 6.5 设置、刷新、补查

| 方法与路径 | 说明 |
| --- | --- |
| `GET /settings`、`PUT /settings` | 读写 3.1 的参数；`PUT` 校验取值范围，写 `updated_by` |
| `GET /status` | 各衍生表的 `refreshed_at`、`row_count`、是否过期；注销单条数、企查查覆盖 |
| `POST /refresh` | 全量重建三张事实表（返回耗时与行数） |
| `POST /enterprise-checks`、`GET /enterprise-checks/{job_id}`、`POST /enterprise-checks/{job_id}/cancel` | 补查任务，见第 8 章（第三期） |

数据源新增只读方法（`SpiderApplicationDataSource` 实现，其他数据源走通用回退）：

```
application_time_counts(business_type, statuses, date_from, date_to) -> int
```

### 6.6 错误处理

| 情况 | 响应 |
| --- | --- |
| 参数非法 | 422，中文提示（沿用现有风格，如「开始日期不能晚于结束日期」） |
| 衍生表为空（从未重建 / 无数据） | 200，计数为 0，并带 `coverage` 说明；**不要 500** |
| 重建失败 | 500 并保留旧数据；`/status` 里记录失败原因 |
| 未配置企查查 | 补查接口返回 409，提示先到「设置」里配置 |

---

## 7. 业务分析部分（重构）

沿用 `preview/analytics-proposal.html` 的结构，并采用 **2026-12-07 的口径更正**（已在项目代码中落地）：

1. **去掉「成功办理」（已处理 + 制卡中）。** `制卡中` 只有新办业务才有，其他业务没有，跨业务合并没有意义。统一只按申请单状态「已处理」统计。
2. **「日均申请」改为「今日申请」。** 只统计今天（北京时间）申请时间落在当天的申请单（六种业务状态），按业务拆分；不受趋势筛选影响。日均没有意义，不再提供。
3. **趋势**：每月两根柱，申请量与「已处理」（浅色）。选「全部业务」时，每根柱按四个业务堆叠着色：新办蓝 `#175cd3`、补办青 `#0b9488`、注销橙 `#d98b23`、变更紫 `#8b62c7`（与总览数字、构成环使用同一套颜色）；选单一业务时只用该业务的颜色。
4. **行业、地区**里原来的「成功办理」列与提示一律改为「已处理」。

业务总览保留：申请总量（四色堆叠条）、已处理（数量与占比）、今日申请（按业务拆分），以及「分业务明细」表（业务、申请量、已处理、已处理占比、今日申请）。**「高风险」「审核覆盖」「待核验」「需复审」从业务总览中移走**，改放风险总览。

接口字段变化（`/api/analytics`，后端已实现）：`overview[].success`、`daily_average`、`days` 删除，新增 `today_applications`；`trend[]`、`regions[]`、`other_provinces`、`unresolved_region`、`industries[]`、`totals` 里的 `success` 统一改名为 `processed`（仅「已处理」）；`trend[]` 新增 `by_business`（四个业务各自的 `applications` 与 `processed`，各业务之和等于当月总数）；`definitions` 里 `success_statuses` 换成 `processed_status`，`daily_average` 换成 `today_applications`。

后端可先不动（`/api/analytics` 继续返回完整数据）。前述分析中提出的后端瘦身（去掉 `composition`、`definitions`，按 `view` 参数分视图返回，报告接口复用统计结果）作为**独立的可选任务**，不阻塞风险分析。

---

## 8. 补查企业状态（第三期，受控的付费调用）

动机：没有补查，两项统计的覆盖率会长期很低（2.3 节）。

原则：

- **绝不自动批量调用**企查查（接口按次收费）。只能由管理员在页面上手动创建任务，并设置**调用次数上限**。
- 任务按优先级处理：① 有注销申请单的企业；② 近期新办的企业；③ 已命中三异的企业。超出上限的留待下次。
- 页面在创建前展示：待补查企业数、每家预计调用次数、预计总调用次数、上限，并有收费提示。

两种补查：

| 类型 | 调用 | 每家调用次数 | 写入 |
| --- | --- | --- | --- |
| 快闪：企业登记状态 | 只调 2001 | 1 | 只更新 `enterprise_profiles`（状态、注销日期、`profile_fetched_at`），并刷新 `enterprise_status_facts` |
| 三异：企业风险 | 2001 + 739 + 740 + 741（含分页） | ≥ 4 | 沿用 `EnterpriseRiskService.check`，写 `enterprise_check_runs` |

**三异补查的口径限制**：补查产生的是「企业最新状态」，不是某张申请单审核时的状态，不能写成该申请单的 `three_anomaly_facts`（那会违背 3.3 的定义）。第一版建议：三异补查只用于**让下一次审核更便捷**（缓存预热）或另设「按企业最新状态」的口径，由用户另行决定；**第一版先只做快闪的登记状态补查**。

补查任务表（沿用 `batch_jobs` 的风格，存 `audit_v2.db`）：

```sql
CREATE TABLE IF NOT EXISTS enterprise_check_jobs (
  job_id TEXT PRIMARY KEY, kind TEXT NOT NULL,            -- REGISTRATION | FULL
  status TEXT NOT NULL,                                    -- PENDING | RUNNING | COMPLETED | CANCELLED | FAILED
  scope_json TEXT NOT NULL, max_calls INTEGER NOT NULL,
  used_calls INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0, completed INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS enterprise_check_job_items (
  job_id TEXT NOT NULL, credit_code TEXT NOT NULL, priority INTEGER NOT NULL,
  status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', finished_at TEXT,
  PRIMARY KEY (job_id, credit_code),
  FOREIGN KEY (job_id) REFERENCES enterprise_check_jobs(job_id)
);
```

实现约束：不得绕过现有 `enterprise_cache` 的 TTL 与调用日志；失败不自动重试收费接口；任务可取消；进程重启后未完成的任务标记为「已中断」（参考批量审核的做法）。

---

## 9. 前端设计

### 9.1 页面结构

侧栏「业务分析」改名「数据分析」（`data-view="businessStats"` 可保持不变，减少改动；只改文字）。页面固定一屏，内容区内部滚动，与规则清单、风险名单页面一致。

```
头部：[业务分析 | 风险分析 (红色角标=快闪+三异企业数)]                    [生成分析报告]
二级标签（下划线式）
  业务分析：总览 | 趋势 | 地区 | 行业
  风险分析：风险总览 | 快闪型企业 | 三异企业
筛选条（随标签变化，总览类页面不显示）
内容区（可滚动）
右侧抽屉：分析报告 / 企业详情 / 申请单详情
```

### 9.2 各页面要点（以预览页为准）

**风险总览**：4 张卡片——高风险申请单、审核覆盖、快闪型企业（可点击跳转）、三异企业（可点击跳转）；下方「分业务审核结果」表（已审核、审核覆盖、高风险、待核验、需复审、已人工复核）；一行口径说明。

**快闪型企业**：
- 筛选条：分析起点（今年以来 / 近 6 个月 / 近 3 个月 / 起始月 + 日期框）、快闪阈值（− / 数字 / + 步进，预设 30/60/90/180/365）、「保存为默认」。
- 覆盖条：企查查核验覆盖率（覆盖低于 60% 变警示色）、有注销单企业数、待核验企业数、「补查企业状态…」按钮。
- 4 张卡片：快闪型企业（含注销单 / 企查查 / 两者拆分）、快闪率（覆盖不足时加「覆盖不足 · 仅供参考」标签）、观察期内、待核验。
- 趋势与分布：时间维度切换（注销发生时间 / 新办申请时间）；间隔分布直方图，红色为小于阈值，红色虚线为阈值。
- 企业明细：状态筛选（快闪型 / 观察期内 / 待核验 / 已注销·超阈值 / 数据异常 / 全部，带数量）、判定依据（全部 / 注销单 / 企查查 / 两者）、搜索、分页、导出。每行的「详情」打开右侧抽屉：时间线（新办申请 → 起始 → 注销申请单 → 企查查状态）和判定过程（逐项列出「日期 − 起始 = N 天，是否小于阈值」）。
- 口径说明块。

**三异企业**：
- 筛选条：申请时间（快捷 + 日期范围）、统计口径（按申请单 / 按企业去重）。
- 覆盖条：核验覆盖率、已核验 / 未核验张数、「补查未核验申请单…」。
- 4 张卡片：三异申请单、三异企业（去重）、同时命中多类、类型分布。
- 趋势（按申请月份，按类型堆叠）与「类型交叉」（仅某类、命中两类、命中三类）。
- 明细：类型多选芯片（任一类型 / 经营异常 / 失信核查 / 被执行核查，带数量）、搜索、分页、导出。「详情」抽屉展示审核时的企查查快照，并有「打开新办审核详情」按钮，调用现有 `openAuditDetail(auditId)`。

### 9.3 文件改动建议

| 文件 | 改动 |
| --- | --- |
| `static/index.html` | 重写 `#businessStatsView`：头部（部分切换 + 报告按钮）、二级标签、筛选条容器、内容区、抽屉、补查弹窗。保留 `data-view="businessStats"` |
| `static/charts.js` | 保留业务分析的渲染；`renderBusinessStats` 按二级标签拆分；去掉「查询」按钮的重复触发 |
| 新增 `static/risk.js` | 风险分析前端：状态、请求、渲染、事件。通过 `api()`（`app.js`）调用后端；不得直接 `fetch` |
| `static/workspace.css` | 追加样式：部分切换、下划线标签、覆盖条、状态胶囊、抽屉、时间线、堆叠色条。沿用已有变量与风险胶囊配色（浅红 `#fdeceb`/`#d64545`、浅橙 `#fff3e4`/`#b06f22`、浅蓝 `#eaf2ff`/`#2f62d9`） |
| `static/app.js` | `setView('businessStats')` 里调用新的入口；加载 `risk.js`（`index.html` 里 `<script defer>`，递增缓存版本号） |

### 9.4 前端行为约束

- 所有数据用 `escapeHtml` 转义；企业名称、证据字段不得直接拼进 HTML。
- 请求竞态：沿用项目的序号守卫模式（参考 `statisticsSequence`、`historyLoadSequence`）。
- 阈值、日期、搜索输入防抖 250 ms；输入过程中不得因重绘丢焦点（先局部更新再重绘，或重绘后恢复焦点）。
- 加载中、空数据、接口失败三种状态都要有明确提示；**空结果必须同时展示覆盖率**，不得只显示「0」。
- 阈值范围 1–720，非法值回退并提示。
- 窄屏（< 1250 px）卡片两列、双栏变单栏；内容区内部滚动。
- 颜色沿用审核页风险胶囊配色，不新增色系。

---

## 10. 边界情况

| 情况 | 处理 |
| --- | --- |
| 企业没有信用代码 | 不进入快闪；三异里 `credit_code` 为空，按企业去重时单独成组并提示 |
| 申请单没有 `application_time` | 不参与快闪起始；三异不进入时间统计 |
| 注销日期早于起始日期 | 注销单：忽略（视为更早的卡）；企查查：`ANOMALY`，不计快闪 |
| 企查查已注销但无日期 | `UNVERIFIED`（`CANCEL_DATE_MISSING`），列入数据质量计数 |
| 企查查日期格式不一 | 解析容忍多种格式，失败按日期缺失 |
| 同一天新办和注销 | 间隔 0 天，计为快闪 |
| 阈值 = 间隔 | 不算快闪（严格小于） |
| 观察期刚结束 | 起始至今恰好等于阈值时，不再是观察期；再有注销也不可能小于阈值 |
| 多条注销单 | 取不早于起始日的最早一条 |
| 企业后来又新办 | 起始时间前移到最新一次，之前的注销单被忽略 |
| 同一申请单审核多次 | `three_anomaly_facts` 只保留最近一次可用证据 |
| 证据三项里有一项未完成且无命中 | 不可用，不写入，计入未核验 |
| 证据三项里有命中、其他项未完成 | 可用，三异成立；未完成的类型不计数 |
| 企业状态是「吊销，未注销」 | 不算注销；只展示 |
| 数据源非 spider（Excel / 数据库） | 衍生表构建走 `get_all_for_analysis` 回退；功能降级但不报错 |

---

## 11. 测试方案

遵循项目现状：后端 pytest，前端用 Node `vm` 加载 `management.js` / `app.js` 做渲染断言（参考 `tests/test_frontend_presentations.py`）。

**后端单元测试**
- `flash.classify()`：附录 A 的 17 个用例全部落成 pytest；另加参数化的阈值边界（`T-1`、`T`、`T+1`）、起点边界（起始日 = `since`）、卡片匹配三种模式。
- 构建器：`company_card_timeline` 的最新申请取值与并列处理；`company_cancellations` 的时间回退；`enterprise_status_facts` 的 `RevokeInfo` 解析（正常、缺失、字符串日期多种格式、`None`、非字典）。
- `three_anomaly.parse_evidence()`：用 `tests` 里已有的企业证据构造器（参考 `tests/test_enterprise_risk.py`）覆盖命中 / 未命中 / 未完成 / 已移出异常 / 仅登记状态为注销（不是三异）。
- `save_fact`：后来一次无企查查的审核不覆盖旧证据；较新的可用证据覆盖较旧的；回填幂等。

**后端集成测试**（参考 `tests/test_api.py` 的写法；注意现有接口需要先 `POST /api/auth/login`）
- 每个新接口：正常、参数非法 422、衍生表为空 200、分页、导出。
- 设置：读写与取值范围。
- `ensure_fresh`：源数据变化后自动重建；未变化不重建。

**前端测试**
- 渲染函数：覆盖率警示、快闪率「仅供参考」标签、空状态、转义（企业名含 `<script>`）、状态与来源筛选、阈值非法回退。
- 请求竞态：先后两次请求，旧响应不能覆盖新结果。

**回归**：运行全量测试，与改动前的失败清单对比，**不得新增失败**。在未修改的 `HEAD` 上已有 81 个失败，与本功能无关；统计失败信息，绝大多数表现为接口返回 401（需要登录）或由此引起的键缺失，少数原因未逐个核查。

**验收用数据**：用合成数据库（不得写入生产库）构造覆盖全部 8 种状态的企业；三异构造命中 / 未命中 / 未完成 / 多次审核的申请单。

---

## 12. 性能与容量

- 规模：14,044 家企业，14,580 张新办申请单；三异最多同量级。
- 衍生表全量重建应在数秒内；API 查询只读衍生表，单次应在 200 ms 内（不含导出）。
- 快闪列表在 Python 里判定后分页；若企业数增长到十万级，把判定下推为 SQL `CASE` 并在 `(latest_apply_at)` 索引上过滤。
- SQLite 使用 WAL；重建在一个事务里整表替换。

---

## 13. 待确认事项

| # | 问题 | 为什么重要 | 建议的确认方式 |
| --- | --- | --- | --- |
| Q1 | **企查查对已注销企业的 `RevokeInfo.CancelDate` 实际返回什么格式？** | 目前库里只有存续企业，没有注销企业样本；解析逻辑和「日期缺失」的占比取决于它 | 第一期开发前，对 1–2 家已知注销的企业各调用一次 2001（共 2 次调用），把返回保存到 `data/qcc_official_fields/` 同类目录，据此写解析和测试 |
| Q2 | 注销申请单是否带 `cancellation_time` 与卡号？ | 决定注销单来源的精度和 `AUTO` 卡片匹配是否可用；接口文档说本地样本未填充 | 先开启「注销」业务的采集，取一批样本再确认 |
| Q3 | 注销单「已处理」是否就代表该卡已注销？ | 影响 `cancel_statuses` 默认值 | 向业务方确认状态含义 |
| Q4 | 快闪率分母（已满观察期且可判定）是否符合业务预期？ | 决定快闪率口径 | 本方案按 3.1 实现；用户确认后固化 |
| Q5 | 三异「按企业」口径取哪张申请单代表企业？ | 影响按时间的归属 | 默认取已核验申请单中申请时间最晚的一张 |
| Q6 | 三异补查是否需要？口径怎么定？ | 见第 8 章，会改变「审核时」的定义 | 第一版不做，待用户决定 |
| Q7 | 是否需要把「吊销」也纳入快闪？ | 目前明确只算「注销」 | 默认不纳入，仅展示 |
| Q8 | 默认「分析起点」用「近 12 个月」还是固定日期？ | 决定初次打开页面看到的内容 | 默认近 12 个月，可保存为默认 |
| Q9 | 快闪起始时间里，`制卡中`（卡还在制作）是否算「已办卡」？ | 决定 `new_card_statuses` 的默认值；默认含 `已处理` 与 `制卡中` | 与业务方确认；若不算，改为只含 `已处理` |

---

## 14. 分期与验收

| 期 | 内容 | 验收 |
| --- | --- | --- |
| **P0 准备** | 确认 Q1、Q2 的样本；决定 Q3–Q8 | 样本入库，测试夹具齐备 |
| **P1 三异企业** | `three_anomaly_facts`（入库钩子 + 回填）、三异 4 个接口、前端三异页、风险总览中的三异卡片 | 对合成数据的统计与 SQL 手算一致；真实库回填后与 `audit_rule_findings` 的 N-C08 命中数一致；前端测试通过；无新增失败测试 |
| **P2 快闪型企业** | 三张事实表 + 构建器 + `classify` + 快闪接口 + 前端快闪页 + 设置 | 17 个边界用例通过；覆盖率与快闪率标记正确；`ensure_fresh` 行为正确 |
| **P3 补查** | 快闪的登记状态补查任务 + 弹窗 | 上限生效、可取消、不绕过缓存与日志；不发生自动调用 |
| **P4 业务分析重构** | 按 `analytics-proposal.html` 重构业务分析；可选的后端瘦身 | 业务分析各页功能与原来一致；旧接口兼容 |

---

## 附录 A：快闪判定参考实现（已验证）

下列代码已用 17 个边界用例验证（全部通过）。开发时作为 `risk_analytics/flash.py` 的起点，**保持规则不变**。

```python
from dataclasses import dataclass
from datetime import date, timedelta
import json

def d(v):
    return date.fromisoformat(str(v)[:10]) if v else None

@dataclass
class Params:
    since: date
    threshold_days: int
    today: date
    cancel_statuses: tuple = ('已处理',)
    card_match: str = 'AUTO'          # AUTO | COMPANY | STRICT

def pick_cancel(timeline, cancels, p):
    """选出与“最新新办申请”对应、且不早于起始日的最早一次注销。"""
    start = d(timeline['latest_apply_at'])
    new_cards = set(json.loads(timeline['latest_card_nos_json'] or '[]'))
    best = None
    for c in cancels:
        if c['application_status'] not in p.cancel_statuses or not c['cancel_at']:
            continue
        at = d(c['cancel_at'])
        if at < start:
            continue                                   # 更早的卡被注销，与最新新办无关
        cards = set(json.loads(c['card_nos_json'] or '[]'))
        if p.card_match != 'COMPANY' and cards and new_cards and not (cards & new_cards):
            continue                                   # 注销单写明了卡号，且不是最新新办的卡
        if p.card_match == 'STRICT' and not (cards & new_cards):
            continue
        if best is None or at < best:
            best = at
    return best

def classify(timeline, cancels, status, p):
    start = d(timeline['latest_apply_at'])
    gaps, anomaly = [], False
    cancel_at = pick_cancel(timeline, cancels, p)
    if cancel_at:
        gaps.append(('CANCEL_ORDER', (cancel_at - start).days, cancel_at))
    checked = bool(status and status['fetched_at'])
    cancelled = checked and bool(status['is_cancelled'])
    if cancelled and status['qcc_cancel_at']:
        q = d(status['qcc_cancel_at']); g = (q - start).days
        if g >= 0: gaps.append(('QCC', g, q))
        else: anomaly = True                            # 企查查注销早于新办：数据异常
    hits = [x for x in gaps if x[1] < p.threshold_days]  # 严格小于
    if hits:
        return dict(state='FLASH', gap=min(x[1] for x in hits),
                    sources=sorted({x[0] for x in hits}), event_at=min(x[2] for x in hits))
    if anomaly:
        return dict(state='ANOMALY')
    if gaps:
        return dict(state='LATE', gap=min(x[1] for x in gaps))
    if cancelled and not status['qcc_cancel_at']:
        return dict(state='UNVERIFIED', reason='CANCEL_DATE_MISSING')
    if (p.today - start).days < p.threshold_days:
        return dict(state='OBSERVING')
    if not checked:
        return dict(state='UNVERIFIED', reason='NOT_CHECKED')
    if d(status['fetched_at']) < start + timedelta(days=p.threshold_days):
        return dict(state='UNVERIFIED', reason='CHECKED_BEFORE_WINDOW_END')
    return dict(state='NORMAL')
```

**已验证的 17 个用例**（`起始 2026-03-01`、阈值 180、今天 2026-12-07，除非另注）：

| # | 场景 | 期望 |
| --- | --- | --- |
| 1 | 间隔恰好 180 天 | `LATE`（严格小于） |
| 2 | 间隔 179 天 | `FLASH` |
| 3 | 注销单早于起始 | 忽略 → `NORMAL` |
| 4 | 无注销单，企查查存续且核验晚于窗口结束 | `NORMAL` |
| 5 | 无注销单，企查查未核验 | `UNVERIFIED` |
| 6 | 起始 2026-11-01（不足 180 天） | `OBSERVING` |
| 7 | 企查查核验在 2026-05-01（早于窗口结束） | `UNVERIFIED` |
| 8 | 仅企查查注销日期 2026-04-20 | `FLASH`（50 天） |
| 9 | 注销单 04-20 + 企查查 05-02 | `FLASH`，间隔 50，来源两者，事件日期 04-20 |
| 10 | 企查查注销日期早于起始 | `ANOMALY` |
| 11 | 企查查已注销但日期缺失 | `UNVERIFIED` |
| 12 | 注销单状态「受理中」 | 不参与 → `NORMAL` |
| 13 | 注销单卡号不在最新新办卡内 | 忽略 → `NORMAL` |
| 14 | 注销单卡号命中最新新办卡 | `FLASH` |
| 15 | 注销单无卡号 | 企业级匹配 → `FLASH` |
| 16 | 阈值改为 30 | `LATE` |
| 17 | 三条注销单（更早 / 很晚 / 04-10） | 取 04-10 → `FLASH`（40 天） |

## 附录 B：三异证据解析参考（已在真实审核库验证）

```python
SECTIONS = ('abnormal', 'dishonest', 'enforcement')

def parse_evidence(evidence):               # evidence：N-C08 的 enterprise_risk 证据 dict
    out = {}
    for k in SECTIONS:
        sec = evidence.get(k) or {}
        out[k] = dict(hit=bool(sec.get('hit')),
                      count=len(sec.get('records') or []),
                      complete=bool(sec.get('complete')))
    out['is_three_anomaly'] = any(out[k]['hit'] for k in SECTIONS)
    out['verified'] = out['is_three_anomaly'] or all(out[k]['complete'] for k in SECTIONS)
    out['check_id'] = evidence.get('check_id', '')
    out['checked_at'] = evidence.get('queried_at', '')
    return out
```

从 `audit_rule_findings` 取证据的 SQL：

```sql
SELECT a.audit_id, a.business_type, a.application_no, a.company_name, a.application_time, a.created_at,
       json_extract(a.result_json, '$.unified_social_credit_code') AS credit_code,
       f.evidence_json                       -- 是一个 JSON 数组，取其中 evidence_type='enterprise_risk' 的元素
FROM audit_results a
JOIN audit_rule_findings f ON f.audit_id = a.audit_id
WHERE f.rule_id = 'N-C08' AND a.business_type = 'NEW' AND a.execution_status = 'COMPLETED'
ORDER BY a.created_at;
```

## 附录 C：相关文件索引

| 用途 | 文件 |
| --- | --- |
| 数据模型 | `src/card_audit/models.py`（`ApplicationRecord`） |
| 申请单入库 | `src/card_audit/data_sync/repository.py`、`data_sources/spider.py` |
| 审核存储与衍生维度 | `src/card_audit/store.py`（第 131、220 行）、`review_outcomes.py` |
| 企查查 | `src/card_audit/providers/qcc.py`、`enterprise_risk.py`、`enterprise_profiles.py` |
| 现有分析 | `src/card_audit/analytics.py`、`management_api.py`（`/analytics`） |
| 路由注册 | `src/card_audit/main.py`（第 103–109 行） |
| 前端 | `src/card_audit/static/index.html`、`charts.js`、`app.js`、`management.js`、`workspace.css` |
| 企查查官方字段 | `data/qcc_official_fields/20261106/` |
| 界面预览 | `preview/risk-analytics-proposal.html`、`preview/analytics-proposal.html` |
