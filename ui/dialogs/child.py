"""子记录管理窗：一个实现服务所有「挂在某对象下面」的台账。

健康证、培训、排班、考勤、晨检、异动、供应商资质/报价/评价、留样、消毒……
都是 records.SPECS 里的一份字段清单，所以界面只需按规格生成表格与表单。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from core.services import records
from ui.dialogs.form import ask_form, record_fields, record_values
from ui.theme import PALETTE
from ui.widgets import button, clear, table

MEAL_LABEL = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐", "snack": "加餐"}


def _pretty(name: str, kind: str, value) -> str:
    if value is None:
        return ""
    if kind == "flag":
        return "是" if value else "否"
    if name == "meal_type":
        return MEAL_LABEL.get(str(value), str(value))
    if kind == "number":
        try:
            return f"{float(value):g}"
        except (TypeError, ValueError):
            return str(value)
    return str(value)


class ChildRecordsDialog(tk.Toplevel):
    def __init__(self, parent, ctx, key: str, parent_id: int | None,
                 title: str = "", subtitle: str = "") -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.key = key
        self.parent_id = parent_id
        conf = records.spec(key)
        self.title(title or conf["label"])
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)

        self.fields = records.fields(key)
        self.columns = [(name, label, 120 if kind in ("text", "date", "datetime")
                         else 90, "w" if kind == "text" else "center")
                        for name, kind, label, _opt in self.fields]

        wrap = ttk.Frame(self, padding=(20, 16, 20, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=title or f"{conf['label']}管理",
                  style="H1.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(wrap, text=subtitle, style="Muted.TLabel").pack(
                anchor="w", pady=(4, 0))

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(14, 8))
        button(bar, "＋ 新增", self.on_add, accent=True)
        button(bar, "修改", self.on_edit)
        button(bar, "删除", self.on_delete)
        button(bar, "关闭", self.destroy)

        self.summary = ttk.Label(wrap, text="", style="Muted.TLabel")
        self.summary.pack(anchor="w", pady=(0, 6))
        _wrap, self.tree = table(wrap, self.columns, height=12)
        self.tree.bind("<Double-1>", lambda _e: self.on_edit())

        self.refresh()
        self.update_idletasks()
        width = min(max(760, 120 * len(self.columns)), 1180)
        self.geometry(f"{width}x520+{parent.winfo_rootx() + 60}+"
                      f"{parent.winfo_rooty() + 50}")
        try:
            self.grab_set()
        except tk.TclError:
            pass

    # ---------------------------------------------------------- 数据
    def refresh(self) -> None:
        rows = records_rows(self.ctx.conn, self.key, self.parent_id)
        self.rows = rows
        clear(self.tree)
        for index, row in enumerate(rows):
            values = [_pretty(name, kind, row.get(name))
                      for name, kind, _label, _opt in self.fields]
            self.tree.insert("", "end", iid=str(row["id"]), values=values,
                             tags=("odd",) if index % 2 else ())
        self.summary.configure(text=f"共 {len(rows)} 条{records.spec(self.key)['label']}记录")

    def selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请先选择一条记录", parent=self)
            return None
        return next((r for r in self.rows if str(r["id"]) == str(sel[0])), None)

    # ---------------------------------------------------------- 动作
    def on_add(self) -> None:
        fields = record_fields(self.key, self.ctx.conn)
        initial = records.defaults(self.key, self.ctx.conn)
        values = ask_form(
            self, f"新增{records.spec(self.key)['label']}", fields,
            initial=initial, width=460,
            submit=lambda v: records.save(
                self.ctx.conn, self.key, record_values(self.key, v),
                self.ctx.operator, parent_id=self.parent_id))
        if values is not None:
            self.refresh()

    def on_edit(self) -> None:
        row = self.selected()
        if row is None:
            return
        fields = record_fields(self.key, self.ctx.conn)
        values = ask_form(
            self, f"修改{records.spec(self.key)['label']}", fields,
            initial=dict(row), width=460,
            submit=lambda v: records.save(
                self.ctx.conn, self.key, record_values(self.key, v),
                self.ctx.operator, parent_id=self.parent_id,
                row_id=int(row["id"])))
        if values is not None:
            self.refresh()

    def on_delete(self) -> None:
        row = self.selected()
        if row is None:
            return
        if not messagebox.askyesno("删除", "确定删除这条记录？同时会写入审计日志",
                                   parent=self):
            return
        try:
            records.delete(self.ctx.conn, self.key, int(row["id"]), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("删除失败", str(exc), parent=self)
            return
        self.refresh()


def records_rows(conn, key: str, parent_id: int | None) -> list[dict]:
    from core.data import generic
    conf = records.spec(key)
    if conf["fk"] and parent_id is not None:
        rows = generic.list_rows(conn, conf["table"], fk=conf["fk"],
                                 parent_id=int(parent_id), order="id DESC")
    else:
        rows = generic.list_rows(conn, conf["table"], order="id DESC")
    return [dict(r) for r in rows]


def open_children(parent, ctx, key: str, parent_id: int | None,
                  title: str = "", subtitle: str = "") -> None:
    ChildRecordsDialog(parent, ctx, key, parent_id, title, subtitle)


def add_record(parent, ctx, key: str, parent_id: int | None = None,
               title: str = "") -> int | None:
    """不打开列表、直接登记一条子记录（供「为选中员工办证」这类入口使用）。"""
    return ask_form(
        parent, title or f"新增{records.spec(key)['label']}",
        record_fields(key, ctx.conn),
        initial=records.defaults(key, ctx.conn), width=460,
        submit=lambda v: records.save(ctx.conn, key, record_values(key, v),
                                      ctx.operator, parent_id=parent_id))


__all__ = ["ChildRecordsDialog", "open_children", "add_record", "records_rows"]
