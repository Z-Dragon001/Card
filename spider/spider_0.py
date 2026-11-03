# -*- coding: utf-8 -*-
"""
制卡申请单爬虫 —— 命令行入口

用法：
    python spider_0.py 10                                  # 抓 10 条「已处理」，时间不限
    python spider_0.py 10 --status 已处理 --date 2026-10-13
    python spider_0.py 10 --status 受理中 --date 2026-10-01:2026-10-13
    python spider_0.py 10 --status 已处理 --date 2026-10-01 2026-10-13   # 两个日期分开写也可
    python spider_0.py 10 --status 已处理 --date 不限

参数：
    第一个数字                              抓取条数（必须是数字，可省略，默认 3）
    --status {已处理|受理中|制卡中|退单|...}   申请单状态，默认「已处理」
    --date   YYYY-MM-DD                    单日
    --date   YYYY-MM-DD:YYYY-MM-DD         时间段（英文冒号）
    --date   A B                           时间段（两个日期分开写，也支持）
    --date   不限                           不按时间过滤
    --card   {全部|法人卡|操作员卡|法人卡、操作员卡}
    --out    输出目录（默认当前目录）
    --browser {edge|chrome}

日期容错：2026-1-1 会自动补零为 2026-01-01；2026/10/13、20261013 也接受。

输出文件名：新办_{状态}_{申请时间}.xlsx

图形界面版见 制卡爬虫.py。只做读取，无任何提交/审核/制卡写操作。
"""

import argparse
import re
import sys

import spider_core as core


def normalize_date(text):
    """把 2026-1-1 / 2026/01/01 / 20260101 统一成 2026-01-01。不合法则抛 ValueError。"""
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    if s in ("不限", "all", "ALL", "-"):
        return None
    s = s.replace("/", "-").replace(".", "-")
    if re.fullmatch(r"\d{8}", s):
        s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if not m:
        raise ValueError(f"日期格式不正确：{text}（应形如 2026-10-13）")
    y, mo, d = (int(x) for x in m.groups())
    if not (2000 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        raise ValueError(f"日期不合法：{text}")
    return f"{y:04d}-{mo:02d}-{d:02d}"


def parse_dates(values):
    """把 --date 的取值解析成 (start, end)。

    支持：单日、A:B、两个日期分开写（如 --date 2026-01-01 2026-10-13）、不限。
    """
    if not values:
        return None, None

    items = [v for v in values if v is not None and str(v).strip() != ""]
    if not items:
        return None, None

    # A B 两个参数分开写
    if len(items) >= 2:
        return normalize_date(items[0]), normalize_date(items[1])

    raw = str(items[0]).strip()
    if raw in ("不限", "all", "ALL", "-"):
        return None, None
    if ":" in raw:
        a, b = raw.split(":", 1)
        start = normalize_date(a)
        end = normalize_date(b) or start
        return start, end
    start = normalize_date(raw)
    return start, start


def parse_count(text):
    """条数容错：允许 '10'、'10条'、'500'。返回 int 或 None。"""
    if text is None:
        return None
    m = re.search(r"\d+", str(text))
    return int(m.group()) if m else None


def main():
    ap = argparse.ArgumentParser(
        add_help=True,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python spider_0.py --status 已处理 --date 2026-01-01:2026-10-13\n"
            "      → 不写条数：把该时间段内符合条件的【全部】记录抓完\n"
            "  python spider_0.py 10 --status 已处理 --date 2026-10-13\n"
            "      → 写 10：最多抓 10 条\n"
            "  python spider_0.py --status 受理中 --date 2026-10-01 2026-10-13\n"
            "      → 时间段也可以写成两个日期\n"
            "  python spider_0.py --status 已处理 --date 不限\n"
            "\n说明：第一个数字是【抓取条数】，可省略；省略时抓完该条件下的全部记录。\n"
        ),
    )
    ap.add_argument("count", nargs="?", default=None,
                    help="抓取条数（数字）；省略表示抓完符合条件的所有记录")
    ap.add_argument("--type", dest="apf_type", default="新办",
                    choices=list(core.APF_TYPE_CHOICES.keys()),
                    help="申请单类型：新办/补办/注销/变更/全部，默认 新办")
    ap.add_argument("--status", default="已处理", choices=list(core.STATUS_CHOICES.keys()),
                    help="申请单状态，默认 已处理")
    ap.add_argument("--date", nargs="+", default=None,
                    help="申请时间：YYYY-MM-DD | YYYY-MM-DD:YYYY-MM-DD | A B | 不限")
    ap.add_argument("--last-days", type=int, default=None, metavar="N",
                    help="按申请时间取最近 N 天（含今天），用于滚动补数；与 --date 二选一")
    ap.add_argument("--accept-date", nargs="+", default=None,
                    help="按【受理时间】筛选，格式同 --date；与 --date/--last-days 二选一")
    ap.add_argument("--mode", default="page", choices=["page", "api", "auto"],
                    help="抓取方式：page=页面筛选（默认） api=接口直调 auto=页面优先")
    ap.add_argument("--card", default="全部", choices=list(core.CARD_TYPE_CHOICES.keys()))
    ap.add_argument("--acceptance", default="",
                    help="制卡机构代码（如 24=武汉数据分中心）；默认不过滤，填了才会附加此条件")
    ap.add_argument("--keep-dup", action="store_true",
                    help="保留重复行：页面同一申请单显示多行时全部导出（条数与系统一致）")
    ap.add_argument("--retry", type=int, default=None, metavar="N",
                    help="单条数据不完整时的重试次数，默认 %d（即最多尝试 %d 次）"
                         % (core.INCOMPLETE_RETRY, core.INCOMPLETE_RETRY + 1))
    ap.add_argument("--out", default=None, help="输出目录")
    ap.add_argument("--browser", default="edge,chrome", help="edge / chrome / edge,chrome")
    ap.add_argument("--max-total", type=int, default=None,
                    help="全部抓取模式下的安全上限，默认 %d 条" % core.MAX_TOTAL_RECORDS)
    ap.add_argument("--min-interval", type=float, default=None)
    ap.add_argument("--pause-every", type=int, default=None)
    ap.add_argument("--pause-seconds", type=float, default=None)
    ap.add_argument("--item-gap", type=float, default=None)
    args = ap.parse_args()

    # 条数解析：写了数字=上限；没写=抓完该条件下的全部记录
    if args.count is None:
        count = core.MAX_TOTAL_RECORDS
        crawl_all = True
    else:
        count = parse_count(args.count)
        if count is None:
            ap.error(
                f"第一个参数是【抓取条数】，必须是数字，收到的是 {args.count!r}。\n"
                f"      如果不想限制条数，就不要写这个数字，例如：\n"
                f"      python spider_0.py --type 新办 --status 已处理 --date 2026-01-01:2026-10-13"
            )
        crawl_all = False
    if count < 1:
        ap.error("抓取条数必须 ≥ 1（不限制条数时请不要写这个数字）")

    try:
        date_start, date_end = parse_dates(args.date)
        acc_start, acc_end = parse_dates(args.accept_date)
    except ValueError as e:
        ap.error(f"{e}\n      示例：--date 2026-10-13 或 --date 2026-10-01:2026-10-13"
                 f" 或 --date 2026-10-01 2026-10-13")
    if args.last_days:
        if date_start or acc_start:
            ap.error("--last-days 与 --date / --accept-date 不能同时使用")
        date_start, date_end = core.last_n_days(args.last_days)
        print(f"滚动补数模式：按申请时间取最近 {args.last_days} 天 "
              f"（{date_start} ~ {date_end}）")
    if date_start and acc_start:
        ap.error("--date（申请时间）与 --accept-date（受理时间）只能选一个")

    if args.max_total:
        count = min(count, args.max_total)

    date_basis = "accept" if acc_start else "apply"
    status_value = core.STATUS_CHOICES[args.status]
    out_file = core.build_output_name(
        args.status, date_start or acc_start, date_end or acc_end, args.out,
        prefix=args.apf_type if args.apf_type != "全部" else "全部类型")

    ctx = core.SpiderContext(
        status_key=args.status,
        status_value=status_value,
        date_start=date_start,
        date_end=date_end,
        accept_date_start=acc_start,
        accept_date_end=acc_end,
        date_basis=date_basis,
        apf_type=core.APF_TYPE_CHOICES[args.apf_type],
        apf_type_label=args.apf_type,
        crawl_mode=args.mode,
        card_type=core.CARD_TYPE_CHOICES[args.card],
        acceptance=args.acceptance or "",
        keep_dup=bool(args.keep_dup),
        target_count=count,
        crawl_all=crawl_all,
        output_file=out_file,
        browser_order=[b.strip() for b in args.browser.split(",") if b.strip()],
        min_interval=args.min_interval,
        pause_every=args.pause_every,
        pause_seconds=args.pause_seconds,
        item_gap=args.item_gap,
    )
    if args.retry is not None:
        ctx.retry_times = max(0, args.retry)
        print(f"失败重试次数：{ctx.retry_times}（最多尝试 {ctx.retry_times + 1} 次）")

    if not ctx.start_browser():
        return 1
    try:
        ctx.open_login_page()
        print("请手动完成登录（如扫码、插卡等），然后按回车继续...")
        input()
        ctx.crawl()
    finally:
        ctx.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
