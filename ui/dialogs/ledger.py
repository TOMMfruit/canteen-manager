"""流水明细：滚动余额 + 冲正入口。"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from core import repo
from core.errors import ServiceError
from core.services import inventory
from ui.theme import PALETTE

TYPE_LABEL = {"in": "入库", "out": "领用", "waste": "报损",
              "adjust": "盘点", "reversal": "冲正"}
TYPE_COLOR = {"in": PALETTE["ok"], "out": PALETTE["muted"], "waste": PALETTE["danger"],
              "adjust": PALETTE["warn"], "reversal": PALETTE["accent"]}


class LedgerDialog(tk.Toplevel):
    COLS = (
        ("time", "发生时间", 150, "w"),
        ("type", "类型", 70, "center"),
        ("qty", "数量", 90, "e"),
        ("price", "单价", 80, "e"),
        ("operator", "操作人", 90, "center"),
        ("note", "备注", 220, "w"),
        ("bal", "余额", 90, "e"),
    )

    def __init__(self, master, ctx, ingredient_id: int, on_done=None) -> None:
        super().__init__(master)
        self.ctx = ctx
        self.ingredient_id = ingredient_id
        self.on_done = on_done
        ing = repo.get_ingredient(ctx.conn, ingredient_id)
        self.title(f"库存流水 · {ing['name'] if ing else ingredient_id}")
        self.geometry("980x520")
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(18, 14, 18, 12))
        wrap.pack(fill="both", expand=True)
        head = ttk.Frame(wrap)
        head.pack(fill="x")
        ttk.Label(head, text=f"{ing['name']} 流水明细", style="H1.TLabel").pack(side="left")
        self.balance_label = ttk.Label(head, text="", style="H2.TLabel")
        self.balance_label.pack(side="right")
        ttk.Label(wrap, text="流水只追加不可改；录错请用「冲正」生成反向记录",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 10))

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Button(bar, text="冲正选中流水", command=self.on_reverse).pack(side="left")
        ttk.Button(bar, text="刷新", command=self.refresh).pack(side="left", padx=8)
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right")

        table = ttk.Frame(wrap)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=[c[0] for c in self.COLS],
                                 show="headings", selectmode="browse")
        for key, text, width, anchor in self.COLS:
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor)
        for tx_type, color in TYPE_COLOR.items():
            self.tree.tag_configure(tx_type, foreground=color)
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        sb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=sb.set)

        self.refresh()

    def refresh(self) -> None:
        rows = repo.list_tx(self.ctx.conn, self.ingredient_id)   # 全量，余额才准
        running = 0.0
        records = []
        for r in rows:
            running = round(running + float(r["quantity"]), 3)
            records.append((r, running))
        self.tree.delete(*self.tree.get_children())
        for r, bal in reversed(records):
            self.tree.insert("", "end", iid=str(r["id"]), values=(
                r["occurred_at"], TYPE_LABEL.get(r["tx_type"], r["tx_type"]),
                f"{r['quantity']:+.3f}", f"{r['unit_price']:.2f}",
                r["operator"], r["note"], f"{bal:.3f}"),
                tags=(r["tx_type"],))
        self.balance_label.configure(
            text=f"结存 {repo.balance(self.ctx.conn, self.ingredient_id):.3f}")

    def on_reverse(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请选择要冲正的流水", parent=self)
            return
        from .menu import PromptDialog

        reason = PromptDialog(self, "冲正流水", "冲正原因（必填）",
                              "例如：重复录入，冲正后重记一笔").ask()
        if not reason:
            return
        try:
            res = inventory.reverse(self.ctx.conn, int(sel[0]), reason, self.ctx.operator)
        except ServiceError as exc:
            messagebox.showerror("无法冲正", str(exc), parent=self)
            return
        self.refresh()
        if self.on_done:
            self.on_done()
        messagebox.showinfo("已冲正", f"已生成反向记录\n当前结存 {res['balance']:.3f}",
                            parent=self)
