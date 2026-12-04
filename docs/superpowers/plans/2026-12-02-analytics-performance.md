# Analytics Performance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reduce analytics latency by sharing one source snapshot, reading Spider analytics from compact SQL rows, and loading current audit summaries without per-audit projection queries.

**Architecture:** Add an optimized analytics read path to the Spider repository while preserving the generic data source path. Fetch complete application records only for applications with current audits so freshness semantics remain intact. Batch-load audit outcome dimensions and current review events, then use the existing summary fields rather than recalculating dimensions from full audit rule trees.

**Tech Stack:** Python, SQLite, FastAPI, Pydantic.

**Spec:** User request in the conversation: reuse a single snapshot, implement SQL analytics reads, and optimize audit summary reads while preserving current functionality.

## Global Constraints

- Preserve existing analytics JSON fields, labels, filters, and aggregation semantics.
- Preserve generic Excel, database, and customs API source behavior.
- Do not add or run tests in this task.

## Review Focus

- Spider applications without an application time remain in all-time overview but not filtered trend totals.
- Duplicate application numbers across business types remain distinct.
- Human review events from an older policy version do not override the current audit.
- Non-Spider data sources retain the generic analysis path.
- Missing sync metadata continues to produce the existing freshness status.

---

### Task 1: Add compact Spider analytics reads

**Files:**
- Modify: `src/card_audit/data_sync/repository.py`
- Modify: `src/card_audit/data_sources/spider.py`

**Interfaces:**
- Produces `read_analytics_snapshot(keys)` for compact business fields and full current records of audited application keys from one SQLite read transaction.

- [x] Add a repository query for compact current application fields and full records for selected audited application keys, decorating selected records with current sync metadata and reference context in one SQLite read transaction.
- [x] Expose the read method through `SpiderApplicationDataSource`.

### Task 2: Reuse the source read and route Spider analytics through SQL

**Files:**
- Modify: `src/card_audit/management_api.py`
- Modify: `src/card_audit/analytics.py`

**Interfaces:**
- `_freshness_resolver(request, records_by_key)` resolves audits against records already fetched for the same request.
- Generic sources continue to use one snapshot and `build_statistics`.

- [x] For Spider, query compact SQL analytics rows, load current audits, and bulk-read full current records only for audit keys; pass compact rows to analytics aggregation and audited records to freshness resolution.
- [x] Keep all existing overview, date/business filters, region, industry, audit freshness, and response definitions unchanged.
- [x] For other sources, load their records once and reuse that mapping for freshness.

### Task 3: Batch and reuse current audit summary projections

**Files:**
- Modify: `src/card_audit/store.py`

**Interfaces:**
- `current_audits()` returns the same effective `AuditResult` shape with outcome dimensions and the newest policy-matching manual event loaded in the same SQL query.

- [x] Join `audit_outcomes` and the newest policy-matching `application_review_events` row in the current audit query.
- [x] Update projection to consume the persisted outcome dimensions and supplied event, retaining policy-version checks and human-review behavior.
- [x] Keep existing lookup behavior for `get_audit`, history, and other callers.

### Task 4: Review implementation scope

**Files:**
- Review: all files above and this plan.

- [x] Inspect the final diff and ensure no public analytics field or generic-source behavior was dropped.
- [x] Do not run tests per the task constraint.
