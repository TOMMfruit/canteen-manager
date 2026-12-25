"""部门管理：出库领用时从这里选，不再手输。"""
from __future__ import annotations

import sqlite3
from tkinter import messagebox, ttk

from core import repo
from ui.dialogs.menu import PromptDialog
from ui.widgets import autofit, button, clear, page_header, row_tags, table, toolbar

COLS = (("name", "部门名称", 220, "w"), ("note", "说明", 320, "w"),
        ("state", "状态", 100, "center"), ("created", "创建时间", 170, "center"),
        ("refs", "本月出库笔数", 130, "e"))


class DepartmentsPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 16))
        self.ctx = ctx

        page_header(self, "部门管理",
                    "维护领用部门；食材出库时的「领用部门」从这里的启用项中选择")

        bar = toolbar(self)
        button(bar, "＋ 新增部门", self.on_add, accent=True)
        button(bar, "重命名", self.on_rename)
        button(bar, "修改说明", self.on_note)
        button(bar, "启用 / 停用", self.on_toggle)
        button(bar, "刷新", self.refresh)

        self.summary = ttk.Label(self, text="", style="Muted.TLabel")
        self.summary.pack(anchor="w", pady=(0, 8))

        # 说明先占住底部，表格后放；否则窗口一矮说明就被挤出可视区
        ttk.Label(self, text="停用的部门不会出现在出库下拉里，历史记录不受影响",
                  style="Muted.TLabel").pack(side="bottom", anchor="w", pady=(8, 0))

        self._wrap, self.tree = table(self, COLS, height=15, expand=True)
        self._refit = autofit(self._wrap, self.tree, self)

    # ------------------------------------------------------------ 数据
    def refresh(self) -> None:
        rows = repo.list_departments(self.ctx.conn)
        clear(self.tree)
        active = 0
        for index, d in enumerate(rows):
            state = "启用" if d["is_active"] else "停用"
            active += 1 if d["is_active"] else 0
            refs = repo.one(self.ctx.conn, """
                SELECT COUNT(*) AS c FROM stock_transaction
                WHERE tx_type = 'out' AND note = ?
            """, (d["name"],))["c"]
            self.tree.insert("", "end", iid=str(d["id"]), values=(
                d["name"], d["note"] or "-", state, d["created_at"], refs),
                tags=row_tags(index, "正常" if d["is_active"] else "草稿"))
        self.summary.configure(
            text=f"共 {len(rows)} 个部门　·　启用 {active} 个　·　停用 {len(rows) - active} 个")
        self.after_idle(self._refit)

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请先选择一个部门", parent=self)
            return None
        dept = repo.one(self.ctx.conn, "SELECT * FROM department WHERE id = ?",
                        (int(sel[0]),))
        return dept

    # ------------------------------------------------------------ 动作
    def on_add(self) -> None:
        name = PromptDialog(self, "新增部门", "部门名称",
                            "例如：后厨三班、教工餐厅").ask()
        if not name:
            return
        if repo.find_department(self.ctx.conn, name):
            messagebox.showerror("无法新增", f"部门「{name}」已存在", parent=self)
            return
        try:
            with self.ctx.conn:
                repo.insert_department(self.ctx.conn, name)
        except sqlite3.IntegrityError:
            messagebox.showerror("无法新增", "部门名称重复", parent=self)
            return
        self.refresh()

    def on_rename(self) -> None:
        dept = self._selected()
        if dept is None:
            return
        name = PromptDialog(self, "重命名部门", "新的部门名称",
                            f"当前：{dept['name']}").ask()
        if not name or name == dept["name"]:
            return
        if repo.find_department(self.ctx.conn, name):
            messagebox.showerror("无法重命名", f"部门「{name}」已存在", parent=self)
            return
        try:
            with self.ctx.conn:
                repo.update_department(self.ctx.conn, int(dept["id"]), name,
                                       dept["note"] or "")
        except sqlite3.IntegrityError:
            messagebox.showerror("无法重命名", "部门名称重复", parent=self)
            return
        self.refresh()

    def on_note(self) -> None:
        dept = self._selected()
        if dept is None:
            return
        note = PromptDialog(self, "修改说明", "部门说明（可留空）",
                            f"当前：{dept['note'] or '无'}").ask()
        if note is None:
            return
        with self.ctx.conn:
            repo.update_department(self.ctx.conn, int(dept["id"]), dept["name"], note)
        self.refresh()

    def on_toggle(self) -> None:
        dept = self._selected()
        if dept is None:
            return
        target = not bool(dept["is_active"])
        if not target and not repo.department_names(self.ctx.conn):
            messagebox.showinfo("至少保留一个", "出库需要选择部门，请先启用其他部门",
                                parent=self)
            return
        with self.ctx.conn:
            repo.set_department_active(self.ctx.conn, int(dept["id"]), target)
        self.refresh()
