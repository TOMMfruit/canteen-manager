"""导入确认：显示文件概要，并让用户自己决定要不要备份当前数据。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui.theme import PALETTE

ROWS = (("name", "文件"), ("modified", "修改时间"), ("version", "数据结构版本"),
        ("ingredients", "食材"), ("menus", "菜单"), ("transactions", "流水"),
        ("versions", "版本快照"))


class ImportConfirmDialog(tk.Toplevel):
    """返回 (是否导入, 是否备份当前数据)。"""

    def __init__(self, master, info: dict) -> None:
        super().__init__(master)
        self.ok = False
        self.backup_var = tk.BooleanVar(value=False)

        self.title("确认导入")
        self.resizable(False, False)
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(24, 18, 24, 16))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="确认恢复备份", style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="导入会用选中的文件替换当前全部数据",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 14))

        card = ttk.Frame(wrap, style="Surface.TFrame", padding=(18, 14))
        card.pack(fill="x")
        for index, (key, label) in enumerate(ROWS):
            ttk.Label(card, text=label, style="SurfaceMuted.TLabel").grid(
                row=index, column=0, sticky="e", padx=(0, 14), pady=4)
            value = info.get(key)
            if key == "size":
                value = f"{float(info.get('size', 0)) / 1024:.0f} KB"
            if key == "version":
                value = f"v{value}"
            ttk.Label(card, text=str(value), style="Surface.TLabel").grid(
                row=index, column=1, sticky="w", pady=4)

        opts = ttk.Frame(wrap, style="Surface.TFrame", padding=(18, 12))
        opts.pack(fill="x", pady=(12, 0))
        ttk.Checkbutton(opts, text="导入前备份当前数据（存到 backup/ 目录）",
                        variable=self.backup_var).pack(anchor="w")
        ttk.Label(opts, text="不勾选则直接替换，当前数据无法找回",
                  style="SurfaceMuted.TLabel").pack(anchor="w", pady=(4, 0))

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(18, 0))
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="导入", style="Accent.TButton",
                   command=self._confirm).pack(side="right", padx=(0, 8))

        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()
        self.update_idletasks()
        self._center(master)

    def _center(self, master) -> None:
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        x = (self.winfo_screenwidth() - w) // 2
        y = max((self.winfo_screenheight() - h) // 3, 20)
        self.geometry(f"+{x}+{y}")

    def _confirm(self) -> None:
        self.ok = True
        self.destroy()

    def ask(self) -> tuple[bool, bool]:
        self.wait_window()
        return self.ok, bool(self.backup_var.get())
