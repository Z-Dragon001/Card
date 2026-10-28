# 审核历史隔离与统一统计 Implementation Plan

> **For agentic workers:** Implement the approved design task by task in this session. Preserve unrelated workspace changes and existing audit snapshots; no commits are requested.

**Goal:** 单笔、批量历史均按申请单展示并隔离来源；业务分析按申请单范围关联跨来源最新完成审核；8010 正常运行新接口。

**Architecture:** 保留 audit_results、batch_jobs、human_decisions。版本化增量迁移补齐 origin_sequence、execution_status、申请快照指纹，创建按申请单及按来源取最新完成审核的视图。历史列表和版本接口显式传来源；当前审核状态由业务申请与最新审核关联得到。

**Tech Stack:** FastAPI、Pydantic、SQLite、原生 JavaScript/CSS、pytest。

**Spec:** 本聊天中用户已确认的历史数据库设计及统一统计口径（2026-10-27）。

## Global Constraints

- 保留现有审核 ID、结果 JSON、批量任务与人工结论；迁移前使用 SQLite backup 备份。
- 业务申请按 business_type + application_no 唯一识别；每次审核追加，审核方式不可变。
- 历史列表默认按各自来源每单最新结果，详情版本仅限当前来源；批次作为可选筛选及进度信息。
- 业务概览维持全量六种业务状态；趋势筛选独立。高风险与概览申请集合一致，跨审核来源去重。
- 未审核、未核验、数据变化待复核分别说明；执行失败不清空上一次完成结果。

## Review Focus

- 同一申请先单笔、再批量、再单笔：两页记录、次数和版本各自独立。
- 旧库字段缺省或来源只存在 JSON/批次成员中：迁移可重复执行并保存原 JSON。
- 历史高风险后复核无风险、最新执行失败：按最新完成结果统计，风险筛选不回捞旧命中。
- 审核结果对应已移出统计范围或数据已变更的申请：前者排除，后者保留上次结果并标记待复核。
- 页面中的申请日期筛选、审核日期筛选及待执行条件独立；8010 所有新接口与页面一致。

## Task 1: 持久化与迁移

Files: src/card_audit/store.py, models.py, review_state.py; tests/test_history_store.py。

- [x] 添加来源隔离、来源序号、追加保护、旧库保留及最新视图的失败测试，并确认失败。
- [x] 实现增量迁移与 SQLite 索引/约束，get_audit 从列读取迁移后的元数据，原 JSON 不改写。
- [x] 新结果在一个事务中写入来源序号；历史与版本支持 origin；current_audits() 返回跨来源最新完成结果。
- [x] 测试通过，核对备份与迁移前后的审核 ID、JSON 和人工处理记录。

## Task 2: 历史接口与统一统计

Files: api.py, management_api.py, analytics.py, exports.py; tests/test_workflows.py, test_analytics.py。

- [x] 先添加跨入口重审、统计范围、数据变化和失败不覆盖的失败测试。
- [x] 单笔历史/版本默认 SINGLE，批量默认全批次 BATCH；返回各来源序号和数据待复核状态。
- [x] 统计先对申请集合去重并筛选六种状态，再关联 current_audits；增加审核覆盖、未审核、未核验和待复核数量。
- [x] 导出保留审核方式、来源内次数与当次快照；验证接口及导出与筛选一致。

## Task 3: 两个申请单历史工作台

Files: static/app.js, management.js, index.html, styles.css, charts.js。

- [x] 批量页面左侧按申请单展示历史列表，右侧保留独立的历史筛选、结果列表及导出；三阶段详情、来源内历史版本及人工处理在弹窗显示（2026-10-28 按用户反馈修正）。
- [x] 批量任务移至独立的可折叠进度区；历史默认全部批次，保留搜索、风险、业务、状态、日期、分页及导出。
- [x] 单笔列表和版本显式限定来源，补充分页、来源标签和待复核提示。
- [x] 概览“已完成审核”更正为已处理申请占比；审核覆盖和高风险说明采用统一数据。

## Task 4: 8010 验证与交付

- [x] 运行完整 pytest、JavaScript 语法检查及 diff --check。
- [x] 确认无活动任务后，按用户授权将 8010 加载新代码；不以另一个端口替代交付。
- [x] 在 8010 浏览器检查两个来源历史、版本、批量进度、统计和现有关联详情；保存截图。
- [x] 更新文档与计划状态，报告真实测试结果和数据保留证据。

## 验证结果（2026-10-28）

66 项测试通过；JavaScript 语法检查和 diff --check 通过。独立审查发现的旧库查询列回填、部分阶段未核验漏计均已修复并补充回归测试。8010 已加载新服务；单笔历史为 2 张申请、批量历史为 38 张申请，跨来源当前已审核为 40 张，高风险 7 张。原 41 条审核 ID、结果 JSON 及原批次、人工结论完整保留；SQLite integrity_check=ok，foreign_key_check 为空。实时接口导出与风险筛选一致，审核时间为中国时区。浏览器已检查来源内版本切换、申请单选择、风险+关键词筛选、关联证据展开、折叠任务进度与业务分析概览。备份与验证输出位于 .codex_tmp/history-migration/。
