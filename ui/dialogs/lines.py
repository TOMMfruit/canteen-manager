"""单据行编辑器：采购申请、采购订单共用的「食材 + 数量 + 单价」表格。

单据头在页面里填，单据行在这里编：加行、改行、删行，实时算合计。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from ui.dialogs.form import ENTITY, NUMBER, TEXT, ask_form, field
from ui.theme import PALETTE
from ui.widgets import button, clear, table

COLS = (("name", "食材", 170, "w"), ("unit", "单位", 60, "center"),
        ("qty", "数量", 90, "e"), ("price", "单价(元)", 100, "e"),
        ("amount", "金额(元)", 110, "e"), ("note", "备注", 200, "w"))


class LinesDialog(tk.Toplevel):
    def __init__(self, parent, ctx, title: str, subtitle: str = "",
                 lines=None, price_hint: str = "留空取食材参考单价") -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.title(title)
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)
        self.lines: list[dict] = [dict(x) for x in (lines or [])]
        self.result = None
        self._price_hint = price_hint

        wrap = ttk.Frame(self, padding=(20, 16, 20, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=title, style="H1.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(wrap, text=subtitle, style="Muted.TLabel").pack(
                anchor="w", pady=(4, 0))

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(14, 8))
        button(bar, "＋ 添加行", self.on_add, accent=True)
        button(bar, "修改行", self.on_edit)
        button(bar, "删除行", self.on_delete)
        button(bar, "清空", self.on_clear)

        _wrap, self.tree = table(wrap, COLS, height=11)
        self.total = ttk.Label(wrap, text="合计 0.00 元", style="H2.TLabel")
        self.total.pack(anchor="e", pady=(10, 0))

        foot = ttk.Frame(wrap)
        foot.pack(fill="x", pady=(12, 0))
        ttk.Button(foot, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(foot, text="确定", style="Accent.TButton",
                   command=self.on_ok).pack(side="right", padx=(0, 10))

        self.tree.bind("<Double-1>", lambda _e: self.on_edit())
        self.bind("<Escape>", lambda _e: self.destroy())
        self._reload()
        self.update_idletasks()
        self.geometry(f"820x520+{parent.winfo_rootx() + 80}+"
                      f"{parent.winfo_rooty() + 60}")
        try:
            self.grab_set()
        except tk.TclError:
            pass

    # ---------------------------------------------------------- 数据
    def _ingredient(self, ingredient_id: int):
        return self.ctx.conn.execute(
            "SELECT * FROM ingredient WHERE id = ?", (ingredient_id,)).fetchone()

    def _reload(self) -> None:
        clear(self.tree)
        total = 0.0
        for index, line in enumerate(self.lines):
            ing = self._ingredient(int(line["ingredient_id"]))
            name = ing["name"] if ing else f"#{line['ingredient_id']}"
            unit = ing["unit"] if ing else ""
            amount = float(line.get("qty") or 0) * float(line.get("unit_price") or 0)
            total += amount
            self.tree.insert("", "end", iid=str(index), values=(
                name, unit, f"{float(line.get('qty') or 0):g}",
                f"{float(line.get('unit_price') or 0):.2f}",
                f"{amount:.2f}", line.get("note", "")),
                tags=("odd",) if index % 2 else ())
        self.total.configure(text=f"合计 {total:.2f} 元　·　共 {len(self.lines)} 行")

    def _ingredient_choices(self) -> list[tuple[int, str]]:
        rows = self.ctx.conn.execute(
            "SELECT id, name, unit FROM ingredient WHERE is_active = 1 "
            "ORDER BY name").fetchall()
        return [(int(r["id"]), f"{r['name']}（{r['unit']}）") for r in rows]

    def _fields(self) -> list[dict]:
        return [
            field("ingredient_id", "食材", ENTITY, options=self._ingredient_choices(),
                  required=True, hint="已添加过的食材会合并数量"),
            field("qty", "数量", NUMBER, required=True, width=18,
                  hint="支持小数，如 12.5"),
            field("unit_price", "单价(元)", NUMBER, width=18,
                  hint=self._price_hint),
            field("note", "备注", TEXT, width=26),
        ]

    # ---------------------------------------------------------- 动作
    def on_add(self) -> None:
        values = ask_form(self, "添加单据行", self._fields(), width=460)
        if not values:
            return
        try:
            gid = int(values["ingredient_id"])
            qty = float(values["qty"] or 0)
        except (TypeError, ValueError):
            messagebox.showerror("数量不合法", "请填写正确的食材与数量", parent=self)
            return
        if qty <= 0:
            messagebox.showerror("数量不合法", "数量必须大于 0", parent=self)
            return
        price = float(values["unit_price"] or 0)
        if not price:
            ing = self._ingredient(gid)
            price = float(ing["current_price"]) if ing else 0.0
        for line in self.lines:
            if int(line["ingredient_id"]) == gid:
                line["qty"] = round(float(line["qty"]) + qty, 3)
                if price:
                    line["unit_price"] = price
                self._reload()
                return
        self.lines.append({"ingredient_id": gid, "qty": qty,
                           "unit_price": price, "note": values.get("note", "")})
        self._reload()

    def on_edit(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请先选择一行", parent=self)
            return
        index = int(sel[0])
        line = self.lines[index]
        values = ask_form(self, "修改单据行", self._fields(), initial=line,
                          width=460)
        if not values:
            return
        try:
            qty = float(values["qty"] or 0)
        except (TypeError, ValueError):
            return
        if qty <= 0:
            messagebox.showerror("数量不合法", "数量必须大于 0", parent=self)
            return
        line.update({"ingredient_id": int(values["ingredient_id"]),
                     "qty": qty,
                     "unit_price": float(values["unit_price"] or 0),
                     "note": values.get("note", "")})
        self._reload()

    def on_delete(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        del self.lines[int(sel[0])]
        self._reload()

    def on_clear(self) -> None:
        if self.lines and messagebox.askyesno("清空", "确定清空所有单据行？",
                                              parent=self):
            self.lines = []
            self._reload()

    def on_ok(self) -> None:
        if not self.lines:
            messagebox.showinfo("没有明细", "请至少添加一行食材", parent=self)
            return
        self.result = list(self.lines)
        self.destroy()

    def show(self):
        self.wait_window(self)
        return self.result


__all__ = ["LinesDialog"]
