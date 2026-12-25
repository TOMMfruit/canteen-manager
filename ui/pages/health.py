"""数据自检：一键体检（结论卡 + 明细）、一致性修复，以及数据的导出 / 导入。

体检逻辑在 ``core/services/selfcheck.py``，命令行 ``main.py --checkup`` 与这里
共用同一份判定，界面只负责把结果画出来。
"""
from __future__ import annotations

import datetime
import sqlite3
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from core import db, repo
from core.errors import ServiceError
from core.services import backup, datadump, selfcheck
from ui.dialogs.import_confirm import ImportConfirmDialog
from ui.dialogs.pick import PickDatabaseDialog
from ui.theme import PALETTE
from ui.widgets import autofit, button, table, toolbar

# 看到什么这一列文字最长，给足宽度；其余收窄，整表刚好落在一屏里
COLS = (("group", "分组", 84, "center"), ("level", "结论", 54, "center"),
        ("label", "检查项", 152, "w"), ("detail", "看到什么", 470, "w"),
        ("advice", "怎么办", 220, "w"))

TAGS = {"ok": "ok", "warn": "warn", "error": "danger"}
STYLE = {"ok": "Ok.TLabel", "warn": "Warn.TLabel", "error": "Danger.TLabel"}


class HealthPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 16))
        self.ctx = ctx
        self.report: dict | None = None

        ttk.Label(self, text="数据自检", style="H1.TLabel").pack(anchor="w")
        ttk.Label(self, text="一键体检：数据是否自洽、菜品是否亏本、库存与待办是否该动了；"
                             "并可导出 Excel 明细、整库备份与恢复",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 14))

        self.info = ttk.Frame(self, style="Surface.TFrame", padding=(18, 14))
        self.info.pack(fill="x")
        self.info_label = ttk.Label(self.info, text="", style="Surface.TLabel",
                                    justify="left")
        self.info_label.pack(anchor="w")

        bar = toolbar(self, pady=(16, 10))
        button(bar, "综合体检", self.run_check, accent=True)
        button(bar, "一键修复", self.rebuild)
        button(bar, "导出体检报告", self.on_export_report)
        button(bar, "导出 Excel", self.on_export_xlsx)
        button(bar, "备份整库", self.on_export)
        button(bar, "恢复备份", self.on_import)

        # 两个「导出」长得像、用途完全不同，写一行字把区别钉住，
        # 免得下次又有人点出一个打不开的 .db 来问「这导出了啥」
        sheets = len(datadump.sheet_names())
        ttk.Label(self, text=f"导出 Excel＝给人看的，{sheets} 张工作表用 Excel / WPS 直接打开　·　"
                             "备份整库＝给恢复用的 .db 文件，只有「恢复备份」认得",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 8))

        # ---------------- 结论卡 ----------------
        self.verdict_card = ttk.Frame(self, style="Surface.TFrame",
                                      padding=(20, 15))
        self.verdict_card.pack(fill="x", pady=(0, 10))

        head = ttk.Frame(self.verdict_card, style="Surface.TFrame")
        head.pack(fill="x")
        self.score_label = ttk.Label(head, text="—", style="Big.TLabel")
        self.score_label.pack(side="left")
        ttk.Label(head, text="分", style="SurfaceMuted.TLabel").pack(
            side="left", padx=(4, 16), pady=(6, 0))
        self.verdict_label = ttk.Label(head, text="尚未体检", style="SurfaceH2.TLabel")
        self.verdict_label.pack(side="left", pady=(4, 0))
        self.stamp_label = ttk.Label(head, text="", style="SurfaceMuted.TLabel")
        self.stamp_label.pack(side="right", pady=(6, 0))

        self.summary_label = ttk.Label(self.verdict_card, text="点「综合体检」开始检查",
                                       style="Surface.TLabel", justify="left",
                                       wraplength=980)
        self.summary_label.pack(anchor="w", pady=(6, 4))
        self.count_label = ttk.Label(self.verdict_card, text="",
                                     style="SurfaceMuted.TLabel")
        self.count_label.pack(anchor="w")

        ttk.Label(self, text="绿=正常　黄=建议处理　红=必须先修；"
                             "「一键修复」只重算批次余量，不动任何业务单据",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 6))

        self._wrap, self.tree = table(self, COLS, height=8, expand=True,
                                      xscroll=False)
        self._refit = autofit(self._wrap, self.tree, self)
        # 让「看到什么」吃掉多余宽度：说明最长，被压窄会截断
        self.tree.column("detail", width=470, stretch=True)
        self.tree.column("advice", width=220, stretch=False, minwidth=150)
        self.tree.tag_configure("ok", background=PALETTE["ok_bg"],
                                foreground=PALETTE["ok"])

    # ------------------------------------------------------------ 信息
    def refresh(self) -> None:
        counts = repo.counts(self.ctx.conn)
        version = self.ctx.conn.execute("PRAGMA user_version").fetchone()[0]
        size = self.ctx.db_path.stat().st_size / 1024 if self.ctx.db_path.exists() else 0
        exports = backup.list_exports(self.ctx.backup_dir)
        self.info_label.configure(text=(
            f"数据库    {self.ctx.db_path}\n"
            f"架构 v{version}（SCHEMA_VERSION={db.SCHEMA_VERSION}）"
            f"　·　文件 {size:.1f} KB　·　备份 {len(exports)} 个\n"
            f"数据量    食材 {counts['ingredients']} · 菜品 {counts['dishes']} · "
            f"菜单 {counts['menus']} · 流水 {counts['tx']} · 版本 {counts['versions']}\n"
            "防护      外键 ON · 流水触发器（禁改禁删）· 单一生效版本索引"
        ))
        self.run_check(silent=True)

    # ------------------------------------------------------------ 体检
    def run_check(self, silent: bool = False) -> None:
        report = selfcheck.run(self.ctx.conn)
        self.report = report

        self.tree.delete(*self.tree.get_children())
        last_group = ""
        for it in report["items"]:
            # 同组只在第一行标组名，后面留白，读起来不吵
            group = it["group"] if it["group"] != last_group else ""
            last_group = it["group"]
            self.tree.insert("", "end", values=(
                group, selfcheck.LEVEL_TEXT[it["level"]], it["label"],
                it["detail"], it["advice"] or "—"), tags=(TAGS[it["level"]],))

        c = report["counts"]
        self.score_label.configure(text=str(report["score"]))
        self.verdict_label.configure(text=report["verdict"],
                                     style=STYLE[report["level"]])
        self.stamp_label.configure(text=f"上次体检 {report['checked_at']}")
        self.summary_label.configure(text=report["summary"])
        self.count_label.configure(
            text=f"共 {len(report['items'])} 项　正常 {c['ok']}　"
                 f"注意 {c['warn']}　异常 {c['error']}")
        self.after_idle(self._refit)
        if not silent and report["counts"]["error"]:
            messagebox.showwarning("体检发现异常", report["summary"], parent=self)

    # ------------------------------------------------------------ 修复
    def rebuild(self) -> None:
        try:
            fixed = selfcheck.fix_consistency(self.ctx.conn)
        except sqlite3.Error as exc:
            messagebox.showerror("修复失败", str(exc), parent=self)
            return
        self.run_check(silent=True)
        messagebox.showinfo(
            "已完成",
            f"已按流水重算批次余量，修正 {fixed} 个批次。\n"
            "其余项目（如亏本菜、缺配料表）请按「怎么办」列的指引处理。",
            parent=self)

    # ------------------------------------------------------------ 报告
    def on_export_report(self) -> None:
        if not self.report:
            self.run_check(silent=True)
        stamp = self.report["checked_at"].replace("-", "").replace(":", "").replace(" ", "-")
        path = filedialog.asksaveasfilename(
            parent=self, title="导出体检报告",
            initialdir=str(self.ctx.backup_dir), initialfile=f"体检报告-{stamp}.txt",
            defaultextension=".txt", filetypes=[("文本文件", "*.txt")])
        if not path:
            return
        header = f"数据库：{self.ctx.db_path}\n"
        Path(path).write_text(header + selfcheck.render_text(self.report),
                              encoding="utf-8")
        messagebox.showinfo("已保存", f"体检报告已保存到\n{path}", parent=self)

    # ------------------------------------------------------------ 导出 Excel
    def on_export_xlsx(self) -> None:
        """把整库摊成 Excel：一个业务域一张表，第一页是总览。

        跟下面「备份数据库」是两回事——这个只读、给人看，改了不会回写系统。
        """
        name = f"食堂数据-{datetime.datetime.now():%Y%m%d-%H%M}.xlsx"
        path = filedialog.asksaveasfilename(
            parent=self, title="导出 Excel 明细",
            initialdir=str(self.ctx.backup_dir), initialfile=name,
            defaultextension=".xlsx", filetypes=[("Excel 工作簿", "*.xlsx")])
        if not path:
            return
        try:
            out = datadump.write_xlsx(self.ctx.conn, Path(path))
        except ValueError as exc:
            messagebox.showwarning("没有可导出的数据", str(exc), parent=self)
            return
        except (sqlite3.Error, OSError) as exc:
            messagebox.showerror("无法导出", f"写入失败：{exc}", parent=self)
            return
        size = out.stat().st_size / 1024
        messagebox.showinfo(
            "导出完成",
            f"已保存到\n{out}\n\n约 {size:.0f} KB，共 "
            f"{len(datadump.sheet_names())} 张工作表\n"
            "先看第一页「数据总览」，它列了每张表有多少行。", parent=self)

    # ------------------------------------------------------------ 备份数据库
    def on_export(self) -> None:
        default = f"食堂数据-{backup.stamp()}.db"
        path = filedialog.asksaveasfilename(
            parent=self, title="备份数据库（整库 .db，用于恢复）",
            initialdir=str(self.ctx.backup_dir), initialfile=default,
            defaultextension=".db", filetypes=[("数据库文件", "*.db")])
        if not path:
            return
        try:
            out = backup.export_database(self.ctx.conn, Path(path))
        except ServiceError as exc:
            messagebox.showerror("无法导出", str(exc), parent=self)
            return
        size = out.stat().st_size / 1024
        self.refresh()
        messagebox.showinfo(
            "备份完成",
            f"已保存到\n{out}\n\n大小 {size:.1f} KB\n\n"
            "这是一份整库备份，用「恢复备份」可以把系统还原到这个时间点。\n"
            "想看里面有什么数据，请用「导出 Excel 明细」。", parent=self)

    # ------------------------------------------------------------ 导入
    def on_import(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self, title="选择要恢复的备份文件（.db，可多选）",
            initialdir=str(self.ctx.backup_dir),
            filetypes=[("数据库备份", "*.db"), ("全部文件", "*.*")])
        if not paths:
            return

        candidates = [Path(p) for p in paths]
        if len(candidates) > 1:
            source = PickDatabaseDialog(self, candidates, "选择要恢复的备份文件").ask()
            if source is None:
                return
        else:
            source = candidates[0]

        try:
            info = backup.inspect_database(source)
        except ServiceError as exc:
            messagebox.showerror("无法恢复", str(exc), parent=self)
            return

        ok, make_backup = ImportConfirmDialog(self, info).ask()
        if not ok:
            return

        try:
            result = backup.import_database(self.ctx, source, make_backup=make_backup)
        except ServiceError as exc:
            messagebox.showerror("恢复失败", str(exc), parent=self)
            return
        except OSError as exc:
            messagebox.showerror("恢复失败", f"文件被占用或无法写入：{exc}", parent=self)
            return

        app = self.winfo_toplevel()
        refresh_all = getattr(app, "refresh_all", None)
        if callable(refresh_all):
            refresh_all()
        self.refresh()
        backup_path = result.get("backup")
        note = (f"\n原数据已备份：{backup_path.name}" if backup_path
                else "\n未备份原数据")
        messagebox.showinfo("恢复完成",
                            f"已恢复到：{info['name']}{note}", parent=self)
