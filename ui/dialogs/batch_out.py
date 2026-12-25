"""批量出库：一次登记多种食材的领用量，全部在同一事务内完成。"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from core import repo
from core.errors import ServiceError
from core.services import inventory
from ui.theme import FONT, PALETTE
from ui.widgets import SearchCombo, clear, row_tags, table

COLS = (("name", "食材", 150, "w"), ("unit", "单位", 70, "center"),
        ("qty", "出库数量", 110, "e"), ("available", "可出结存", 120, "e"),
        ("warn", "提示", 200, "w"))


class BatchOutDialog(tk.Toplevel):
    def __init__(self, master, ctx, on_done=None) -> None:
        super().__init__(master)
        self.ctx = ctx
        self.on_done = on_done
        self.lines: list[dict] = []
        self.ing_map: dict[str, dict] = {}

        self.title("批量出库")
        self.geometry("880x620")
        self.minsize(760, 540)
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(24, 18, 24, 16))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="批量出库", style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="逐条添加食材与数量；确认后一次事务全部扣减，任一条不足则整批回滚",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 14))

        # ---------------- 添加区 ----------------
        add = ttk.Frame(wrap, style="Surface.TFrame", padding=(16, 12))
        add.pack(fill="x")
        ttk.Label(add, text="食材", style="Surface.TLabel").pack(side="left")
        self.combo = SearchCombo(add, width=26)
        self.combo.pack(side="left", padx=(8, 14))
        self.combo.set_items(self._ingredient_labels())
        ttk.Label(add, text="数量", style="Surface.TLabel").pack(side="left")
        self.qty_var = tk.StringVar()
        qty_entry = ttk.Entry(add, textvariable=self.qty_var, width=10,
                              font=(FONT, 11))
        qty_entry.pack(side="left", padx=(8, 14))
        qty_entry.bind("<Return>", lambda _e: self.on_add())
        ttk.Button(add, text="加入清单", style="Accent.TButton",
                   command=self.on_add).pack(side="left")
        self.hint = ttk.Label(add, text="", style="SurfaceMuted.TLabel")
        self.hint.pack(side="left", padx=12)
        self.combo.bind("<<ComboboxSelected>>", lambda _e: self._show_available())
        self.combo.bind("<KeyRelease>", lambda _e: self._show_available(), add="+")

        # ---------------- 清单 ----------------
        _wrap, self.tree = table(wrap, COLS, height=10, expand=True)
        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(10, 0))
        ttk.Button(bar, text="移除选中", command=self.on_remove).pack(side="left")
        ttk.Button(bar, text="清空", command=self.on_clear).pack(side="left", padx=8)
        ttk.Label(bar, text="领用部门", style="Muted.TLabel").pack(side="left", padx=(16, 6))
        names = repo.department_names(self.ctx.conn) or ["后厨一班"]
        self.dept_var = tk.StringVar(value=names[0])
        ttk.Combobox(bar, textvariable=self.dept_var, values=names, width=16,
                     state="readonly", font=(FONT, 10)).pack(side="left")
        self.total = ttk.Label(bar, text="已添加 0 项", style="Muted.TLabel")
        self.total.pack(side="right")

        foot = ttk.Frame(wrap)
        foot.pack(fill="x", pady=(14, 0))
        ttk.Button(foot, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(foot, text="确认出库", style="Accent.TButton",
                   command=self.on_confirm).pack(side="right", padx=(0, 8))

        self._show_available()

    # ------------------------------------------------------------ 数据
    def _ingredient_labels(self) -> list[str]:
        labels = []
        for ing in repo.list_ingredients(self.ctx.conn):
            label = f"{ing['name']}（{ing['unit']}）"
            self.ing_map[label] = {
                "id": int(ing["id"]), "name": ing["name"], "unit": ing["unit"],
            }
            labels.append(label)
        return labels

    def _available(self, ingredient_id: int) -> float:
        total = sum(float(b["remaining"])
                    for b in repo.fefo_batches(self.ctx.conn, ingredient_id))
        return round(total, 3)

    def _show_available(self) -> None:
        item = self.ing_map.get(self.combo.value())
        if not item:
            self.hint.configure(text="")
            return
        avail = self._available(item["id"])
        self.hint.configure(text=f"可出 {avail:.2f} {item['unit']}")

    # ------------------------------------------------------------ 清单操作
    def on_add(self) -> None:
        item = self.ing_map.get(self.combo.value())
        if item is None:
            messagebox.showinfo("未选择", "请先选择食材（可输入关键字筛选）", parent=self)
            return
        try:
            qty = round(float(self.qty_var.get()), 3)
        except ValueError:
            messagebox.showerror("数量无效", "出库数量必须是数字", parent=self)
            return
        if qty <= 0:
            messagebox.showerror("数量无效", "出库数量必须大于 0", parent=self)
            return

        exists = next((x for x in self.lines if x["id"] == item["id"]), None)
        pending = (exists["qty"] if exists else 0.0) + qty
        avail = self._available(item["id"])
        if pending > avail + 1e-9:
            messagebox.showerror(
                "数量超出",
                f"{item['name']} 可出结存 {avail:.2f} {item['unit']}，"
                f"本次合计 {pending:.2f} {item['unit']}", parent=self)
            return

        if exists:
            exists["qty"] = round(pending, 3)
        else:
            self.lines.append({"id": item["id"], "name": item["name"],
                               "unit": item["unit"], "qty": qty,
                               "available": avail})
        self.qty_var.set("")
        self.combo.focus_set()
        self._refresh()

    def on_remove(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        index = int(sel[0])
        if 0 <= index < len(self.lines):
            self.lines.pop(index)
        self._refresh()

    def on_clear(self) -> None:
        self.lines.clear()
        self._refresh()

    def _refresh(self) -> None:
        clear(self.tree)
        for index, line in enumerate(self.lines):
            short = line["qty"] > line["available"] + 1e-9
            self.tree.insert("", "end", iid=str(index), values=(
                line["name"], line["unit"], f"{line['qty']:.2f}",
                f"{line['available']:.2f}",
                "超出可出结存" if short else ""),
                tags=row_tags(index, "缺口" if short else None))
        self.total.configure(text=f"已添加 {len(self.lines)} 项")
        self._show_available()

    # ------------------------------------------------------------ 提交
    def on_confirm(self) -> None:
        if not self.lines:
            messagebox.showinfo("清单为空", "请先添加要出库的食材", parent=self)
            return
        payload = [(line["id"], line["qty"]) for line in self.lines]
        try:
            res = inventory.stock_out_many(self.ctx.conn, payload,
                                           self.ctx.operator,
                                           self.dept_var.get().strip())
        except ServiceError as exc:
            messagebox.showerror("无法出库", str(exc), parent=self)
            return
        detail = "\n".join(
            f"  {d['name']}  -{d['qty']:g} {d['unit']}   余 {d['balance']:g}"
            for d in res["details"])
        if self.on_done:
            self.on_done()
        self.destroy()
        messagebox.showinfo(
            "批量出库完成",
            f"共 {res['count']} 种食材，合计 {res['total']:g}\n{detail}")
