"""多选菜品对话框：一次勾选多道菜，用于按菜单批量登记营业额。

Treeview 用 extended 选择模式，Ctrl/Shift 可多选，也支持双击直接提交。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui.theme import FONT, PALETTE
from ui.widgets import button, clear, table

COLS = (("name", "菜品", 220, "w"), ("category", "分类", 90, "center"),
        ("price", "售价", 90, "e"), ("note", "说明", 260, "w"))


class MultiPickDialog(tk.Toplevel):
    """items: [(id, 名称, 分类, 售价)]；返回选中的 id 列表（None = 取消）。"""

    def __init__(self, master, title: str, items: list[tuple],
                 note: str = "") -> None:
        super().__init__(master)
        self.result: list[int] | None = None
        self.title(title)
        self.geometry("720x520")
        self.minsize(560, 380)
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(20, 16, 20, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=title, style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text=note or "按住 Ctrl 或 Shift 可多选；双击直接确认",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 10))

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(0, 8))
        self.search = tk.StringVar()
        ttk.Label(bar, text="搜索", style="Muted.TLabel").pack(side="left")
        entry = ttk.Entry(bar, textvariable=self.search, width=22)
        entry.pack(side="left", padx=(4, 8))
        entry.bind("<KeyRelease>", lambda _e: self._fill())
        button(bar, "全选可见", self._select_all)
        button(bar, "清空选择", lambda: self.tree.selection_remove(
            *self.tree.get_children()))

        self.count = ttk.Label(wrap, text="", style="Muted.TLabel")
        self.count.pack(anchor="w", pady=(0, 6))

        _wrap, self.tree = table(wrap, COLS, height=12, selectmode="extended")
        self.tree.bind("<Double-1>", lambda _e: self._ok())
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_count())

        foot = ttk.Frame(wrap)
        foot.pack(fill="x", pady=(10, 0))
        ttk.Button(foot, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(foot, text="确认", style="Accent.TButton",
                   command=self._ok).pack(side="right", padx=(0, 10))

        self._items = list(items)
        self._fill()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        self._center(master)
        try:
            self.grab_set()
        except tk.TclError:
            pass

    # ---------------------------------------------------------- 内部
    def _fill(self) -> None:
        clear(self.tree)
        keyword = self.search.get().strip().lower()
        for item in self._items:
            item_id, name = int(item[0]), str(item[1])
            category = str(item[2]) if len(item) > 2 else ""
            price = float(item[3]) if len(item) > 3 else 0.0
            if keyword and keyword not in name.lower() and keyword not in category.lower():
                continue
            self.tree.insert("", "end", iid=str(item_id),
                             values=(name, category or "—", f"{price:.2f}", ""))

    def _select_all(self) -> None:
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(*children)

    def _update_count(self) -> None:
        self.count.configure(text=f"已选 {len(self.tree.selection())} 道菜")

    def _ok(self) -> None:
        picked = [int(i) for i in self.tree.selection()]
        if not picked:
            self.count.configure(text="请至少选择一道菜")
            return
        self.result = picked
        self.destroy()

    def _center(self, master) -> None:
        try:
            px, py = master.winfo_rootx(), master.winfo_rooty()
        except tk.TclError:
            return
        x = max(px + 60, 30)
        y = max(py + 40, 30)
        self.geometry(f"+{x}+{y}")

    def show(self) -> list[int] | None:
        self.wait_window(self)
        return self.result


__all__ = ["MultiPickDialog", "FONT"]
