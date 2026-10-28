# 辅助制卡系统重构实施计划

**Goal:** 以最新爬虫数据和新规则完成可运行、可追溯的单笔/批量审核与真实统计。

**Architecture:** 保留 FastAPI/Pydantic/SQLite 与原生前端；新增爬虫数据仓库及新版规则引擎；现有业务数据适配器仅作为显式兼容入口。业务与审核库独立，新默认库不混用旧记录。

**Spec:** `docs/superpowers/specs/2026-10-27-card-refactor-design.md`

**执行方式:** 当前会话原生执行；用户已明确要求理解、规划并完成，直接推进，疑点异步询问。

## 全局约束与重点验证

- Python 3.12；源Excel只读；4业务9状态；旧规则不启用。
- 单笔与批量共用审核引擎、独立审核库、多次记录可追溯。
- 列表不可自关联；护照不能按姓名串联；纯法人无操作员审核；多操作员不漏审。
- 重复/冲突文件、缺明细、阈值边界、名单关闭、批量筛选导出、模型不可用需要行为测试。

## 任务1 数据仓库

Files: `models.py`, `config.py`, `data_sources/spider.py`, `data_sources/factory.py`, `tests/test_spider_source.py`。

接口：`SpiderApplicationDataSource(path, db_path)` 满足现有数据源协议；`get_all_for_analysis(business_type=None)`提供统计快照。

- [x] 先测试：文件名、JSON多操作员、原始字段、状态更新、幂等、纯法人、错误文件保留旧快照。
- [x] 运行失败测试；实现导入与规范化schema；再次运行。

## 任务2 新规则与名单

Files: `rules.py`, `config/rules.json`, `risk_lists.py`, `models.py`, `tests/test_new_rules.py`, `tests/test_risk_lists.py`。

接口：`RuleEngine.run(record,index,enterprise)`输出按阶段排序的`RuleResult`，每个finding带subject_ref；`RiskListStore.match(kind,value)`、`upsert/list/update_settings`持久化名单；规则设置在审核库保存覆盖。

- [x] 先测试14条规则、5项名单、边界及缺字段、全部历史状态与本单排除。
- [x] 运行失败测试；实现规则/地址/证据/配置存储；再次运行。

## 任务3 审核记录与批量

Files: `audit_service.py`, `store.py`, `models.py`, `api.py`, `tests/test_workflows.py`。

接口：`audit_single(request, job_id='')`，`search_audits(..., origin='', risk_only=False)`；批量请求支持服务器按筛选条件获取集合；历史返回audit_count。

- [x] 先测试分阶段/分操作员、规则修改生效、审核次数、批量归属与筛选。
- [x] 运行失败测试；实现与持久化；再次运行。

## 任务4 统计与导出

Files: `analytics.py`, `exports.py`, `api.py`, `providers/llm.py`, `static/hubei-counties.json`, `tests/test_analytics.py`。

接口：统计GET `/api/analytics`、摘要POST `/api/analytics/report`、报告PDF、风险导出XLSX、名单模板/导入。

- [x] 先测试六状态分母/四业务、成功量、重复审核、高风险、Excel过滤/中文PDF。
- [x] 运行失败测试；实现真实聚合、模型报告和导出；再次运行。

## 任务5 前端

Files: `static/index.html`, `static/app.js`, `static/styles.css`。

- [x] 接入四业务九状态、分组规则启停与风险编辑、统一证据折叠表、多操作员意见、审核次数。
- [x] 批量改为筛选确认/历史/风险列表/导出；名单实现持久化维护/导入/双层开关。
- [x] 统计改为真实API、四组概览、趋势、湖北区级地图、构成和PDF。
- [x] 浏览器核验主要交互与空态/错误态。

## 任务6 切换与交付

Files: `.env`, `.env.example`, `README.md`、新测试及旧规格测试。

- [x] 将默认配置切换到spider数据和新库，保留原有模型配置；更新旧规格测试为当前规则契约。
- [x] 完整pytest、前端语法检查、真实导入核对、HTTP和浏览器流程验证。
- [x] 更新本计划状态及文档中的最终实现/默认口径，记录未决业务口径。

## 2026-10-27 验证记录

- 真实7份工作簿导入3294张申请，2430名操作员；47张申请了操作员卡但缺明细，明确显示未核验。
- 完整测试53项通过；唯一提示为现有Starlette/httpx测试客户端兼容弃用提示。前端与扩展脚本语法检查通过。
- 浏览器验证：10名操作员分别展示意见；同单多次审核版本；批量筛选26张并确认启动，26/26完成、0失败、6张风险；风险详情三阶段；名单单条保存及整体启停；规则三阶段配置；真实统计与湖北区县地图。
- 同筛选Excel实际导出6张，核对日期、状态和各阶段意见；中文PDF生成、文本提取与逐页渲染检查通过。
- 独立代码审查发现的问题均补充失败回归测试后修复：名单match_key脱敏、空地区主体、mtime刷新/内容回退、整阶段关闭、名单重复编辑、跨企业缺信用代码。
- 验证任务和测试名单位于独立 `.codex_tmp/refactor-validation.db`，不混入正式审核库。外部模型未作真实联网调用，接口解析/降级沿用已有实现，模型意见来源在页面显示；已补测并修复模型返回空choices时的降级处理。

正式工作台通过 `.env` 启动于 `http://127.0.0.1:8010/`，使用 `data/spider_business.db` 与 `data/audit_v2.db`；原有模型设置保留（当前为 disabled），验证数据库不参与正式历史。
