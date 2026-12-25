"""整天编排：一次建好早餐 / 午餐 / 晚餐三张菜单，日期在此确定。"""
from __future__ import annotations

import sqlite3
import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk

from core import repo
from ui.theme import FONT, PALETTE, SIZE_BODY
from ui.widgets import field_label

MEALS = (("breakfast", "早餐", "早餐"), ("lunch", "午餐", "午餐"),
         ("dinner", "晚餐", "晚餐"))


class DayPlanDialog(tk.Toplevel):
    def __init__(self, master, ctx, on_done=None) -> None:
        super().__init__(master)
        self.ctx = ctx
        self.on_done = on_done
        self.title("整天编排")
        self.resizable(False, False)
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(24, 18, 24, 16))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="整天编排", style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="一次建好早 / 午 / 晚三张菜单；名称可自定义，发布日期到发布时还能改",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 16))

        form = ttk.Frame(wrap, style="Surface.TFrame", padding=(18, 14))
        form.pack(fill="x")
        field_label(form, "供餐日期", 0)
        self.date_var = tk.StringVar(value=date.today().isoformat())
        ttk.Entry(form, textvariable=self.date_var, width=16,
                  font=(FONT, SIZE_BODY)).grid(row=0, column=1, sticky="w")
        ttk.Label(form, text="格式 YYYY-MM-DD", style="SurfaceMuted.TLabel").grid(
            row=0, column=2, sticky="w", padx=(10, 0))

        self.rows: list[tuple[str, tk.BooleanVar, tk.StringVar]] = []
        for index, (key, label, _default) in enumerate(MEALS, start=1):
            enabled = tk.BooleanVar(value=True)
            title = tk.StringVar(value="")
            ttk.Checkbutton(form, text=label, variable=enabled).grid(
                row=index, column=0, sticky="w", pady=7)
            ttk.Label(form, text="菜单标题（可空）", style="Surface.TLabel").grid(
                row=index, column=1, sticky="e", padx=(0, 10))
            ttk.Entry(form, textvariable=title, width=24,
                      font=(FONT, SIZE_BODY)).grid(row=index, column=2, sticky="w")
            self.rows.append((key, enabled, title))

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(18, 0))
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="创建菜单", style="Accent.TButton",
                   command=self.on_create).pack(side="right", padx=(0, 8))

    def on_create(self) -> None:
        raw = self.date_var.get().strip()
        try:
            date.fromisoformat(raw)
        except ValueError:
            messagebox.showerror("日期无效", "格式应为 YYYY-MM-DD", parent=self)
            return
        created = skipped = 0
        try:
            with self.ctx.conn:
                for key, enabled, title in self.rows:
                    if not enabled.get():
                        continue
                    if repo.find_menu(self.ctx.conn, raw, key):
                        skipped += 1
                        continue
                    repo.insert_menu(self.ctx.conn, key, raw, "",
                                     title.get().strip(), self.ctx.operator)
                    created += 1
        except sqlite3.IntegrityError:
            messagebox.showerror("无法创建", "该日期已存在同餐次菜单", parent=self)
            return
        if self.on_done:
            self.on_done()
        self.destroy()
        messagebox.showinfo(
            "已完成",
            f"{raw} 新建 {created} 张菜单"
            + (f"，跳过 {skipped} 张（当天同餐次已存在）" if skipped else "")
            + "。\n接下来可逐餐「编排菜品」。")
