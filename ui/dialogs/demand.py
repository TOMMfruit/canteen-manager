"""食材需求换算：菜单计划份数 × 配料用量 → 与结存对比出缺口。

这是把库存域与菜单域接通的那个接口的界面形态。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from core import repo
from core.services import catalog
from ui.dialogs.menu import menu_display
from ui.theme import PALETTE
from ui.widgets import clear, row_tags, table

MEAL = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}
COLS = (("name", "食材", 150, "w"), ("unit", "单位", 60, "center"),
        ("demand", "需求量", 110, "e"), ("balance", "当前结存", 110, "e"),
        ("gap", "缺口", 110, "e"), ("status", "判定", 80, "center"))


class DemandDialog(tk.Toplevel):
    def __init__(self, master, ctx, menu_id: int, on_done=None) -> None:
        super().__init__(master)
        self.ctx = ctx
        self.menu_id = menu_id
        menu = repo.get_menu(ctx.conn, menu_id)
        self.title(f"食材需求 · {menu_display(menu)}")
        self.geometry("860x560")
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(20, 16, 20, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="食材需求与缺口", style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="需求 = Σ(计划份数 × 净用量 ÷ 出成率)；缺口为正表示需要采购",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 12))

        self.summary = ttk.Frame(wrap, style="Surface.TFrame", padding=(16, 12))
        self.summary.pack(fill="x", pady=(0, 12))
        self.summary_label = ttk.Label(self.summary, text="",
                                       style="Surface.TLabel", justify="left")
        self.summary_label.pack(anchor="w")

        body = ttk.Frame(wrap)
        body.pack(fill="both", expand=True)
        _wrap, self.tree = table(body, COLS, height=12, expand=True)

        self.warn_label = ttk.Label(wrap, text="", style="Warn.TLabel")
        self.warn_label.pack(anchor="w", pady=(10, 0))

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="刷新", command=self.refresh).pack(side="left")
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right")

        self.refresh()

    def refresh(self) -> None:
        data = catalog.menu_demand(self.ctx.conn, self.menu_id)
        items = data["items"]
        clear(self.tree)
        for i, it in enumerate(items):
            self.tree.insert("", "end", values=(
                it["name"], it["unit"], f"{it['demand']:.3f}",
                f"{it['balance']:.3f}",
                f"{it['gap']:+.3f}" if it["gap"] > 0 else "-",
                it["status"]), tags=row_tags(i, it["status"]))

        total_portions = sum(int(m["planned_portions"])
                             for m in repo.list_menu_items(self.ctx.conn, self.menu_id))
        total_demand = sum(it["demand"] for it in items)
        self.summary_label.configure(text=(
            f"涉及食材 {len(items)} 种    ·    计划份数合计 {total_portions} 份"
            f"    ·    需求总量 {total_demand:.2f}\n"
            f"存在缺口 {data['gap_count']} 项"
            + ("    ·    建议生成采购单" if data["gap_count"] else "    ·    库存可覆盖本餐")
        ))

        missing = data["missing"]
        if missing:
            names = "、".join(m["name"] for m in missing)
            self.warn_label.configure(text=f"⚠ 以下菜品未维护配料，需求被低估：{names}")
        else:
            self.warn_label.configure(text="")
