"""采购建议窗：系统算出缺多少，人勾一遍，直接变成采购申请。

口径：建议量 = 安全库存 + 预计消耗 × 备货天数 − 当前结存。
预计消耗优先看已排菜单（食堂先排菜再采购），没有菜单数据时退回历史出库。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from core.errors import ServiceError
from core.services import smart
from ui.theme import FONT, PALETTE, SIZE_BODY
from ui.widgets import button, clear, table

TAG = {"缺货": "danger", "低于安全库存": "warn"}   # 常规补货不上色，免得整屏都是绿的

COLS = (("name", "食材", 132, "w"), ("category", "分类", 76, "w"),
        ("balance", "结存", 72, "e"), ("safety", "安全库存", 86, "e"),
        ("daily", "日均用量", 86, "e"), ("suggest_qty", "建议采购", 96, "e"),
        ("amount", "预估金额", 96, "e"), ("urgency", "紧急度", 100, "center"),
        ("reason", "依据", 240, "w"))


class SuggestDialog(tk.Toplevel):
    def __init__(self, parent, ctx, on_done=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.on_done = on_done
        self.rows: list[dict] = []

        self.title("采购建议")
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)
        self.geometry("1120x640")
        self.minsize(940, 520)

        wrap = ttk.Frame(self, padding=(22, 16, 22, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="采购建议", style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap,
                  text="建议量 = 安全库存 + 预计消耗 × 备货天数 − 当前结存；"
                       "按住 Ctrl / Shift 多选，或点「全选待补」后生成申请。",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 12))

        form = ttk.Frame(wrap)
        form.pack(fill="x")
        self.horizon = tk.StringVar(value="7")
        ttk.Label(form, text="备货天数", style="Muted.TLabel").pack(side="left",
                                                                padx=(0, 6))
        ttk.Spinbox(form, from_=1, to=60, textvariable=self.horizon, width=5,
                    font=(FONT, SIZE_BODY)).pack(side="left", padx=(0, 16))
        button(form, "重新计算", self.on_load)
        button(form, "全选待补", self.on_select_all)
        button(form, "清空选择", self.on_select_none)

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(14, 6))
        button(bar, "生成采购申请", self.on_create, accent=True)
        button(bar, "关闭", self.destroy)

        self.summary = ttk.Label(wrap, text="", style="Muted.TLabel")
        self.summary.pack(anchor="w", pady=(0, 6))

        wrap2, self.tree = table(wrap, COLS, height=15, selectmode="extended")
        wrap2.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_summary())

    # ---------------------------------------------------------- 取数
    def on_load(self) -> None:
        try:
            horizon = int(self.horizon.get())
        except ValueError:
            messagebox.showwarning("天数无效", "备货天数请填 1 ~ 60 的整数", parent=self)
            return
        try:
            self.rows = smart.purchase_suggestions(self.ctx.conn, horizon_days=horizon)
        except ServiceError as exc:
            messagebox.showerror("无法计算", str(exc), parent=self)
            return
        clear(self.tree)
        drawn = []
        for index, row in enumerate(self.rows):
            cells = [row["name"], row["category"], f"{row['balance']:.1f}",
                     f"{row['safety']:.1f}", f"{row['daily']:.2f}",
                     f"{row['suggest_qty']:.1f} {row['unit']}",
                     f"{row['amount']:.2f}", row["urgency"], row["reason"]]
            drawn.append(cells)
            tag = TAG.get(row["urgency"])
            # 紧急/缺货才上色，其余走斑马纹，免得整屏都是告警色
            tags = (tag,) if tag else (("odd",) if index % 2 else ())
            self.tree.insert("", "end", iid=str(row["ingredient_id"]), values=cells,
                             tags=tags)
        from ui.widgets import autosize
        autosize(self.tree, COLS, drawn, max_width=280)
        self._update_summary()

    def _selected(self) -> list[dict]:
        picked = set(self.tree.selection())
        return [r for r in self.rows if str(r["ingredient_id"]) in picked]

    def _update_summary(self) -> None:
        chosen = self._selected()
        if not self.rows:
            self.summary.configure(text="暂无需要补货的食材")
            return
        urgent = sum(1 for r in self.rows if r["urgency"] != "常规补货")
        self.summary.configure(
            text=f"共 {len(self.rows)} 项待补（其中 {urgent} 项低于安全库存）· "
                 f"已选 {len(chosen)} 项 · "
                 f"预估 ¥{sum(r['amount'] for r in chosen):,.2f}")

    def on_select_all(self) -> None:
        self.tree.selection_set([str(r["ingredient_id"]) for r in self.rows
                                 if r["urgency"] != "常规补货"] or
                                [str(r["ingredient_id"]) for r in self.rows])
        self._update_summary()

    def on_select_none(self) -> None:
        self.tree.selection_remove(self.tree.selection())
        self._update_summary()

    # ---------------------------------------------------------- 生成申请
    def on_create(self) -> None:
        chosen = self._selected()
        if not chosen:
            messagebox.showinfo("未选择", "请先选中要采购的食材", parent=self)
            return
        try:
            request_id = smart.create_request_from_suggestions(
                self.ctx.conn, chosen, self.ctx.operator)
        except ServiceError as exc:
            messagebox.showerror("生成失败", str(exc), parent=self)
            return
        total = sum(r["amount"] for r in chosen)
        messagebox.showinfo(
            "已生成采购申请",
            f"共 {len(chosen)} 项，预估 ¥{total:,.2f}，状态为「待审批」。\n"
            "可在采购页「采购申请」页签继续审批下单。",
            parent=self)
        if self.on_done:
            self.on_done()
        try:
            self.winfo_toplevel().event_generate("<<RequestCreated>>")
        except tk.TclError:
            pass
        self.destroy()
