"""仪表板：指标卡 + 竖向柱状图（排序 / 筛选 / 左右滑动）+ 预警清单。

整页可上下滚动，窗口较小时滚动即可看到预警清单；
柱状图顶部留足空间，最高的柱子也不会把数值标签顶出画面。
"""
from __future__ import annotations

import tkinter as tk
from datetime import date, timedelta
from tkinter import ttk

from core import repo
from core.data import hr as hr_data, sysm
from core.services import inventory
from ui.theme import FONT, PALETTE
from ui.widgets import (clear, metric_card, page_header, row_tags,
                        scroll_container, table)

ALERT_COLS = (("name", "食材", 130, "w"), ("unit", "单位", 70, "center"),
              ("balance", "结存", 100, "e"), ("safety", "安全库存", 110, "e"),
              ("status", "状态", 80, "center"),
              ("expire", "最近到期", 110, "center"), ("advice", "建议", 280, "w"))

FILTERS = (("全部食材", "all"), ("仅缺货", "out"), ("仅临期", "expiring"),
           ("仅预警（偏低/缺货/临期）", "alert"))
SORTS = (("由多到少", "desc"), ("由少到多", "asc"))

CHART_H = 252
BAR_W = 46
GAP = 24
LEFT = 70
TOP = 48          # 顶部留白：保证最高的柱子也能放下数值标签
BOTTOM = 70


def _expiring_ids(conn, days: int = 3) -> set[int]:
    limit = (date.today() + timedelta(days=days)).isoformat()
    rows = repo.all_(conn, """
        SELECT DISTINCT ingredient_id FROM stock_batch
        WHERE remaining > 0 AND expire_date IS NOT NULL AND date(expire_date) <= date(?)
    """, (limit,))
    return {int(r["ingredient_id"]) for r in rows}


class DashboardPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master)
        self.ctx = ctx
        self._rows: list = []
        self._draw_job = None

        outer, body, self._page_canvas = scroll_container(self)
        outer.pack(fill="both", expand=True)
        body.configure(padding=(24, 18, 24, 16))

        page_header(body, "仪表板",
                    "库存健康度、临期风险、待办预警与菜单版本一览")

        cards = ttk.Frame(body)
        cards.pack(fill="x", pady=(16, 6))
        self.values: dict[str, ttk.Label] = {}
        # 每张卡配一个图标：一排数字光看标题要逐个读，有图形当锚点就能扫
        for index, (key, title, hint, icon) in enumerate((
                ("alerts", "库存预警", "低于安全库存", "ingredients"),
                ("expiring", "临期批次", "3 天内到期", "food"),
                ("todo", "待办预警", "健康证/资质/整改", "health"),
                ("orders", "待收货订单", "含部分收货", "purchase"),
                ("certs", "健康证临期", "30 天内到期", "staff"),
                ("menus", "菜单数", "含草稿与已发布", "menus"))):
            card, value = metric_card(cards, title, hint, compact=True,
                                      icon=icon)
            card.grid(row=0, column=index, sticky="ew", padx=(0, 6))
            cards.columnconfigure(index, weight=1, uniform="card")
            self.values[key] = value

        # ---------------- 柱状图 ----------------
        head = ttk.Frame(body)
        head.pack(fill="x", pady=(16, 6))
        ttk.Label(head, text="结存与安全库存对照", style="H2.TLabel").pack(side="left")

        self.sort_var = tk.StringVar(value=SORTS[0][0])
        sort_box = ttk.Combobox(head, textvariable=self.sort_var, state="readonly",
                                values=[s[0] for s in SORTS], width=10,
                                font=(FONT, 10))
        sort_box.pack(side="right")
        ttk.Label(head, text="排序", style="Muted.TLabel").pack(side="right", padx=(14, 6))
        self.filter_var = tk.StringVar(value=FILTERS[0][0])
        filter_box = ttk.Combobox(head, textvariable=self.filter_var, state="readonly",
                                  values=[f[0] for f in FILTERS], width=22,
                                  font=(FONT, 10))
        filter_box.pack(side="right")
        ttk.Label(head, text="筛选", style="Muted.TLabel").pack(side="right", padx=(0, 6))
        sort_box.bind("<<ComboboxSelected>>", lambda _e: self._schedule_draw())
        filter_box.bind("<<ComboboxSelected>>", lambda _e: self._schedule_draw())

        legend = ttk.Frame(body)
        legend.pack(fill="x", pady=(0, 4))
        for text, color in (("充足", PALETTE["accent_soft"]), ("偏低", PALETTE["warn"]),
                            ("缺货", PALETTE["danger"]),
                            ("虚线＝安全库存", PALETTE["muted"])):
            ttk.Label(legend, text="■ " + text, style="Muted.TLabel",
                      foreground=color).pack(side="left", padx=(0, 16))
        self.peak_label = ttk.Label(legend, text="", style="Muted.TLabel")
        self.peak_label.pack(side="right")

        chart = ttk.Frame(body)
        chart.pack(fill="x")
        self.canvas = tk.Canvas(chart, height=CHART_H, bg=PALETTE["surface"],
                                highlightthickness=1,
                                highlightbackground=PALETTE["line"],
                                xscrollincrement=20)
        hbar = ttk.Scrollbar(chart, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(xscrollcommand=hbar.set)
        self.canvas.pack(fill="x")
        hbar.pack(fill="x")
        self.canvas.bind("<Configure>", lambda _e: self._schedule_draw())
        self.canvas.bind("<MouseWheel>", self._on_chart_wheel)
        ttk.Label(body, text="数据较多时拖动下方滚动条，或在图上按住 Shift 滚动鼠标横向查看"
                             "；本页可上下滚动查看预警清单",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 0))

        # ---------------- 预警清单 ----------------
        ttk.Label(body, text="预警清单", style="H2.TLabel").pack(anchor="w", pady=(18, 6))
        _wrap, self.tree = table(body, ALERT_COLS, height=12, expand=False)
        ttk.Label(body, text="清单行数较多时表格内部也可滚动",
                  style="Muted.TLabel").pack(anchor="w", pady=(6, 0))

        # ---------------- 今日待办 ----------------
        head2 = ttk.Frame(body)
        head2.pack(fill="x", pady=(20, 6))
        ttk.Label(head2, text="今日待办（预警池）", style="H2.TLabel").pack(side="left")
        ttk.Label(head2, text="双击进入「报表与预警」处理",
                  style="Muted.TLabel").pack(side="right")
        _wrap2, self.todo_tree = table(body, (
            ("kind", "类型", 100, "w"), ("subject", "对象", 220, "w"),
            ("message", "内容", 520, "w"), ("due", "到期日", 100, "center"),
            ("state", "状态", 80, "center")), height=8, expand=False)
        self.todo_tree.bind("<Double-1>", lambda _e: self._goto_alerts())

    # ------------------------------------------------------------ 数据
    def refresh(self) -> None:
        conn = self.ctx.conn
        rows = repo.list_ingredients(conn)
        counts = repo.counts(conn)
        expiring = _expiring_ids(conn)

        low = sum(1 for r in rows
                  if float(r["balance"]) < float(r["safety_stock"]))
        self.values["alerts"].configure(text=str(low))
        self.values["expiring"].configure(text=str(len(expiring)))
        try:
            todo = sysm.open_alerts(conn)
        except Exception:
            todo = 0
        self.values["todo"].configure(text=str(todo))
        try:
            open_orders = conn.execute(
                "SELECT COUNT(*) FROM purchase_order "
                "WHERE status IN ('待收货','部分收货')").fetchone()[0]
        except Exception:
            open_orders = 0
        self.values["orders"].configure(text=str(open_orders))
        try:
            soon = len(hr_data.certs_expiring(conn, 30))
        except Exception:
            soon = 0
        self.values["certs"].configure(text=str(soon))
        self.values["menus"].configure(text=str(counts["menus"]))
        self._refresh_todo()

        self._rows = rows
        self._draw_chart()

        clear(self.tree)
        index = 0
        for r in rows:
            is_expiring = int(r["id"]) in expiring
            status = inventory.status_of(float(r["balance"]), float(r["safety_stock"]),
                                         is_expiring)
            if status == "正常":
                continue
            unit = r["unit"]
            if status == "缺货":
                advice = "立即补货，否则当餐无法出菜"
            elif status == "偏低":
                gap = float(r["safety_stock"]) - float(r["balance"])
                advice = f"缺口 {gap:.2f} {unit}，建议列入采购"
            else:
                advice = "临期，优先出菜或走报损"
            self.tree.insert("", "end", values=(
                r["name"], unit, f"{r['balance']:.2f} {unit}",
                f"{r['safety_stock']:.2f} {unit}", status,
                r["nearest_expire"] or "-", advice), tags=row_tags(index, status))
            index += 1
        if index == 0:
            self.tree.insert("", "end", values=(
                "—", "—", "—", "—", "正常", "—", "全部食材库存充足，无预警"), tags=("ok",))

    def _refresh_todo(self) -> None:
        try:
            rows = sysm.list_alerts(self.ctx.conn, status="待处理")
        except Exception:
            rows = []
        clear(self.todo_tree)
        for index, r in enumerate(rows[:60]):
            tag = "danger" if r["level"] == "严重" else "warn"
            self.todo_tree.insert("", "end", values=(
                r["kind"], r["subject"], r["message"], r["due_date"] or "—",
                r["status"]), tags=(tag,))
        if not rows:
            self.todo_tree.insert("", "end", values=(
                "—", "—", "暂无待办，健康证、资质、保质期均在有效期内", "—", "—"),
                tags=("ok",))

    def _goto_alerts(self) -> None:
        try:
            self.winfo_toplevel().show("reports")
        except Exception:
            pass

    # ------------------------------------------------------------ 绘制
    def _on_chart_wheel(self, event):
        """Shift+滚轮横向看图；不按 Shift 时仍纵向滚整页。"""
        shift = bool(getattr(event, "state", 0) & 0x0001)
        if shift:
            self.canvas.xview_scroll(int(-event.delta / 120) * 2, "units")
            return "break"
        if self._page_canvas is not None:
            self._page_canvas.yview_scroll(int(-event.delta / 120), "units")
            return "break"
        return None

    def _schedule_draw(self) -> None:
        if self._draw_job is not None:
            try:
                self.after_cancel(self._draw_job)
            except Exception:
                pass
        self._draw_job = self.after(120, self._run_draw)

    def _run_draw(self) -> None:
        self._draw_job = None
        self._draw_chart()

    def _visible_rows(self, expiring: set[int]) -> list:
        mode = dict(FILTERS).get(self.filter_var.get(), "all")
        rows = []
        for r in self._rows:
            bal, safety = float(r["balance"]), float(r["safety_stock"])
            is_exp = int(r["id"]) in expiring
            if mode == "out" and bal > 0:
                continue
            if mode == "expiring" and not is_exp:
                continue
            if mode == "alert" and not (bal < safety or is_exp):
                continue
            rows.append(r)
        reverse = dict(SORTS).get(self.sort_var.get(), "desc") == "desc"
        rows.sort(key=lambda r: float(r["balance"]), reverse=reverse)
        return rows

    def _draw_chart(self) -> None:
        c = self.canvas
        c.delete("all")
        expiring = _expiring_ids(self.ctx.conn)
        rows = self._visible_rows(expiring)
        if not rows:
            c.configure(scrollregion=(0, 0, max(c.winfo_width(), 320), CHART_H))
            c.create_text(24, CHART_H // 2, anchor="w", text="当前筛选条件下没有数据",
                          font=(FONT, 11), fill=PALETTE["muted"])
            self.peak_label.configure(text="")
            return

        view_w = max(c.winfo_width(), 320)
        plot_h = CHART_H - TOP - BOTTOM
        peak = max(max(float(r["balance"]), float(r["safety_stock"])) for r in rows) or 1.0
        content_w = max(view_w, LEFT + len(rows) * (BAR_W + GAP) + 30)
        c.configure(scrollregion=(0, 0, content_w, CHART_H))

        top_unit = rows[0]["unit"] if len({r["unit"] for r in rows}) == 1 else "单位"
        self.peak_label.configure(text=f"最大值 {peak:.2f} {top_unit}")

        # 纵向网格 + 刻度
        for i in range(5):
            value = peak * i / 4
            y = TOP + plot_h - plot_h * i / 4
            c.create_line(LEFT, y, content_w - 12, y, fill="#E4EDE8")
            c.create_text(LEFT - 10, y, anchor="e", text=f"{value:.1f}",
                          font=(FONT, 9), fill=PALETTE["muted"])

        baseline = TOP + plot_h
        for index, r in enumerate(rows):
            bal = float(r["balance"])
            safety = float(r["safety_stock"])
            status = inventory.status_of(bal, safety, int(r["id"]) in expiring)
            color = {"正常": PALETTE["accent_soft"], "偏低": PALETTE["warn"],
                     "缺货": PALETTE["danger"], "临期": PALETTE["warn"]}[status]
            x = LEFT + index * (BAR_W + GAP) + GAP / 2
            height = plot_h * bal / peak
            top_y = baseline - height
            if height > 0:
                c.create_rectangle(x, top_y, x + BAR_W, baseline, fill=color, outline="")
            else:
                c.create_line(x, baseline - 2, x + BAR_W, baseline - 2,
                              fill=PALETTE["danger"], width=3)

            # 安全库存虚线
            sy = baseline - plot_h * safety / peak
            c.create_line(x - 5, sy, x + BAR_W + 5, sy, fill=PALETTE["text"],
                          dash=(3, 2), width=2)

            # 数值标签：夹在画布内，最高那根也不会被顶部裁掉
            label_y = max(top_y - 8, 18)
            c.create_text(x + BAR_W / 2, label_y, anchor="s",
                          text=f"{bal:.1f}", font=(FONT, 9, "bold"),
                          fill=PALETTE["text"])
            c.create_text(x + BAR_W / 2 + 6, baseline + 8, anchor="ne",
                          angle=45, text=r["name"], font=(FONT, 9),
                          fill=PALETTE["muted"])
