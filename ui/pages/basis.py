"""基础数据：仓库档口、计量单位、数据字典、系统参数。

这些是所有业务的下拉来源，改一处全系统生效，所以单独一页管理，
避免在业务表单里到处硬编码。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from core.data import basis, generic
from ui.dialogs.form import CHOICE, INT, NUMBER, TEXT, ask_form, field
from ui.theme import PALETTE
from ui.widgets import DataTab, button, clear, page_header, table


class BasisPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 12))
        self.ctx = ctx
        page_header(self, "基础数据",
                    "仓库与档口、计量单位、数据字典、系统参数，统一在这里维护")
        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True, pady=(14, 0))
        self._build_warehouses()
        self._build_units()
        self._build_dict()
        self._build_settings()
        self.book.bind("<<NotebookTabChanged>>", lambda _e: self.refresh())

    # ---------------------------------------------------------- 仓库
    def _build_warehouses(self) -> None:
        tab = DataTab(self.book, (
            ("name", "名称", 200, "w"), ("kind", "类型", 100, "center"),
            ("note", "说明", 320, "w"), ("state", "状态", 90, "center"),
            ("batch_count", "在库批次", 100, "e"),
            ("stock_amount", "库存金额", 120, "e")),
            actions=(("＋ 新增", self.on_wh_add, True),
                     ("修改", self.on_wh_edit),
                     ("启用 / 停用", self.on_wh_toggle),
                     ("刷新", self.refresh)),
            note="仓库用于收货入库定位；档口可作为领用去向，停用后不再出现在下拉里")
        self.tab_wh = tab
        self.book.add(tab, text=" 仓库与档口 ")

    def on_wh_add(self) -> None:
        ok = ask_form(self, "新增仓库/档口", [
            field("name", "名称", TEXT, required=True, width=26),
            field("kind", "类型", CHOICE, options=["仓库", "区域档口"]),
            field("note", "说明", TEXT, width=26),
        ], width=400, submit=lambda v: self._save_wh(v))
        if ok:
            self.refresh()

    def on_wh_edit(self) -> None:
        row = self.tab_wh.selected_or_warn("仓库", self)
        if row is None:
            return
        ok = ask_form(self, "修改仓库/档口", [
            field("name", "名称", TEXT, required=True, width=26),
            field("kind", "类型", CHOICE, options=["仓库", "区域档口"]),
            field("note", "说明", TEXT, width=26),
        ], initial=dict(row), width=400,
            submit=lambda v: self._save_wh(v, int(row["id"])))
        if ok:
            self.refresh()

    def _save_wh(self, values: dict, row_id: int | None = None) -> int:
        name = str(values.get("name", "")).strip()
        if not name:
            raise ValueError("名称不能为空")
        exists = basis.find_warehouse(self.ctx.conn, name)
        if exists is not None and (row_id is None or int(exists["id"]) != row_id):
            raise ValueError(f"「{name}」已存在")
        data = {"name": name, "kind": values.get("kind", "仓库"),
                "note": values.get("note", "")}
        with self.ctx.conn:
            if row_id is None:
                return generic.insert(self.ctx.conn, "warehouse", data)
            generic.update(self.ctx.conn, "warehouse", row_id, data)
        return row_id

    def on_wh_toggle(self) -> None:
        row = self.tab_wh.selected_or_warn("仓库", self)
        if row is None:
            return
        active = not bool(row["is_active"])
        with self.ctx.conn:
            generic.update(self.ctx.conn, "warehouse", int(row["id"]),
                           {"is_active": 1 if active else 0})
        self.refresh()

    # ---------------------------------------------------------- 单位
    def _build_units(self) -> None:
        tab = DataTab(self.book, (
            ("name", "单位", 120, "w"), ("base_unit", "基本单位", 120, "center"),
            ("factor", "换算系数", 110, "e"), ("note", "说明", 360, "w")),
            actions=(("＋ 新增", self.on_unit_add, True),
                     ("修改", self.on_unit_edit),
                     ("删除", self.on_unit_delete),
                     ("刷新", self.refresh)),
            note="换算系数表示 1 个本单位 = N 个基本单位，例如 1 箱 = 10 kg")
        self.tab_unit = tab
        self.book.add(tab, text=" 计量单位 ")

    def _unit_fields(self) -> list[dict]:
        return [field("name", "单位名称", TEXT, required=True, width=20),
                field("base_unit", "基本单位", TEXT, width=20,
                      hint="留空表示本身就是基本单位"),
                field("factor", "换算系数", NUMBER, width=20, hint="默认 1"),
                field("note", "说明", TEXT, width=26)]

    def on_unit_add(self) -> None:
        ok = ask_form(self, "新增单位", self._unit_fields(),
                      initial={"factor": 1}, width=400,
                      submit=lambda v: self._save_unit(v))
        if ok:
            self.refresh()

    def on_unit_edit(self) -> None:
        row = self.tab_unit.selected_or_warn("单位", self)
        if row is None:
            return
        ok = ask_form(self, "修改单位", self._unit_fields(), initial=dict(row),
                      width=400, submit=lambda v: self._save_unit(v, int(row["id"])))
        if ok:
            self.refresh()

    def _save_unit(self, values: dict, row_id: int | None = None) -> int:
        name = str(values.get("name", "")).strip()
        if not name:
            raise ValueError("单位名称不能为空")
        factor = float(values.get("factor") or 1)
        if factor <= 0:
            raise ValueError("换算系数必须大于 0")
        exists = basis.find_unit(self.ctx.conn, name)
        if exists is not None and (row_id is None or int(exists["id"]) != row_id):
            raise ValueError(f"单位「{name}」已存在")
        data = {"name": name, "base_unit": values.get("base_unit", ""),
                "factor": factor, "note": values.get("note", "")}
        with self.ctx.conn:
            if row_id is None:
                return generic.insert(self.ctx.conn, "unit", data)
            generic.update(self.ctx.conn, "unit", row_id, data)
        return row_id

    def on_unit_delete(self) -> None:
        row = self.tab_unit.selected_or_warn("单位", self)
        if row is None:
            return
        used = self.ctx.conn.execute(
            "SELECT COUNT(*) FROM ingredient WHERE unit = ?",
            (row["name"],)).fetchone()[0]
        if used:
            messagebox.showinfo("不能删除", f"有 {used} 种食材在用这个单位", parent=self)
            return
        if not messagebox.askyesno("删除", f"确定删除单位「{row['name']}」？", parent=self):
            return
        with self.ctx.conn:
            generic.delete(self.ctx.conn, "unit", int(row["id"]))
        self.refresh()

    # ---------------------------------------------------------- 字典
    def _build_dict(self) -> None:
        tab = DataTab(self.book, (
            ("code", "字典编码", 150, "w"), ("name", "名称", 180, "w"),
            ("items", "条目数", 80, "e"), ("is_system", "系统内置", 90, "center"),
            ("note", "说明", 300, "w")),
            actions=(("＋ 新增字典", self.on_dict_add, True),
                     ("管理条目", self.on_dict_items),
                     ("删除字典", self.on_dict_delete),
                     ("刷新", self.refresh)),
            note="字典用于食材分类、菜品分类、供货类别等下拉项，改完全系统同步")
        self.tab_dict = tab
        self.book.add(tab, text=" 数据字典 ")

    def on_dict_add(self) -> None:
        ok = ask_form(self, "新增字典", [
            field("code", "字典编码", TEXT, required=True, width=24,
                  hint="英文小写，如 dish_category"),
            field("name", "名称", TEXT, required=True, width=24),
            field("note", "说明", TEXT, width=26),
        ], width=420, submit=lambda v: self._save_dict(v))
        if ok:
            self.refresh()

    def _save_dict(self, values: dict) -> int:
        code = str(values.get("code", "")).strip()
        name = str(values.get("name", "")).strip()
        if not code or not name:
            raise ValueError("编码与名称都不能为空")
        if self.ctx.conn.execute("SELECT 1 FROM dict_type WHERE code = ?",
                                 (code,)).fetchone():
            raise ValueError(f"字典编码「{code}」已存在")
        with self.ctx.conn:
            return basis.insert_dict_type(self.ctx.conn, code, name,
                                          values.get("note", ""))

    def on_dict_items(self) -> None:
        row = self.tab_dict.selected_or_warn("字典", self)
        if row is None:
            return
        DictItemsDialog(self, self.ctx, dict(row))

    def on_dict_delete(self) -> None:
        row = self.tab_dict.selected_or_warn("字典", self)
        if row is None:
            return
        if row["is_system"]:
            messagebox.showinfo("不能删除", "系统内置字典不能删除", parent=self)
            return
        if not messagebox.askyesno("删除", f"确定删除字典「{row['name']}」及其条目？",
                                   parent=self):
            return
        with self.ctx.conn:
            basis.delete_dict_type(self.ctx.conn, row["code"])
        self.refresh()

    # ---------------------------------------------------------- 参数
    def _build_settings(self) -> None:
        tab = DataTab(self.book, (
            ("key", "参数名", 220, "w"), ("value", "参数值", 320, "w"),
            ("desc", "说明", 420, "w")),
            actions=(("修改参数", self.on_setting_edit, True),
                     ("恢复默认留样时间", self.on_reset_sample),
                     ("刷新", self.refresh)),
            note="留样时间等参数会写进台账，修改后仅影响新生成的记录")
        self.tab_setting = tab
        self.book.add(tab, text=" 系统参数 ")

    SETTING_DESC = {
        "sample_time": "默认留样时间（批量生成留样时使用）",
        "school_name": "学校/单位名称（打印台账抬头）",
        "canteen_name": "食堂名称（打印台账抬头）",
        "keep_hours": "留样保存小时数，规范不少于 48",
        "last_user": "上次登录账号（登录框默认值）",
    }

    def on_setting_edit(self) -> None:
        row = self.tab_setting.selected_or_warn("参数", self)
        if row is None:
            return
        ok = ask_form(self, f"修改参数 · {row['key']}", [
            field("value", "参数值", TEXT, width=40),
        ], initial={"value": row["value"]}, width=460,
            subtitle=self.SETTING_DESC.get(row["key"], ""),
            submit=lambda v: self._save_setting(row["key"], v["value"]))
        if ok:
            self.refresh()

    def _save_setting(self, key: str, value: str) -> str:
        with self.ctx.conn:
            basis.set_setting(self.ctx.conn, key, value)
        return value

    def on_reset_sample(self) -> None:
        from datetime import date
        self._save_setting("sample_time", f"{date.today().isoformat()} 12:00")
        self.refresh()

    # ---------------------------------------------------------- 刷新
    def refresh(self) -> None:
        conn = self.ctx.conn
        self.tab_wh.set_rows(
            conn.execute("""
                SELECT w.*,
                       (SELECT COUNT(*) FROM stock_batch b
                        WHERE b.warehouse_id = w.id AND b.remaining > 0) AS batch_count,
                       (SELECT ROUND(COALESCE(SUM(b.remaining * b.unit_price), 0), 2)
                        FROM stock_batch b
                        WHERE b.warehouse_id = w.id) AS stock_amount
                FROM warehouse w ORDER BY w.kind, w.name
            """).fetchall(),
            values=lambda r: (r["name"], r["kind"], r["note"] or "—",
                              "启用" if r["is_active"] else "停用",
                              r["batch_count"], f"{float(r['stock_amount'] or 0):.2f}"),
            tag=lambda r, i: ("ok",) if r["is_active"] else ("warn",))

        self.tab_unit.set_rows(
            basis.list_units(conn),
            values=lambda r: (r["name"], r["base_unit"] or "—",
                              f"{float(r['factor']):g}", r["note"] or "—"))

        self.tab_dict.set_rows(
            conn.execute("""
                SELECT t.*, (SELECT COUNT(*) FROM dict_item i
                             WHERE i.type_code = t.code) AS items
                FROM dict_type t ORDER BY t.is_system DESC, t.code
            """).fetchall(),
            values=lambda r: (r["code"], r["name"], r["items"],
                              "是" if r["is_system"] else "否", r["note"] or "—"))

        rows = []
        for key in sorted(basis.all_settings(conn)):
            row = self.ctx.conn.execute(
                "SELECT * FROM setting WHERE key = ?", (key,)).fetchone()
            rows.append({"id": key, "key": key, "value": row["value"] if row else "",
                         "desc": self.SETTING_DESC.get(key, "")})
        self.tab_setting.set_rows(rows, iid_key="key",
                                  values=lambda r: (r["key"], r["value"], r["desc"]))


class DictItemsDialog(tk.Toplevel):
    """字典条目维护：一个字典下的一组可选值。"""

    def __init__(self, parent, ctx, dict_type: dict) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.type = dict_type
        self.title(f"字典条目 · {dict_type['name']}")
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)
        wrap = ttk.Frame(self, padding=(20, 16, 20, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=f"{dict_type['name']}（{dict_type['code']}）",
                  style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text=dict_type["note"] or "维护这个字典的可选值",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(12, 8))
        button(bar, "＋ 新增条目", self.on_add, accent=True)
        button(bar, "修改", self.on_edit)
        button(bar, "停用 / 启用", self.on_toggle)
        button(bar, "删除", self.on_delete)
        _wrap, self.tree = table(wrap, (
            ("label", "选项值", 220, "w"), ("sort_order", "排序", 80, "e"),
            ("state", "状态", 90, "center"), ("note", "说明", 300, "w")), height=12)
        self.rows: list[dict] = []
        self.refresh()
        self.update_idletasks()
        self.geometry(f"700x480+{parent.winfo_rootx() + 70}+"
                      f"{parent.winfo_rooty() + 60}")
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def refresh(self) -> None:
        self.rows = [dict(r) for r in generic.list_rows(
            self.ctx.conn, "dict_item", where="type_code = ?",
            params=[self.type["code"]], order="sort_order, id")]
        clear(self.tree)
        for index, row in enumerate(self.rows):
            self.tree.insert("", "end", iid=str(row["id"]), values=(
                row["label"], row["sort_order"],
                "启用" if row["is_active"] else "停用", row["note"] or "—"),
                tags=("ok",) if row["is_active"] else ("warn",))

    def on_add(self) -> None:
        ok = ask_form(self, "新增字典条目", [
            field("label", "选项值", TEXT, required=True, width=24),
            field("sort_order", "排序", INT, width=12, hint="数字越小越靠前"),
            field("note", "说明", TEXT, width=24),
        ], initial={"sort_order": len(self.rows) + 1}, width=400,
            submit=lambda v: self._save(v))
        if ok:
            self.refresh()

    def on_edit(self) -> None:
        row = self._selected()
        if row is None:
            return
        ok = ask_form(self, "修改字典条目", [
            field("label", "选项值", TEXT, required=True, width=24),
            field("sort_order", "排序", INT, width=12),
            field("note", "说明", TEXT, width=24),
        ], initial=dict(row), width=400,
            submit=lambda v: self._save(v, int(row["id"])))
        if ok:
            self.refresh()

    def _save(self, values: dict, row_id: int | None = None) -> int:
        label = str(values.get("label", "")).strip()
        if not label:
            raise ValueError("选项值不能为空")
        data = {"type_code": self.type["code"], "label": label,
                "sort_order": int(values.get("sort_order") or 1),
                "note": values.get("note", ""), "is_active": 1}
        with self.ctx.conn:
            if row_id is None:
                return generic.insert(self.ctx.conn, "dict_item", data)
            generic.update(self.ctx.conn, "dict_item", row_id, data)
        return row_id

    def on_toggle(self) -> None:
        row = self._selected()
        if row is None:
            return
        with self.ctx.conn:
            generic.update(self.ctx.conn, "dict_item", int(row["id"]),
                           {"is_active": 0 if row["is_active"] else 1})
        self.refresh()

    def on_delete(self) -> None:
        row = self._selected()
        if row is None:
            return
        if not messagebox.askyesno("删除", f"确定删除「{row['label']}」？", parent=self):
            return
        with self.ctx.conn:
            generic.delete(self.ctx.conn, "dict_item", int(row["id"]))
        self.refresh()

    def _selected(self) -> dict | None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请先选择一个条目", parent=self)
            return None
        return next((r for r in self.rows if str(r["id"]) == str(sel[0])), None)
