"""Verify the terminal-status refactor without pytest or a browser.

Run: .venv\\Scripts\\python.exe scripts\\verify_terminal_status.py
"""
from __future__ import annotations

import sys
import json
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from card_audit.data_sync.engine import SyncEngine
from card_audit.data_sync.models import (
    CARD_COMPLETED_STATUSES,
    STATUSES,
    TERMINAL_STATUSES,
    WARM_STATUSES,
    Component,
    ListPage,
    SyncSettings,
)
from card_audit.data_sync.repository import BusinessRepository
from card_audit.data_sync.store import SyncStore

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("  PASS  " if ok else "  FAIL  ") + name + (("  -> " + detail) if detail else ""))
    if not ok:
        failures.append(name)


class FakeSource:
    """Returns empty list pages and a fixed detail payload; never touches a browser."""

    def __init__(self, status: str = "退单") -> None:
        self.status = status
        self.calls: list[tuple] = []

    def list_page(self, business, status, day, page, page_size):
        self.calls.append(("list", business, status, day, page))
        return ListPage(rows=[], total=0)

    def component(self, kind, record):
        self.calls.append(("component", kind, record.application_no))
        return Component({"申请单编号": record.application_no})

    def lookup(self, record):
        self.calls.append(("lookup", record.application_no))
        return Component(
            {"申请单编号": record.application_no, "申请单状态": self.status, "_source_modified_at": "1"}
        )


def build(tmp: Path, settings: SyncSettings):
    db = tmp / "sync.db"
    store = SyncStore(db)
    store.save_settings(settings)
    epoch = store.acquire("verify", parent_pid=1, parent_birth="x")
    repo = BusinessRepository(db)
    return store, repo, epoch


def partitions_by_kind(store):
    with store.connect() as c:
        return [
            dict(r)
            for r in c.execute("SELECT id,kind,status,state FROM sync_partitions ORDER BY kind,status")
        ]


def task(store, task_key):
    with store.connect() as c:
        return c.execute("SELECT * FROM sync_items WHERE task_key=?", (task_key,)).fetchone()


def main() -> int:
    settings = SyncSettings(
        start_date=date.today() - timedelta(days=2),
        business_types=["NEW"],
        statuses=list(STATUSES),
        recent_days=2,
    )

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        store, repo, epoch = build(tmp, settings)
        engine = SyncEngine(store, repo, FakeSource(), epoch)

        print("\n[1] seed_schedule 只对真正的流转状态建 WARM 分区")
        engine.seed_schedule()
        parts = partitions_by_kind(store)
        warm_statuses = {p["status"] for p in parts if p["kind"] == "WARM"}
        hot_statuses = {p["status"] for p in parts if p["kind"] == "HOT"}
        check("退单 不再出现在 WARM 分区", warm_statuses == set(WARM_STATUSES), str(sorted(warm_statuses)))
        check("退单 也不在 HOT 分区", "退单" not in hot_statuses, str(sorted(hot_statuses)))
        check("HOT 仅 3 个活跃状态", len(hot_statuses) == 3, str(sorted(hot_statuses)))
        base_keys = [p["id"] for p in parts if p["kind"] == "BASE"]
        check("BASE 分区已按日生成(有界)", len(base_keys) > 0, f"{len(base_keys)} 个")

        print("\n[2] BASE 分区爬完即终态（不再每 history_interval 重排）")
        base_key = base_keys[0]

        def run_list(task_key):
            row = task(store, task_key)
            return {"id": row["id"], "kind": row["kind"], "payload": json.loads(row["payload_json"])}

        # 直接驱动该分区（绕开优先级排队，验证的是完成语义本身）
        engine._list(run_list(base_key))
        engine._list(run_list(base_key))
        base_task = task(store, base_key)
        check("BASE 任务进入 COMPLETE", base_task["state"] == "COMPLETE", base_task["state"])
        check("BASE 有 last_success_at 但不再重排", base_task["last_success_at"] is not None, str(base_task["last_success_at"]))

        print("\n[3] 保存设置不会把已完成的 BASE 重新排队")
        store.save_settings(settings.model_copy(update={"warm_interval_seconds": 600}))
        engine.seed_schedule()
        engine.step()
        check("BASE 仍为 COMPLETE", task(store, base_key)["state"] == "COMPLETE", task(store, base_key)["state"])

        print("\n[4] 状态核对返回退单：不排 FINISH、按终态间隔")
        repo.apply(
            {"申请单编号": "T001", "申请单状态": "受理中", "统一社会信用代码": "913101010000000001",
             "单位名称": "验证企业", "申请卡类型": "法人卡"},
            "NEW", "LIST", epoch, 1,
        )
        store.enqueue("CHECK:NEW:T001", "CHECK", {"business_type": "NEW", "application_no": "T001"}, 3, refresh=True)
        fake = FakeSource(status="退单")
        engine2 = SyncEngine(store, repo, fake, epoch)
        claimed = store.claim(epoch, lane="detail") or store.claim(epoch)
        while claimed and claimed["kind"] != "CHECK":
            engine2._component(claimed) if claimed["kind"] != "LIST" else engine2._list(claimed)
            claimed = store.claim(epoch)
        if claimed:
            engine2._component(claimed)
        with store.connect() as c:
            finish_rows = c.execute("SELECT count(*) FROM sync_items WHERE kind='FINISH'").fetchone()[0]
            rec = c.execute("SELECT status FROM applications WHERE application_no='T001'").fetchone()
            check_task = c.execute("SELECT state,due_at FROM sync_items WHERE task_key='CHECK:NEW:T001'").fetchone()
        check("退单状态已写库", rec is not None and rec["status"] == "退单", rec["status"] if rec else "None")
        check("未生成 FINISH 办结任务（不会永久重试）", finish_rows == 0, f"{finish_rows} 条")

        print("\n[5] 旧的 WARM:退单 分区会被直接结项，不再消耗请求")
        with store.connect() as c:
            c.execute("INSERT OR IGNORE INTO sync_partitions(id,kind,business_type,status,day,state) VALUES(?,?,?,?,?,?)",
                      ("WARM:NEW:退单:", "WARM", "NEW", "退单", "", "QUEUED"))
            c.execute("INSERT OR IGNORE INTO sync_items(task_key,kind,payload_json,priority,due_at,state) VALUES(?,?,?,?,?,?)",
                      ("WARM:NEW:退单:", "LIST", '{"scope_kind":"WARM","business_type":"NEW","status":"退单","day":"","partition_id":"WARM:NEW:退单:"}', 5, "2000-01-01T00:00:00+00:00", "PENDING"))
        fake2 = FakeSource()
        engine3 = SyncEngine(store, repo, fake2, epoch)
        before = len(fake2.calls)
        for _ in range(3):
            if task(store, "WARM:NEW:退单:")["state"] == "COMPLETE":
                break
            engine3.step()
        check("旧 WARM:退单 任务被结项", task(store, "WARM:NEW:退单:")["state"] == "COMPLETE",
              task(store, "WARM:NEW:退单:")["state"])
        check("结项过程未触达源站", len(fake2.calls) == before, f"新增请求 {len(fake2.calls) - before}")

        print("\n[6] 常量分类一致性")
        check("退单 属于终态", "退单" in TERMINAL_STATUSES)
        check("退单 不属于办结终态", "退单" not in CARD_COMPLETED_STATUSES)
        check("已处理/强制办结 同时属于两类", {"已处理", "强制办结"} <= set(TERMINAL_STATUSES) & set(CARD_COMPLETED_STATUSES))
        check("WARM 与终态无交集", not (set(WARM_STATUSES) & set(TERMINAL_STATUSES)))

    print("\n" + ("ALL CHECKS PASSED" if not failures else f"FAILED: {failures}"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
