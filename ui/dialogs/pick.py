"""从多个候选数据文件里挑一个导入。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from core.services import backup
from ui.theme import PALETTE
from ui.widgets import table

COLS = (("name", "文件", 300, "w"), ("size", "大小", 100, "e"),
        ("modified", "修改时间", 150, "center"), ("version", "版本", 70, "center"),
        ("ing", "食材", 80, "e"), ("menu", "菜单", 80, "e"),
        ("tx", "流水", 80, "e"))


class PickDatabaseDialog(tk.Toplevel):
    """传入候选路径列表，返回用户选中的那个（None = 取消）。"""

    def __init__(self, master, paths: list, title: str = "选择要导入的数据") -> None:
        super().__init__(master)
        self.choice = None
        self._rows: list[dict] = []

        self.title(title)
        self.geometry("900x460")
        self.minsize(760, 380)
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(22, 16, 22, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=title, style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="双击或选中后点「导入所选」；已存在的备份也会一并列出",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 12))

        _wrap, self.tree = table(wrap, COLS, height=10, expand=True)
        self.tree.bind("<Double-1>", lambda _e: self._confirm())

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="导入所选", style="Accent.TButton",
                   command=self._confirm).pack(side="right", padx=(0, 8))

        self._load(paths)

    def _load(self, paths: list) -> None:
        for path in paths:
            try:
                info = backup.inspect_database(path)
            except Exception as exc:
                self.tree.insert("", "end", values=(str(path), "无法读取", "-", "-",
                                                    "-", "-", "-"))
                continue
            self._rows.append(info)
            index = len(self._rows) - 1
            self.tree.insert("", "end", iid=str(index), values=(
                info["name"], f"{info['size'] / 1024:.0f} KB", info["modified"],
                f"v{info['version']}", info["ingredients"], info["menus"],
                info["transactions"]))
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])

    def _confirm(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        try:
            self.choice = self._rows[int(sel[0])]["path"]
        except (ValueError, IndexError):
            return
        self.destroy()

    def ask(self):
        self.wait_window()
        return self.choice
