# -*- coding: utf-8 -*-
"""
制卡申请单爬虫 —— 图形界面版（可打包为 exe）

界面操作：
  1. 选「业务状态」：已处理 / 受理中（单选按钮）
  2. 选「申请时间」：默认昨天，可改为今天 / 自定义区间 / 不限
  3. 选「申请卡类型」、「抓取条数」（可选）
  4. 点「开始爬取」→ 浏览器自动打开，用物理卡登录后程序自动继续
  5. 结果自动保存为：新办_{状态}_{申请时间}.xlsx

只做读取，无任何提交/审核/制卡写操作。
"""

import os
import queue
import threading
import time
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk

import spider_core as core

APP_TITLE = "制卡申请单爬虫"
DEFAULT_GAP = 15  # 天数最多往前查多少（单日/不限时使用）


def normalize_date(text):
    """把 2026-10-11 / 2026/10/11 / 20261011 统一成 2026-10-11。"""
    if not text:
        return None
    s = str(text).strip().replace("/", "-").replace(".", "-")
    if len(s) == 8 and s.isdigit():
        s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    parts = s.split("-")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError(f"日期格式不对：{text}（应为 2026-10-11 这种）")
    y, m, d = (int(p) for p in parts)
    if not (2000 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31):
        raise ValueError(f"日期不合法：{text}")
    return f"{y:04d}-{m:02d}-{d:02d}"


def date_days_ago(days):
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))


class App:
    def __init__(self, root):
        self.root = root
        self.worker = None
        self.stop_flag = threading.Event()
        self.ctx = None
        self.log_queue = queue.Queue()
        self.crawl_done = False

        root.title(f"{APP_TITLE}  v{core.VERSION}")
        root.geometry("720x620")
        root.minsize(680, 560)

        self._build_ui()
        self._apply_date_preset()
        self.root.after(120, self._drain_log)

    # ---------------- UI ----------------
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}

        # 标题
        head = tk.Frame(self.root)
        head.pack(fill="x", padx=10, pady=(10, 2))
        tk.Label(head, text=APP_TITLE, font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
        tk.Label(head, text=f"版本 {core.VERSION}　{core.VERSION_NOTE}"
                            f"　|　只读取申请单数据，不做任何提交/审核/制卡操作。",
                 fg="#666").pack(anchor="w")

        # ---- 申请单类型 ----
        f_type = tk.LabelFrame(self.root, text=" 申请单类型 ", padx=10, pady=6)
        f_type.pack(fill="x", padx=10, pady=6)
        self.var_apf_type = tk.StringVar(value="新办")
        tf = tk.Frame(f_type)
        tf.pack(anchor="w")
        for text in ("新办", "补办", "注销", "变更", "全部"):
            tk.Radiobutton(tf, text=text, value=text, variable=self.var_apf_type,
                           command=self._refresh_outname).pack(side="left", padx=(0, 12))

        # ---- 业务状态（支持系统全部 9 种）----
        f_status = tk.LabelFrame(self.root, text=" 申请单状态 ", padx=10, pady=6)
        f_status.pack(fill="x", padx=10, pady=6)
        self.var_status = tk.StringVar(value="已处理")
        srow = tk.Frame(f_status)
        srow.pack(anchor="w")
        ttk.Combobox(srow, textvariable=self.var_status, width=14, state="readonly",
                     values=list(core.STATUS_CHOICES.keys())).pack(side="left")
        self.lbl_status_hint = tk.Label(srow, text="", fg="#888")
        self.lbl_status_hint.pack(side="left", padx=(10, 0))
        self.var_status.trace_add("write", lambda *_: self._on_status_change())
        self._status_hints = {
            "已处理": "status=ok　已办结，能拿到实体卡号",
            "受理中": "status=accept　卡还没制出，卡号通常为空",
            "已提交": "status=apply　已提交待受理",
            "制卡中": "status=docard　制卡过程中",
            "需提供介质": "status=nocard　需要客户提供卡片介质",
            "导入中": "status=imp　数据导入中",
            "暂存": "status=temp　暂存未提交",
            "退单": "status=reject　已被退单",
            "强制办结": "status=pass　强制办结",
        }
        self.lbl_status_hint.configure(text=self._status_hints.get("已处理", ""))

        # ---- 时间筛选（口径可选：申请时间 / 受理时间）----
        f_date = tk.LabelFrame(self.root, text=" 时间筛选 ", padx=10, pady=6)
        f_date.pack(fill="x", padx=10, pady=6)
        basis = tk.Frame(f_date)
        basis.pack(anchor="w")
        tk.Label(basis, text="时间口径：").pack(side="left")
        self.var_basis = tk.StringVar(value="申请时间")
        for text, desc in (("申请时间", "按提交时间筛"),
                           ("受理时间", "按受理时间筛（已办结的单才有时刻）")):
            tk.Radiobutton(basis, text=text, value=text, variable=self.var_basis,
                           command=self._refresh_outname).pack(side="left")
            tk.Label(basis, text="　" + desc + "　", fg="#888").pack(side="left")
        tk.Label(f_date, text="※ 起止日期两端都包含：只筛 10-16 这一天，请填「16 至 16」；"
                              "填「16 至 17」会包含两天。",
                 fg="#c60").pack(anchor="w", pady=(2, 0))

        self.var_date_mode = tk.StringVar(value="昨天")
        modes = tk.Frame(f_date)
        modes.pack(anchor="w", pady=(6, 0))
        for text in ("昨天", "今天", "最近7天", "最近15天", "自定义区间", "不限"):
            tk.Radiobutton(modes, text=text, value=text, variable=self.var_date_mode,
                           command=self._apply_date_preset).pack(side="left", padx=(0, 8))

        range_row = tk.Frame(f_date)
        range_row.pack(anchor="w", pady=(6, 0))
        tk.Label(range_row, text="从").pack(side="left")
        self.var_start = tk.StringVar()
        self.ent_start = tk.Entry(range_row, textvariable=self.var_start, width=13)
        self.ent_start.pack(side="left", padx=4)
        tk.Label(range_row, text="到").pack(side="left")
        self.var_end = tk.StringVar()
        self.ent_end = tk.Entry(range_row, textvariable=self.var_end, width=13)
        self.ent_end.pack(side="left", padx=4)
        tk.Label(range_row, text="格式 2026-10-11", fg="#888").pack(side="left", padx=6)
        self.date_hint = tk.Label(f_date, text="", fg="#0a6")
        self.date_hint.pack(anchor="w")

        # ---- 其它选项 ----
        f_opt = tk.LabelFrame(self.root, text=" 其它选项 ", padx=10, pady=6)
        f_opt.pack(fill="x", padx=10, pady=6)
        row1 = tk.Frame(f_opt)
        row1.pack(anchor="w")
        tk.Label(row1, text="申请卡类型").pack(side="left")
        self.var_card = tk.StringVar(value="全部")
        ttk.Combobox(row1, textvariable=self.var_card, width=16, state="readonly",
                     values=list(core.CARD_TYPE_CHOICES.keys())).pack(side="left", padx=6)
        tk.Label(row1, text="最多抓取").pack(side="left", padx=(16, 0))
        self.var_count = tk.StringVar(value="0")
        tk.Spinbox(row1, from_=0, to=20000, textvariable=self.var_count, width=7).pack(side="left", padx=6)
        tk.Label(row1, text="条（填 0 = 抓完符合条件的所有记录）", fg="#888").pack(side="left")
        tk.Label(row1, text="浏览器").pack(side="left", padx=(16, 0))
        self.var_browser = tk.StringVar(value="edge")
        ttk.Combobox(row1, textvariable=self.var_browser, width=7, state="readonly",
                     values=["edge", "chrome"]).pack(side="left", padx=6)

        row2 = tk.Frame(f_opt)
        row2.pack(anchor="w", pady=(6, 0))
        tk.Label(row2, text="抓取方式").pack(side="left")
        self.var_mode = tk.StringVar(value="page")
        ttk.Combobox(row2, textvariable=self.var_mode, width=10, state="readonly",
                     values=["page", "api", "auto"]).pack(side="left", padx=6)
        tk.Label(row2, text="page=页面筛选（推荐） api=接口直调 auto=页面优先",
                 fg="#888").pack(side="left")
        self.var_keep_dup = tk.BooleanVar(value=False)
        tk.Checkbutton(row2, text="保留重复行（条数与系统一致）",
                       variable=self.var_keep_dup).pack(side="left", padx=(16, 0))
        row3 = tk.Frame(f_opt)
        row3.pack(anchor="w", pady=(6, 0))
        tk.Label(row3, text="间隔(秒)").pack(side="left")
        self.var_interval = tk.StringVar(value="2.5")
        tk.Entry(row3, textvariable=self.var_interval, width=5).pack(side="left", padx=4)
        tk.Label(row3, text="每N次冷却").pack(side="left", padx=(12, 0))
        self.var_pause_every = tk.StringVar(value="4")
        tk.Entry(row3, textvariable=self.var_pause_every, width=4).pack(side="left", padx=4)
        tk.Label(row3, text="冷却(秒)").pack(side="left")
        self.var_pause_seconds = tk.StringVar(value="20")
        tk.Entry(row3, textvariable=self.var_pause_seconds, width=4).pack(side="left", padx=4)
        tk.Label(row3, text="※ 越保守越不容易被限流", fg="#888").pack(side="left", padx=6)

        # ---- 输出目录 ----
        f_out = tk.LabelFrame(self.root, text=" 保存位置 ", padx=10, pady=6)
        f_out.pack(fill="x", padx=10, pady=6)
        self.var_out = tk.StringVar(value=os.path.join(os.path.dirname(os.path.abspath(__file__)), "输出"))
        tk.Entry(f_out, textvariable=self.var_out).pack(side="left", fill="x", expand=True)
        tk.Button(f_out, text="选择目录", command=self._choose_dir).pack(side="left", padx=6)
        self.lbl_outname = tk.Label(f_out, text="", fg="#0a6")
        self.lbl_outname.pack(anchor="w", pady=(4, 0))
        self.var_status.trace_add("write", lambda *_: self._refresh_outname())
        self.var_date_mode.trace_add("write", lambda *_: self._refresh_outname())
        self.var_start.trace_add("write", lambda *_: self._refresh_outname())
        self.var_end.trace_add("write", lambda *_: self._refresh_outname())

        # ---- 按钮 ----
        f_btn = tk.Frame(self.root)
        f_btn.pack(fill="x", padx=10, pady=(2, 6))
        self.btn_start = tk.Button(f_btn, text="▶ 开始爬取", width=14, height=2,
                                   bg="#1f6feb", fg="white",
                                   font=("Microsoft YaHei UI", 11, "bold"),
                                   command=self.on_start)
        self.btn_start.pack(side="left")
        self.btn_stop = tk.Button(f_btn, text="■ 停止", width=10, height=2, state="disabled",
                                  command=self.on_stop)
        self.btn_stop.pack(side="left", padx=8)
        self.btn_open = tk.Button(f_btn, text="打开输出目录", height=2, command=self._open_out_dir)
        self.btn_open.pack(side="left", padx=8)
        self.progress = ttk.Progressbar(f_btn, mode="determinate", length=180)
        self.progress.pack(side="right", padx=6)

        # ---- 日志 ----
        f_log = tk.LabelFrame(self.root, text=" 运行日志 ", padx=6, pady=6)
        f_log.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.txt = tk.Text(f_log, height=12, wrap="word", font=("Consolas", 9))
        sb = tk.Scrollbar(f_log, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(fill="both", expand=True)

    # ---------------- 日期与文件名 ----------------
    def _apply_date_preset(self):
        mode = self.var_date_mode.get()
        if mode == "昨天":
            self.var_start.set(date_days_ago(1))
            self.var_end.set(date_days_ago(1))
        elif mode == "今天":
            self.var_start.set(date_days_ago(0))
            self.var_end.set(date_days_ago(0))
        elif mode == "最近7天":
            s, e = core.last_n_days(7)
            self.var_start.set(s)
            self.var_end.set(e)
        elif mode == "最近15天":
            s, e = core.last_n_days(15)
            self.var_start.set(s)
            self.var_end.set(e)
        elif mode == "不限":
            self.var_start.set("")
            self.var_end.set("")
        editable = (mode == "自定义区间")
        state = "normal" if editable else "readonly"
        self.ent_start.configure(state=state)
        self.ent_end.configure(state=state)
        self._refresh_outname()

    def _choose_dir(self):
        d = filedialog.askdirectory(initialdir=self.var_out.get() or os.getcwd())
        if d:
            self.var_out.set(d)
            self._refresh_outname()

    def _collect_dates(self):
        mode = self.var_date_mode.get()
        if mode == "不限":
            return None, None
        start = normalize_date(self.var_start.get())
        end = normalize_date(self.var_end.get()) if self.var_end.get().strip() else start
        if start and end and start > end:
            raise ValueError(f"起始日期 {start} 晚于结束日期 {end}")
        return start, end

    def _on_status_change(self):
        hint = getattr(self, "_status_hints", {}).get(self.var_status.get(), "")
        if hasattr(self, "lbl_status_hint"):
            self.lbl_status_hint.configure(text=hint)
        # 界面还没全部构建完时跳过（初始化阶段）
        if hasattr(self, "var_date_mode") and hasattr(self, "lbl_outname"):
            self._refresh_outname()

    def _refresh_outname(self):
        try:
            start, end = self._collect_dates()
            name = os.path.basename(core.build_output_name(
                self.var_status.get(), start, end, None))
            self.lbl_outname.configure(text=f"输出文件名：{name}")
            self.date_hint.configure(text=f"申请时间：{start or '不限'} ~ {end or '不限'}")
        except Exception as e:  # noqa: BLE001
            self.lbl_outname.configure(text=f"输出文件名：（日期有误）")
            self.date_hint.configure(text=str(e), fg="#c00")

    # ---------------- 日志 ----------------
    def log(self, msg):
        self.log_queue.put(str(msg))

    def _drain_log(self):
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.txt.insert("end", msg + "\n")
                self.txt.see("end")
                if "✅ 成功" in msg:
                    try:
                        self.progress["value"] = int(self.var_count.get())
                    except Exception:
                        pass
        except queue.Empty:
            pass
        self.root.after(120, self._drain_log)

    def _open_out_dir(self):
        d = self.var_out.get()
        if d and os.path.isdir(d):
            os.startfile(d)  # noqa: S606
        else:
            messagebox.showinfo(APP_TITLE, "输出目录还不存在，先开始一次爬取吧。")

    # ---------------- 爬取 ----------------
    def on_start(self):
        if self.worker and self.worker.is_alive():
            return
        try:
            start, end = self._collect_dates()
            raw = (self.var_count.get() or "0").strip()
            count = int(raw) if raw.isdigit() else 0
            if count < 0:
                raise ValueError("抓取条数不能为负数")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(e))
            return

        out_dir = self.var_out.get()
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"无法创建输出目录：{e}")
            return

        status_label = self.var_status.get()
        apf_type_label = self.var_apf_type.get()
        basis = self.var_basis.get()
        mode = self.var_mode.get()
        out_file = core.build_output_name(
            status_label, start, end, out_dir,
            prefix=apf_type_label if apf_type_label != "全部" else "全部类型")

        self.stop_flag.clear()
        self.txt.delete("1.0", "end")
        self.progress["value"] = 0
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")

        self.worker = threading.Thread(
            target=self._run_crawl,
            args=(status_label, start, end, count, out_file,
                  apf_type_label, basis, mode),
            daemon=True,
        )
        self.worker.start()

    def _run_crawl(self, status_label, start, end, count, out_file, apf_type_label="新办",
                   basis="申请时间", mode="page"):
        try:
            crawl_all = (count <= 0)
            limit = core.MAX_TOTAL_RECORDS if crawl_all else count
            self.log(f"===== 开始：{apf_type_label} / {status_label} / "
                     f"{basis} {start or '不限'} ~ {end or '不限'} =====")
            self.log(f"抓取范围：{'符合条件的所有记录（上限 %d 条）' % limit if crawl_all else '最多 %d 条' % limit}")
            self.log(f"输出文件：{out_file}")
            ctx = core.SpiderContext(
                status_key=status_label,
                status_value=core.STATUS_CHOICES[status_label],
                date_start=(start if basis == "申请时间" else None),
                date_end=(end if basis == "申请时间" else None),
                accept_date_start=(start if basis == "受理时间" else None),
                accept_date_end=(end if basis == "受理时间" else None),
                date_basis=("apply" if basis == "申请时间" else "accept"),
                apf_type=core.APF_TYPE_CHOICES.get(apf_type_label, ""),
                apf_type_label=apf_type_label,
                crawl_mode=mode,
                keep_dup=bool(self.var_keep_dup.get()),
                card_type=core.CARD_TYPE_CHOICES.get(self.var_card.get(), ""),
                target_count=limit,
                crawl_all=crawl_all,
                output_file=out_file,
                log=self.log,
                stop_flag=self.stop_flag.is_set,
                browser_order=[self.var_browser.get()],
                min_interval=float(self.var_interval.get() or 2.5),
                pause_every=int(self.var_pause_every.get() or 4),
                pause_seconds=float(self.var_pause_seconds.get() or 20),
            )
            self.ctx = ctx

            if not ctx.start_browser():
                self.log("❌ 浏览器启动失败。请确认已安装 Edge 或 Chrome；"
                         "首次运行需要联网下载驱动。")
                return

            ctx.open_login_page()
            self.log("⏳ 等待你在浏览器里完成物理卡登录（最多等 10 分钟）...")
            if not ctx.wait_for_login(timeout_seconds=600):
                self.log("❌ 未检测到登录成功，已停止。")
                return
            self.log("✅ 登录成功，开始抓取 ...")
            ctx.crawl()
            self.log(f"🎉 全部完成：{ctx.output_file}")
            got = len(ctx.all_data)
            limit = ctx.target_count
            tip = f"抓取完成，共 {got} 条。"
            if got >= limit:
                tip += f"\n\n注意：已达到「最多抓取 {limit} 条」上限。" \
                       f"符合条件的记录可能还有更多，需要全部导出请把上限调大后重跑。"
            self.root.after(0, lambda t=tip: messagebox.showinfo(
                APP_TITLE, f"{t}\n\n文件：\n{ctx.output_file}"))
        except Exception as e:  # noqa: BLE001
            self.log("❌ 出现异常：\n" + traceback.format_exc())
            self.root.after(0, lambda: messagebox.showerror(APP_TITLE, f"出现异常：{e}"))
        finally:
            if self.ctx:
                self.ctx.quit()
                self.ctx = None
            self.root.after(0, self._reset_buttons)

    def on_stop(self):
        self.stop_flag.set()
        self.log("⏹ 已请求停止，正在收尾 ...（当前这一步结束后会退出）")
        self.btn_stop.configure(state="disabled")

    def _reset_buttons(self):
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
