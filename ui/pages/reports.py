"""报表与预警：选报表 → 看数据 → 导出 Excel / 打印台账。

报表口径全部在 core/services/reports.py 里，本页只负责筛选、展示与导出。
预警页签把定时任务扫出来的待办列出来，处理完自动消失。
"""
from __future__ import annotations

import os
import webbrowser
from datetime import date
from tkinter import filedialog, messagebox, ttk

from core.data import sysm
from core.services import alerts as alert_service
from core.services import reports as report_service
from ui.theme import PALETTE
from ui.widgets import DataTab, autofit, autosize, button, page_header, table

NUM_KINDS = (report_service.NUM, report_service.MONEY, report_service.INT)


class ReportsPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 12))
        self.ctx = ctx
        self.report: dict | None = None
        self.current_code = ""
        self._labels: dict[str, str] = {}
        page_header(self, "报表与预警",
                    "采购、库存、成本、人事、食安、审计各类台账一键取数，"
                    "导出 Excel 或直接打印")

        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True, pady=(14, 0))
        self._build_reports()
        self._build_alerts()
        self.book.bind("<<NotebookTabChanged>>", lambda _e: self.refresh())

    # ---------------------------------------------------------- 报表
    def _build_reports(self) -> None:
        page = ttk.Frame(self.book)
        self.book.add(page, text=" 报表中心 ")

        top = ttk.Frame(page)
        top.pack(fill="x", pady=(10, 8))
        ttk.Label(top, text="报表", style="Muted.TLabel").pack(side="left")
        self.report_combo = ttk.Combobox(top, width=30, state="readonly")
        self.report_combo.pack(side="left", padx=(4, 14))
        self.report_combo.bind("<<ComboboxSelected>>", lambda _e: self.on_pick())

        ttk.Label(top, text="从", style="Muted.TLabel").pack(side="left")
        self.start = ttk.Entry(top, width=12)
        self.start.insert(0, date.today().replace(day=1).isoformat())
        self.start.pack(side="left", padx=(4, 6))
        ttk.Label(top, text="到", style="Muted.TLabel").pack(side="left")
        self.end = ttk.Entry(top, width=12)
        self.end.insert(0, date.today().isoformat())
        self.end.pack(side="left", padx=(4, 8))
        ttk.Label(top, text="关键字", style="Muted.TLabel").pack(side="left")
        self.keyword = ttk.Entry(top, width=14)
        self.keyword.pack(side="left", padx=(4, 8))
        self.keyword.bind("<Return>", lambda _e: self.run_report())
        button(top, "查询", self.run_report, accent=True)

        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(0, 6))
        button(bar, "导出 Excel", self.on_export)
        button(bar, "打印台账", self.on_print)
        button(bar, "刷新", self.refresh)

        self.title_label = ttk.Label(page, text="请选择报表", style="H2.TLabel")
        self.title_label.pack(anchor="w", pady=(6, 0))
        self.note_label = ttk.Label(page, text="", style="Muted.TLabel",
                                    wraplength=1000, justify="left")
        self.note_label.pack(anchor="w", pady=(2, 4))
        self.summary = ttk.Label(page, text="", style="Muted.TLabel")
        self.summary.pack(anchor="w", pady=(0, 6))
        self.table_box = ttk.Frame(page)
        self.table_box.pack(fill="both", expand=True)

    def _load_catalog(self) -> None:
        labels: list[str] = []
        self._labels.clear()
        for group in report_service.groups():
            for code in report_service.codes_in(group):
                conf = report_service.meta(code)
                label = f"{group} · {conf['name']}"
                self._labels[label] = code
                labels.append(label)
        self.report_combo.configure(values=labels)
        if labels and not self.current_code:
            self.report_combo.set(labels[0])
            self.current_code = self._labels[labels[0]]
            conf = report_service.meta(self.current_code)
            self.title_label.configure(text=conf["name"])
            self.note_label.configure(text=conf["note"])
            self._sync_filters(conf["filters"])

    def on_pick(self) -> None:
        code = self._labels.get(self.report_combo.get(), "")
        if not code:
            return
        self.current_code = code
        conf = report_service.meta(code)
        self.title_label.configure(text=conf["name"])
        self.note_label.configure(text=conf["note"])
        self._sync_filters(conf["filters"])
        self.run_report()

    def _sync_filters(self, filters) -> None:
        self.start.configure(state="normal" if "start" in filters else "disabled")
        self.end.configure(state="normal" if "end" in filters else "disabled")
        self.keyword.configure(
            state="normal" if "keyword" in filters else "disabled")

    def run_report(self) -> None:
        if not self.current_code:
            return
        try:
            self.report = report_service.run(
                self.ctx.conn, self.current_code,
                start=self.start.get().strip(),
                end=self.end.get().strip(),
                keyword=self.keyword.get().strip())
        except Exception as exc:
            messagebox.showerror("取数失败", str(exc), parent=self)
            return
        self._render(self.report)

    def _render(self, report: dict) -> None:
        for child in self.table_box.winfo_children():
            child.destroy()
        columns = report["columns"]
        cols = [(key, title, width, "e" if kind in NUM_KINDS else "w")
                for key, title, width, kind in columns]
        wrap, tree = table(self.table_box, cols, height=17)
        tree.tag_configure("total", background=PALETTE["ok_bg"],
                           font=("Microsoft YaHei UI", 11, "bold"))
        drawn = []
        for index, row in enumerate(report["rows"]):
            cells = [_fmt(row.get(key), kind) for key, _t, _w, kind in columns]
            drawn.append(cells)
            tree.insert("", "end", values=cells,
                        tags=("odd",) if index % 2 else ())
        if report["totals"]:
            values = []
            for index, (key, _t, _w, kind) in enumerate(columns):
                if index == 0:
                    values.append("合计")
                elif kind == report_service.MONEY:
                    values.append(f"{report['totals'].get(key, 0):,.2f}")
                elif kind in (report_service.NUM, report_service.INT):
                    values.append(f"{report['totals'].get(key, 0):g}")
                else:
                    values.append("")
            tree.insert("", "end", values=values, tags=("total",))
            drawn.append(values)
        autosize(tree, cols, drawn)
        autofit(wrap, tree, self.table_box)
        self.summary.configure(text=report_service.summary_line(report))

    # ---------------------------------------------------------- 导出
    def on_export(self) -> None:
        if self.report is None:
            messagebox.showinfo("没有数据", "请先选择并查询一张报表", parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="导出报表", defaultextension=".xlsx",
            initialfile=f"{self.report['name']}_{date.today().isoformat()}.xlsx",
            filetypes=[("Excel 工作簿", "*.xlsx")])
        if not path:
            return
        try:
            report_service.write_xlsx(path, [self.report])
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc), parent=self)
            return
        if messagebox.askyesno("导出完成",
                               f"已保存到\n{path}\n\n现在打开所在文件夹？",
                               parent=self):
            try:
                os.startfile(os.path.dirname(path) or ".")
            except Exception:
                pass

    def on_print(self) -> None:
        if self.report is None:
            messagebox.showinfo("没有数据", "请先选择并查询一张报表", parent=self)
            return
        folder = self.ctx.root / "exports"
        name = f"{self.report['name']}_{date.today().isoformat()}.html"
        path = report_service.save_html(self.report, folder / name)
        try:
            webbrowser.open(path.resolve().as_uri())
        except Exception as exc:
            messagebox.showerror("打开失败", f"{exc}\n文件位置：{path}", parent=self)
            return
        messagebox.showinfo("台账已生成",
                            f"已在浏览器中打开打印页（Ctrl+P 打印）。\n文件：{path}",
                            parent=self)

    # ---------------------------------------------------------- 预警
    def _build_alerts(self) -> None:
        self.alert_tab = DataTab(self.book, (
            ("kind", "类型", 96, "w"), ("level", "级别", 66, "center"),
            ("subject", "对象", 190, "w"), ("message", "内容", 380, "w"),
            ("due_date", "到期日", 96, "center"), ("status", "状态", 76, "center"),
            ("created_at", "生成时间", 140, "center"), ("handler", "处理人", 84, "w")),
            actions=(("立即扫描", self.on_scan, True),
                     ("标记已处理", self.on_handle),
                     ("查看对应报表", self.on_alert_report),
                     ("刷新", self.refresh)),
            note="定时任务每 30 分钟扫描一次；健康证、资质、保质期、低库存、"
                 "采购逾期与整改超期都会汇总到这里")
        self.alert_tab.on_activate = lambda _row: self.on_handle()
        self.book.add(self.alert_tab, text=" 预警待办 ")

    def on_scan(self) -> None:
        try:
            counts = alert_service.refresh(self.ctx.conn, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("扫描失败", str(exc), parent=self)
            return
        total = sum(counts.values())
        detail = "、".join(f"{k} {v} 条" for k, v in counts.items()) or "无新增"
        messagebox.showinfo("扫描完成", f"共 {total} 条待办\n{detail}", parent=self)
        self.refresh()

    def on_handle(self) -> None:
        row = self.alert_tab.selected_or_warn("预警", self)
        if row is None:
            return
        if row["status"] != "待处理":
            messagebox.showinfo("已处理", "该预警已处理完毕", parent=self)
            return
        if not messagebox.askyesno("确认", f"标记「{row['subject']}」为已处理？",
                                   parent=self):
            return
        try:
            sysm.handle_alert(self.ctx.conn, int(row["id"]), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("操作失败", str(exc), parent=self)
            return
        self.refresh()

    def on_alert_report(self) -> None:
        row = self.alert_tab.selected_or_warn("预警", self)
        if row is None:
            return
        target = {"健康证": "cert_ledger", "供应商资质": "supplier_ledger",
                  "保质期": "ingredient_stock", "低库存": "ingredient_stock",
                  "采购逾期": "purchase_detail", "整改超期": "selfcheck_ledger"}
        code = target.get(row["kind"], "alert_summary")
        label = next((k for k, v in self._labels.items() if v == code), "")
        if label:
            self.book.select(0)
            self.report_combo.set(label)
            self.current_code = code
            conf = report_service.meta(code)
            self.title_label.configure(text=conf["name"])
            self.note_label.configure(text=conf["note"])
            self._sync_filters(conf["filters"])
            self.run_report()

    # ---------------------------------------------------------- 刷新
    def refresh(self) -> None:
        if not self._labels:
            self._load_catalog()
        if self.book.index(self.book.select()) == 0 and self.current_code:
            self.run_report()
        rows = sysm.list_alerts(self.ctx.conn, status="待处理")
        all_rows = sysm.list_alerts(self.ctx.conn)
        self.alert_tab.set_rows(
            all_rows,
            values=lambda r: (r["kind"], r["level"], r["subject"], r["message"],
                              r["due_date"] or "—", r["status"], r["created_at"],
                              r["handler"] or "—"),
            tag=lambda r, i: ("danger",) if r["status"] == "待处理"
            and r["level"] == "严重" else ("warn",) if r["status"] == "待处理"
            else ("ok",) if r["status"] != "待处理" else ("odd",) if i % 2 else ())
        self.alert_tab.set_summary(
            f"待处理 {len(rows)} 条　·　累计 {len(all_rows)} 条")


def _fmt(value, kind: str) -> str:
    if value is None or value == "":
        return ""
    if kind == report_service.MONEY:
        try:
            return f"{float(value):,.2f}"
        except (TypeError, ValueError):
            return str(value)
    if kind == report_service.NUM:
        try:
            return f"{float(value):g}"
        except (TypeError, ValueError):
            return str(value)
    if kind == report_service.INT:
        try:
            return str(int(float(value)))
        except (TypeError, ValueError):
            return str(value)
    return str(value)
