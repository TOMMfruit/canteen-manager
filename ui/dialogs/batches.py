"""批次明细：看清同一食材的「旧批 / 新批」，临期与过期一目了然。

一次入库 = 一个独立批次，批次号含日期序号，永不复用；
先到期先出（FEFO）保证旧货先被消耗，新货不会和旧货混在一起。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from core import repo
from core.services import inventory
from ui.theme import PALETTE
from ui.widgets import clear, row_tags, table

COLS = (("batch", "批次号", 150, "w"), ("created", "入库时间", 150, "w"),
        ("prod", "生产日期", 110, "center"), ("expire", "到期日", 110, "center"),
        ("qty_in", "入库量", 95, "e"), ("remain", "剩余量", 95, "e"),
        ("price", "入库单价", 105, "e"), ("supplier", "供应商", 130, "w"),
        ("status", "状态", 90, "center"))

TAG = {"已用完": None, "已过期": "danger", "临期": "warn", "正常": "ok"}  # 备用别名


class BatchesDialog(tk.Toplevel):
    def __init__(self, master, ctx, ingredient_id: int, on_done=None) -> None:
        super().__init__(master)
        self.ctx = ctx
        self.ingredient_id = ingredient_id
        self.on_done = on_done
        self._rows: list = []
        self.ing = repo.get_ingredient(ctx.conn, ingredient_id)
        unit = self.ing["unit"] if self.ing else ""

        self.title(f"批次明细 · {self.ing['name'] if self.ing else ''}")
        self.geometry("1080x620")
        self.minsize(900, 520)
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(24, 18, 24, 16))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=f"{self.ing['name'] if self.ing else ''} 批次明细",
                  style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="每次入库生成独立批次；出库按到期日先到期先出，"
                             "临期与过期批次会单独标色",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 12))

        self.summary = ttk.Label(wrap, text="", style="Muted.TLabel")
        self.summary.pack(anchor="w", pady=(0, 8))

        _wrap, self.tree = table(wrap, COLS, height=14, expand=True)

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="报损选中批次", command=self.on_waste).pack(side="left")
        ttk.Button(bar, text="刷新", command=self.refresh).pack(side="left", padx=8)
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right")

        self.refresh()

    # ------------------------------------------------------------ 数据
    def refresh(self) -> None:
        rows = repo.list_batches(self.ctx.conn, self.ingredient_id)
        self._rows = rows
        clear(self.tree)
        today = None
        in_use = expiring = expired = 0
        for index, batch in enumerate(rows):
            status = inventory.batch_status(batch, today)
            if status != "已用完":
                in_use += 1
            expiring += 1 if status == "临期" else 0
            expired += 1 if status == "已过期" else 0
            self.tree.insert("", "end", iid=str(batch["id"]), values=(
                batch["batch_no"], batch["created_at"],
                batch["production_date"] or "-", batch["expire_date"] or "不限",
                f"{float(batch['quantity_in']):.2f}",
                f"{float(batch['remaining']):.2f}",
                f"{float(batch['unit_price']):.2f}",
                batch["supplier"] or "-", status),
                tags=row_tags(index, status))
        unit = self.ing["unit"] if self.ing else ""
        total = sum(float(b["remaining"]) for b in rows)
        self.summary.configure(
            text=f"共 {len(rows)} 个批次　·　在用 {in_use} 个　·　临期 {expiring} 个"
                 f"　·　已过期 {expired} 个　·　剩余合计 {total:.2f} {unit}")

    # ------------------------------------------------------------ 操作
    def on_waste(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请选择要报损的批次", parent=self)
            return
        batch = next((b for b in self._rows if int(b["id"]) == int(sel[0])), None)
        if batch is None:
            return
        if float(batch["remaining"]) <= 0:
            messagebox.showinfo("无需报损", "该批次已经没有余量", parent=self)
            return
        from ui.dialogs.stock import StockDialog

        dialog = StockDialog(self, self.ctx, self.ing, "waste",
                             on_done=self._after_waste)
        label = f"{batch['batch_no']}（余 {float(batch['remaining']):g}）"
        if label in dialog.batch_map:
            dialog.vars["batch"].set(label)

    def _after_waste(self) -> None:
        self.refresh()
        if self.on_done:
            self.on_done()
