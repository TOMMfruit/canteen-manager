"""菜单与版本：按餐次分类筛选、整天编排、预览发布、修订与回溯。"""
from __future__ import annotations

import sqlite3
import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk

from core import repo
from core.errors import ServiceError
from core.services import version as version_service
from ui.dialogs.dayplan import DayPlanDialog
from ui.dialogs.demand import DemandDialog
from ui.dialogs.menu import ArrangeDialog, PromptDialog, VersionsDialog
from ui.dialogs.publish import PublishDialog
from ui.dialogs.smart_menu import SmartMenuDialog
from ui.theme import FONT, SIZE_BODY
from ui.widgets import autofit, button, clear, page_header, row_tags, table, toolbar

MEAL = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}
STATUS = {"draft": "草稿", "published": "已发布"}
FILTERS = (("全部餐次", None), ("早餐", "breakfast"), ("午餐", "lunch"), ("晚餐", "dinner"))

COLS = (("date", "供餐日期", 135, "center"), ("meal", "餐次", 90, "center"),
        ("title", "菜单标题", 190, "w"), ("items", "菜品数", 85, "center"),
        ("portions", "计划份数", 100, "e"), ("status", "状态", 95, "center"),
        ("ver", "最新版本", 100, "center"))


class MenusPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 16))
        self.ctx = ctx

        page_header(self, "菜单与版本",
                    "按餐次筛选；整天编排一次建三张；发布时确定日期并预览整份菜单")

        bar = toolbar(self)
        button(bar, "＋ 整天编排", self.on_dayplan, accent=True)
        button(bar, "智能配餐", self.on_smart)
        button(bar, "＋ 单餐菜单", self.on_new_single)
        button(bar, "编排菜品", self.on_arrange)
        button(bar, "食材需求", self.on_demand)
        button(bar, "预览并发布", self.on_publish)
        button(bar, "修订", self.on_revise)
        button(bar, "推送历史", self.on_versions)
        button(bar, "批量删除", self.on_delete)
        button(bar, "刷新", self.refresh)

        filt = ttk.Frame(self)
        filt.pack(fill="x", pady=(0, 8))
        ttk.Label(filt, text="分类筛选", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.filter_var = tk.StringVar(value=FILTERS[0][0])
        combo = ttk.Combobox(filt, textvariable=self.filter_var, state="readonly",
                             values=[f[0] for f in FILTERS], width=12,
                             font=(FONT, SIZE_BODY))
        combo.pack(side="left")
        combo.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        ttk.Label(filt, text="搜索", style="Muted.TLabel").pack(side="left", padx=(18, 8))
        self.search = tk.StringVar()
        entry = ttk.Entry(filt, textvariable=self.search, width=22, font=(FONT, SIZE_BODY))
        entry.pack(side="left")
        entry.bind("<KeyRelease>", lambda _e: self.refresh())
        self.summary = ttk.Label(filt, text="", style="Muted.TLabel")
        self.summary.pack(side="right")

        # 说明先占住底部，表格后放；否则窗口一矮说明就被挤出可视区
        ttk.Label(self, text="Ctrl / Shift 可多选后「批量删除」　·　发布必须填写变更说明"
                             "　·　双击查看推送历史",
                  style="Muted.TLabel").pack(side="bottom", anchor="w", pady=(8, 0))

        self._wrap, self.tree = table(self, COLS, height=15, expand=True,
                                      selectmode="extended")
        self.tree.bind("<Double-1>", lambda _e: self.on_versions())
        self._refit = autofit(self._wrap, self.tree, self)

    # ------------------------------------------------------------ 列表
    def _meal_filter(self) -> str | None:
        for label, key in FILTERS:
            if label == self.filter_var.get():
                return key
        return None

    def refresh(self) -> None:
        rows = repo.list_menus(self.ctx.conn, self._meal_filter(),
                               self.search.get().strip())
        clear(self.tree)
        published = draft = 0
        for i, m in enumerate(rows):
            status_label = STATUS.get(m["status"], m["status"])
            published += 1 if m["status"] == "published" else 0
            draft += 1 if m["status"] == "draft" else 0
            self.tree.insert("", "end", iid=str(m["id"]), values=(
                m["menu_date"] or "未定（发布时选择）",
                MEAL.get(m["meal_type"], m["meal_type"]),
                m["title"] or "-",
                m["item_count"], int(m["portions"]), status_label,
                f"v{m['last_version']}" if m["last_version"] else "-"),
                tags=row_tags(i, status_label))
        self.summary.configure(
            text=f"共 {len(rows)} 张　·　已发布 {published}　·　草稿 {draft}")
        self.after_idle(self._refit)

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请先选择一张菜单", parent=self)
            return None
        return int(sel[0])

    # ------------------------------------------------------------ 新建
    def on_dayplan(self) -> None:
        DayPlanDialog(self, self.ctx, on_done=self.refresh)

    def on_new_single(self) -> None:
        dlg = tk.Toplevel(self)
        dlg.title("新建单餐菜单")
        dlg.resizable(False, False)
        dlg.configure(bg="#EFF4F1")
        dlg.transient(self.winfo_toplevel())
        wrap = ttk.Frame(dlg, padding=(24, 18, 24, 16))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="新建单餐菜单", style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="日期可以留空，等发布时再定",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 14))

        form = ttk.Frame(wrap, style="Surface.TFrame", padding=(18, 14))
        form.pack(fill="x")
        ttk.Label(form, text="餐次", style="Surface.TLabel").grid(
            row=0, column=0, sticky="e", padx=(0, 10), pady=7)
        meal_var = tk.StringVar(value="午餐")
        ttk.Combobox(form, textvariable=meal_var, values=["早餐", "午餐", "晚餐"],
                     state="readonly", width=12).grid(row=0, column=1, sticky="w")
        ttk.Label(form, text="菜单标题", style="Surface.TLabel").grid(
            row=1, column=0, sticky="e", padx=(0, 10), pady=7)
        title_var = tk.StringVar(value="")
        ttk.Entry(form, textvariable=title_var, width=20).grid(row=1, column=1, sticky="w")
        ttk.Label(form, text="选项，例如「A 套餐」", style="SurfaceMuted.TLabel").grid(
            row=1, column=2, sticky="w", padx=(10, 0))
        ttk.Label(form, text="供餐日期（可空）", style="Surface.TLabel").grid(
            row=2, column=0, sticky="e", padx=(0, 10), pady=7)
        date_var = tk.StringVar(value="")
        ttk.Entry(form, textvariable=date_var, width=20).grid(row=2, column=1, sticky="w")
        ttk.Label(form, text="留空则等发布时再定", style="SurfaceMuted.TLabel").grid(
            row=2, column=2, sticky="w", padx=(10, 0))

        reverse = {v: k for k, v in MEAL.items()}
        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(18, 0))

        def _save() -> None:
            raw = date_var.get().strip()
            if raw:
                try:
                    date.fromisoformat(raw)
                except ValueError:
                    messagebox.showerror("日期无效", "格式应为 YYYY-MM-DD，或留空",
                                         parent=dlg)
                    return
            key = reverse[meal_var.get()]
            if raw and repo.find_menu(self.ctx.conn, raw, key):
                messagebox.showerror("无法新建", "该日期该餐次已存在菜单", parent=dlg)
                return
            try:
                with self.ctx.conn:
                    repo.insert_menu(self.ctx.conn, key, raw or None, "",
                                     title_var.get().strip(), self.ctx.operator)
            except sqlite3.IntegrityError:
                messagebox.showerror("无法新建", "该日期该餐次已存在菜单", parent=dlg)
                return
            dlg.destroy()
            self.refresh()

        ttk.Button(bar, text="取消", command=dlg.destroy).pack(side="right")
        ttk.Button(bar, text="创建", style="Accent.TButton",
                   command=_save).pack(side="right", padx=(0, 8))

    # ------------------------------------------------------------ 操作
    def on_smart(self) -> None:
        """智能配餐：出草案 → 预览 → 写入菜单。"""
        SmartMenuDialog(self, self.ctx, on_done=self.refresh)

    def on_arrange(self) -> None:
        mid = self._selected()
        if mid:
            ArrangeDialog(self, self.ctx, mid, on_done=self.refresh)

    def on_demand(self) -> None:
        mid = self._selected()
        if mid:
            DemandDialog(self, self.ctx, mid)

    def on_publish(self) -> None:
        mid = self._selected()
        if mid:
            PublishDialog(self, self.ctx, mid, on_done=self.refresh)

    def on_revise(self) -> None:
        mid = self._selected()
        if not mid:
            return
        reason = PromptDialog(self, "修订菜单", "修订原因（必填）",
                              "例如：胡萝卜缺货，番茄炒蛋改为西红柿炒蛋").ask()
        if not reason:
            return
        try:
            res = version_service.revise(self.ctx.conn, mid, reason, self.ctx.operator)
        except ServiceError as exc:
            messagebox.showerror("无法修订", str(exc), parent=self)
            return
        self.refresh()
        messagebox.showinfo(
            "已创建修订稿",
            f"v{res['version_no']} 草稿已基于 v{res['based_on']} 生成\n"
            "修改内容后请再次「预览并发布」", parent=self)

    def on_versions(self) -> None:
        mid = self._selected()
        if mid:
            VersionsDialog(self, self.ctx, mid)

    def on_delete(self) -> None:
        """批量删除：可选多条，含已发布菜单（其版本历史一并删除）。"""
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("未选择",
                                "请先选中要删除的菜单（按住 Ctrl / Shift 可多选）",
                                parent=self)
            return
        rows = [repo.get_menu(self.ctx.conn, int(mid)) for mid in selected]
        rows = [m for m in rows if m is not None]
        published = [m for m in rows if m["status"] == "published"]

        text = f"确认删除选中的 {len(rows)} 张菜单？"
        if published:
            text += (f"\n\n其中 {len(published)} 张已发布，"
                     "其版本快照与推送历史会一并删除，且无法恢复。")
        if not messagebox.askyesno("批量删除", text, parent=self):
            return

        failed = []
        with self.ctx.conn:
            for menu in rows:
                try:
                    repo.delete_menu(self.ctx.conn, int(menu["id"]))
                except Exception as exc:      # 单条失败不影响其余
                    failed.append(f"{menu['menu_date'] or '未定'}：{exc}")
        self.refresh()
        if failed:
            messagebox.showwarning("部分未删除", "\n".join(failed), parent=self)
        else:
            messagebox.showinfo("已删除", f"共删除 {len(rows)} 张菜单", parent=self)
