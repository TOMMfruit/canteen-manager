"""食品安全与追溯：留样、消毒、废弃物、添加剂、陪餐、自查整改 + 成品溯源。

台账按「日期区间 + 关键字」查，颜色标出待处理项（未销毁留样、待整改问题）。
追溯从成品菜一路穿到食材批次、供应商与进货票据，是迎检时最常被要的那张表。
"""
from __future__ import annotations

from datetime import date
from tkinter import messagebox, ttk

from core import repo
from core.data import food as food_data
from core.services import food as food_service, records
from ui.dialogs.child import _pretty, add_record
from ui.dialogs.form import ENTITY, TEXT, ask_form, field, record_fields, record_values
from ui.widgets import DataTab, metric_card, page_header

TABS = (("sample", "食品留样", "留样"), ("disinfection", "消毒记录", "消毒"),
        ("waste", "废弃物", "废弃物"), ("additive", "添加剂", "添加剂"),
        ("companion", "陪餐记录", "陪餐"), ("selfcheck", "自查整改", "自查"))


class FoodSafetyPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 12))
        self.ctx = ctx
        page_header(self, "食品安全与追溯",
                    "每餐留样、餐具与场所消毒、废弃物去向、添加剂使用、陪餐与"
                    "自查整改，全部留痕；成品可反查到批次与供应商")

        cards = ttk.Frame(self)
        cards.pack(fill="x", pady=(16, 6))
        self.metrics: dict[str, ttk.Label] = {}
        for index, (key, title, hint) in enumerate((
                ("samples_month", "本月留样", "每菜每餐一条"),
                ("undestroyed", "待销毁留样", "满 48 小时应销毁"),
                ("disinfection_today", "今日消毒", "餐具/场所/工器具"),
                ("pending_fix", "待整改问题", "含超期未闭环"))):
            card, value = metric_card(cards, title, hint)
            card.grid(row=0, column=index, sticky="ew", padx=(0, 12))
            cards.columnconfigure(index, weight=1, uniform="card")
            self.metrics[key] = value

        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True, pady=(12, 0))
        self.tabs: dict[str, DataTab] = {}
        for kind, title, short in TABS:
            self._build_kind(kind, title, short)
        self._build_trace()
        self.book.bind("<<NotebookTabChanged>>", lambda _e: self.refresh())

    # ---------------------------------------------------------- 台账
    def _build_kind(self, kind: str, title: str, short: str) -> None:
        fields = records.fields(kind)
        columns = []
        for name, fkind, label, _opt in fields[:9]:
            width = 150 if fkind == "text" else 96
            columns.append((name, label, width,
                            "w" if fkind == "text" else "center"))
        actions = [("＋ 新增" + short, lambda k=kind: self.on_add(k), True),
                   ("修改", lambda k=kind: self.on_edit(k)),
                   ("删除", lambda k=kind: self.on_delete(k))]
        if kind == "sample":
            actions += [("按菜单批量留样", self.on_sample_batch),
                        ("登记销毁", self.on_sample_destroy)]
        if kind == "selfcheck":
            actions += [("整改闭环", self.on_fix)]
        actions.append(("刷新", self.refresh))

        note = {
            "sample": "留样量不少于 125g、0-8℃ 冷藏保存 48 小时，到期登记销毁",
            "disinfection": "餐具热力消毒 100℃ 保持 10 分钟以上，或按消毒柜说明执行",
            "waste": "餐厨垃圾与废弃油脂须交由有资质单位收运并登记重量",
            "additive": "添加剂须专柜存放、专人管理、专册登记，注明限量标准",
            "companion": "校领导与家长陪餐每餐登记，意见要有整改反馈",
            "selfcheck": "自查发现问题要定人、定期限，整改后闭环",
        }.get(kind, "")

        tab = DataTab(self.book, columns, actions=actions, note=note)
        tab.on_activate = lambda _row, k=kind: self.on_edit(k)
        self.tabs[kind] = tab
        self.book.add(tab, text=f" {title} ")

    def _fields_for(self, kind: str) -> list[dict]:
        return record_fields(kind, self.ctx.conn)

    def on_add(self, kind: str) -> None:
        if add_record(self, self.ctx, kind) is not None:
            self.refresh()

    def on_edit(self, kind: str) -> None:
        row = self.tabs[kind].selected_or_warn(food_data.KIND_LABEL[kind], self)
        if row is None:
            return
        ok = ask_form(self, f"修改{food_data.KIND_LABEL[kind]}",
                      self._fields_for(kind), initial=dict(row), width=460,
                      submit=lambda v: food_service.save(
                          self.ctx.conn, kind, record_values(kind, v),
                          self.ctx.operator, row_id=int(row["id"])))
        if ok is not None:
            self.refresh()

    def on_delete(self, kind: str) -> None:
        row = self.tabs[kind].selected_or_warn(food_data.KIND_LABEL[kind], self)
        if row is None:
            return
        if not messagebox.askyesno("删除", "确定删除这条记录？会写入审计日志",
                                   parent=self):
            return
        try:
            food_service.delete(self.ctx.conn, kind, int(row["id"]), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("删除失败", str(exc), parent=self)
            return
        self.refresh()

    # ---------------------------------------------------------- 留样专项
    def on_sample_batch(self) -> None:
        menus = repo.list_menus(self.ctx.conn)[:40]
        if not menus:
            messagebox.showinfo("没有菜单", "请先在「菜单与版本」里建立菜单", parent=self)
            return
        options = [(int(m["id"]),
                    f"{m['menu_date'] or '未定日期'} {m['meal_label'] or m['meal_type']} "
                    f"· {m['title'] or '菜单'}")
                   for m in menus]
        pick = ask_form(self, "按菜单生成留样", [
            field("menu_id", "菜单", ENTITY, options=options, required=True),
        ], width=460,
            subtitle="每道菜生成一条留样记录（125g / 48 小时），已有菜品自动跳过")
        if not pick:
            return
        try:
            result = food_service.create_samples_for_menu(
                self.ctx.conn, int(pick["menu_id"]), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("生成失败", str(exc), parent=self)
            return
        messagebox.showinfo("生成完成",
                            f"{result['date']} 新增 {result['created']} 条，"
                            f"跳过 {result['skipped']} 条（已存在）", parent=self)
        self.refresh()

    def on_sample_destroy(self) -> None:
        row = self.tabs["sample"].selected_or_warn("留样", self)
        if row is None:
            return
        if row["destroy_at"]:
            messagebox.showinfo("已销毁", "该留样已登记销毁", parent=self)
            return
        values = ask_form(self, "登记销毁", [
            field("destroyer", "销毁人", TEXT, required=True, width=24),
        ], initial={"destroyer": self.ctx.operator}, width=360,
            subtitle=f"{row['sample_date']} {row['dish_name']} · "
                     f"留样 {row['qty']:g}{row['unit']}")
        if not values:
            return
        try:
            food_service.destroy_sample(self.ctx.conn, int(row["id"]),
                                        values["destroyer"], self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("登记失败", str(exc), parent=self)
            return
        self.refresh()

    def on_fix(self) -> None:
        row = self.tabs["selfcheck"].selected_or_warn("自查记录", self)
        if row is None:
            return
        values = ask_form(self, "整改闭环", [
            field("rectified_at", "整改完成时间", TEXT, required=True, width=26,
                  hint="格式 2026-01-31 15:00"),
            field("rectifier", "整改人", TEXT, width=26),
            field("result", "状态", TEXT, width=26, hint="已整改 / 已闭环"),
        ], initial={"rectified_at": date.today().isoformat() + " 15:00",
                    "rectifier": self.ctx.operator, "result": "已整改"},
            width=420, subtitle=row["issue"])
        if not values:
            return
        try:
            food_service.save(self.ctx.conn, "selfcheck", values, self.ctx.operator,
                              row_id=int(row["id"]))
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self.refresh()

    # ---------------------------------------------------------- 追溯
    def _build_trace(self) -> None:
        wrap = ttk.Frame(self.book, padding=(2, 10, 2, 4))
        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="选择成品菜单", style="Muted.TLabel").pack(side="left",
                                                                   padx=(0, 8))
        self.menu_combo = ttk.Combobox(bar, width=46, state="readonly")
        self.menu_combo.pack(side="left", padx=(0, 8))
        from ui.widgets import button
        button(bar, "追溯到批次", self.on_trace, accent=True)
        button(bar, "导出追溯表", self.on_trace_export)

        self.trace_note = ttk.Label(
            wrap, text="追溯口径：成品菜 → 菜谱配料 → 供餐当日出库批次 → 供应商 → "
                       "进货票据。先选菜单再点「追溯到批次」。",
            style="Muted.TLabel", wraplength=980, justify="left")
        self.trace_note.pack(anchor="w", pady=(0, 8))
        from ui.widgets import table
        _wrap, self.trace_tree = table(wrap, (
            ("meal", "餐次", 150, "w"), ("dish", "成品菜", 130, "w"),
            ("portions", "份数", 60, "e"), ("ingredient", "食材", 110, "w"),
            ("need", "理论用量", 90, "e"), ("batch_no", "批次", 130, "w"),
            ("used", "当日出库", 84, "e"), ("supplier", "供应商", 150, "w"),
            ("receive_no", "收货单", 110, "w"), ("bill_no", "票据号", 110, "w"),
            ("expire", "到期日", 96, "center")), height=14)
        self._menus: list[dict] = []
        self.tab_trace = wrap
        self.book.add(wrap, text=" 成品追溯 ")

    def on_trace(self) -> list[dict] | None:
        label = self.menu_combo.get()
        menu = next((m for m in self._menus if m["label"] == label), None)
        if menu is None:
            messagebox.showinfo("未选择", "请先选择一个菜单", parent=self)
            return None
        try:
            chain = food_service.trace_chain(self.ctx.conn, menu["id"])
        except Exception as exc:
            messagebox.showerror("追溯失败", str(exc), parent=self)
            return None
        self.trace_tree.delete(*self.trace_tree.get_children())
        for index, row in enumerate(chain):
            self.trace_tree.insert("", "end", values=(
                row["meal"], row["dish"], row["portions"], row["ingredient"],
                f"{row['need']:g}", row["batch_no"],
                f"{float(row['used']):g}" if row["used"] else "—",
                row["supplier"] or "—", row["receive_no"], row["bill_no"],
                row["expire"]), tags=("odd",) if index % 2 else ())
        self.trace_note.configure(
            text=f"已追溯：{label}　·　共 {len(chain)} 条 菜—料—批次 记录"
                 + ("　·　部分菜品未维护配料表" if not chain else ""))
        return chain

    def on_trace_export(self) -> None:
        chain = self.on_trace()
        if not chain:
            return
        from core.services import reports
        from tkinter import filedialog
        path = filedialog.asksaveasfilename(
            parent=self, title="导出追溯表", defaultextension=".xlsx",
            initialfile=f"成品追溯_{date.today().isoformat()}.xlsx",
            filetypes=[("Excel 工作簿", "*.xlsx")])
        if not path:
            return
        report = {
            "code": "trace", "name": "成品追溯表", "group": "食品安全",
            "note": "成品→批次→供应商→票据", "columns": [
                ("meal", "餐次", 150, reports.TEXT),
                ("dish", "成品菜", 130, reports.TEXT),
                ("portions", "份数", 60, reports.INT),
                ("ingredient", "食材", 110, reports.TEXT),
                ("need", "理论用量", 90, reports.NUM),
                ("batch_no", "批次", 130, reports.TEXT),
                ("used", "当日出库", 84, reports.NUM),
                ("supplier", "供应商", 150, reports.TEXT),
                ("receive_no", "收货单", 110, reports.TEXT),
                ("bill_no", "票据号", 110, reports.TEXT),
                ("expire", "到期日", 96, reports.DATE)],
            "rows": chain, "count": len(chain), "totals": {},
            "filters": {}, "filter_text": self.menu_combo.get(),
            "generated_at": __import__("datetime").datetime.now().strftime(
                "%Y-%m-%d %H:%M:%S"),
        }
        try:
            reports.write_xlsx(path, [report])
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc), parent=self)
            return
        messagebox.showinfo("导出完成", f"已保存到\n{path}", parent=self)

    # ---------------------------------------------------------- 刷新
    def refresh(self) -> None:
        conn = self.ctx.conn
        stats = food_service.stats(conn)
        self.metrics["samples_month"].configure(text=str(stats["samples_month"]))
        self.metrics["undestroyed"].configure(text=str(stats["undestroyed"]))
        self.metrics["disinfection_today"].configure(
            text=str(stats["disinfection_today"]))
        self.metrics["pending_fix"].configure(text=str(stats["pending_fix"]))

        start = date.today().replace(day=1).isoformat()
        end = date.today().isoformat()
        for kind, _title, _short in TABS:
            fields = records.fields(kind)[:9]
            rows = food_data.list_records(conn, kind, start=start, end=end, limit=200)
            if not rows:                     # 本月没有就退回全部，避免一眼空白
                rows = food_data.list_records(conn, kind, limit=200)
            tab = self.tabs[kind]
            tab.set_rows(
                rows,
                values=lambda r, f=fields: [_pretty(n, k, r[n]) for n, k, _l, _o in f],
                tag=lambda r, i, k=kind: _row_tag(k, r, i))
            tab.set_summary(f"共 {len(rows)} 条（本月或最近记录）")

        menus = repo.list_menus(conn)[:40]
        self._menus = [{"id": int(m["id"]),
                        "label": f"{m['menu_date'] or '未定日期'} "
                                 f"{m['meal_label'] or m['meal_type']} · "
                                 f"{m['title'] or '菜单'}"} for m in menus]
        self.menu_combo.configure(values=[m["label"] for m in self._menus])
        if self._menus and not self.menu_combo.get():
            self.menu_combo.set(self._menus[0]["label"])


def _row_tag(kind: str, row, index: int) -> tuple[str, ...]:
    if kind == "sample":
        if not row["destroy_at"]:
            try:
                days = (date.today()
                        - date.fromisoformat(str(row["sample_date"]))).days
            except ValueError:
                days = 0
            if days * 24 >= int(row["keep_hours"] or 48):
                return ("warn",)
        return ("odd",) if index % 2 else ()
    if kind == "selfcheck":
        if row["result"] == "待整改":
            return ("danger",)
        if row["level"] in ("较重", "严重"):
            return ("warn",)
    if kind == "disinfection" and row["result"] == "不合格":
        return ("danger",)
    return ("odd",) if index % 2 else ()
