"""食材台账：分类快捷查询、状态快捷筛选、关键字搜索，以及库存动作入口。

三种筛选可以叠加：先点分类再点状态再打字，结果会同时收窄。
顶部标签上直接带数量（蔬菜 12 / 预警 5），不用点了才知道有没有东西。
"""
from __future__ import annotations

import tkinter as tk
from datetime import date, timedelta
from tkinter import messagebox, ttk

from core import repo
from core.data import supply as supply_data
from core.services import catalog as catalog_service
from core.services import inventory
from core.services import supply as supply_service
from ui.dialogs.batch_out import BatchOutDialog
from ui.dialogs.batches import BatchesDialog
from ui.dialogs.detail import show_table
from ui.dialogs.ledger import LedgerDialog
from ui.dialogs.stock import NewIngredientDialog, StockDialog
from ui.theme import PALETTE
from ui.widgets import (FlowBar, autofit, button, clear, page_header, row_tags,
                        table, toolbar)

COLS = (
    ("name", "食材名称", 124, "w"),
    ("spec", "规格", 108, "w"),
    ("category", "分类", 72, "center"),
    ("allergen", "过敏原", 76, "w"),
    ("balance", "结存", 96, "e"),
    ("safety", "安全库存", 92, "e"),
    ("status", "状态", 64, "center"),
    ("price", "单价", 116, "e"),
    ("purchase", "累计购入", 112, "e"),
    ("expire", "最近到期", 96, "center"),
)

# 排序：用户最关心的三个口径
ORDERS = (("默认（按分类）", "default"), ("累计购入从高到低", "purchase"),
          ("库存值从高到低", "value"), ("结存从高到低", "balance"))

# 状态快捷筛选：键, 标签
STATUS_FILTERS = (("all", "全部状态"), ("alert", "预警"), ("low", "偏低"),
                  ("out", "零库存 / 缺货"), ("expiring", "临期 3 天"))
EXPIRING_DAYS = 3


class IngredientsPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 16))
        self.ctx = ctx
        self._rows: list = []
        self._status: dict[int, str] = {}
        self._expiring: set[int] = set()
        self.category = "全部"
        self.status = "all"
        self.keyword = ""
        self._cat_bar: FlowBar | None = None
        self._status_bar: FlowBar | None = None
        self._cat_buttons: dict[str, ttk.Button] = {}
        self._status_buttons: dict[str, ttk.Button] = {}

        page_header(self, "食材台账",
                    "结存由流水求和得出；批次余量单独保存用于先到期先出（FEFO）")

        bar = toolbar(self)
        button(bar, "＋ 新增食材", self.on_new, accent=True)
        button(bar, "入库", lambda: self.on_action("in"))
        button(bar, "领用出库", lambda: self.on_action("out"))
        button(bar, "批量出库", self.on_batch_out)
        button(bar, "报损", lambda: self.on_action("waste"))
        button(bar, "盘点", lambda: self.on_action("stocktake"))
        button(bar, "批次明细", self.on_batches)
        button(bar, "查看流水", self.on_ledger)
        button(bar, "供货来源", self.on_suppliers)
        button(bar, "补全档案", self.on_backfill)
        button(bar, "刷新", self.refresh)

        self._build_filters()

        self.summary = ttk.Label(self, text="", style="Muted.TLabel")
        self.summary.pack(anchor="w", pady=(0, 8))

        # 先占住底部说明，再放表格：表格是 expand 的，后放说明会被挤出窗口
        self._note = ttk.Label(self, text="累计购入＝历次入库数量×入库单价（含期初建账）"
                                          "　·　双击任意行看流水　·　F5 刷新",
                               style="Muted.TLabel", wraplength=1000, justify="left")
        self._note.pack(side="bottom", anchor="w", pady=(8, 0))

        self._wrap, self.tree = table(self, COLS, height=14, expand=True)
        self.tree.bind("<Double-1>", lambda _e: self.on_ledger())
        self._refit = autofit(self._wrap, self.tree, self)

    # ------------------------------------------------------------ 筛选区
    def _build_filters(self) -> None:
        # 筛选区收进一张白卡片：三行条件自成一组，跟下面的表格分开
        shell = tk.Frame(self, bg=PALETTE["line"])
        shell.pack(fill="x", pady=(0, 8))
        box = tk.Frame(shell, bg=PALETTE["surface"])
        box.pack(fill="both", expand=True, padx=1, pady=1)

        line1 = ttk.Frame(box, style="Surface.TFrame")
        line1.pack(fill="x", padx=12, pady=(10, 0))
        line1.pack(fill="x")
        ttk.Label(line1, text="分类", style="SurfaceMuted.TLabel",
                  width=4).pack(side="left", padx=(0, 4))
        holder = ttk.Frame(line1, style="Surface.TFrame")
        holder.pack(side="left", fill="x", expand=True)
        self._cat_bar = FlowBar(holder, gap=6)
        self._cat_bar.pack(fill="x")

        line2 = ttk.Frame(box, style="Surface.TFrame")
        line2.pack(fill="x", padx=12, pady=(4, 0))
        ttk.Label(line2, text="状态", style="SurfaceMuted.TLabel",
                  width=4).pack(side="left", padx=(0, 4))
        holder2 = ttk.Frame(line2, style="Surface.TFrame")
        holder2.pack(side="left", fill="x", expand=True)
        self._status_bar = FlowBar(holder2, gap=6)
        self._status_bar.pack(fill="x")

        for key, label in STATUS_FILTERS:
            btn = ttk.Button(self._status_bar, text=label, style="Chip.TButton",
                             command=lambda k=key: self.set_status(k))
            self._status_bar.add(btn)
            self._status_buttons[key] = btn

        search = ttk.Frame(box, style="Surface.TFrame")
        search.pack(fill="x", padx=12, pady=(8, 10))
        ttk.Label(search, text="搜索", style="SurfaceMuted.TLabel",
                  width=4).pack(side="left", padx=(0, 4))
        self.keyword_var = tk.StringVar()
        entry = ttk.Entry(search, textvariable=self.keyword_var, width=26)
        entry.pack(side="left")
        entry.bind("<KeyRelease>", lambda _e: self._on_search())
        ttk.Label(search, text="输入食材名称、分类或规格，边打边筛",
                  style="SurfaceMuted.TLabel").pack(side="left", padx=(10, 0))
        ttk.Button(search, text="清空条件", style="Small.TButton",
                   command=self.reset_filters).pack(side="left", padx=(10, 0))
        ttk.Label(search, text="排序", style="SurfaceMuted.TLabel").pack(
            side="left", padx=(14, 4))
        self.order_var = tk.StringVar(value=ORDERS[0][0])
        combo = ttk.Combobox(search, textvariable=self.order_var, width=16,
                             state="readonly",
                             values=[label for label, _key in ORDERS])
        combo.pack(side="left")
        combo.bind("<<ComboboxSelected>>", lambda _e: self._fill())

    def _rebuild_categories(self) -> None:
        if self._cat_bar is None:
            return
        self._cat_bar.clear()
        self._cat_buttons.clear()
        counts: dict[str, int] = {}
        for row in self._rows:
            counts[str(row["category"])] = counts.get(str(row["category"]), 0) + 1
        items = [("全部", len(self._rows))] + sorted(counts.items())
        for name, count in items:
            btn = ttk.Button(self._cat_bar, text=f"{name} {count}",
                             style="Chip.TButton",
                             command=lambda n=name: self.set_category(n))
            self._cat_bar.add(btn)
            self._cat_buttons[name] = btn
        self._paint_chips()

    def _paint_chips(self) -> None:
        for name, btn in self._cat_buttons.items():
            active = name == self.category
            btn.configure(style="ChipOn.TButton" if active else "Chip.TButton")
        for key, btn in self._status_buttons.items():
            active = key == self.status
            btn.configure(style="ChipOn.TButton" if active else "Chip.TButton")

    def set_category(self, name: str) -> None:
        self.category = name
        self._paint_chips()
        self._fill()

    def set_status(self, key: str) -> None:
        self.status = key
        self._paint_chips()
        self._fill()

    def _on_search(self) -> None:
        self.keyword = self.keyword_var.get().strip().lower()
        self._fill()

    def reset_filters(self) -> None:
        self.category = "全部"
        self.status = "all"
        self.keyword = ""
        self.keyword_var.set("")
        self._paint_chips()
        self._fill()

    # ------------------------------------------------------------ 数据
    def refresh(self) -> None:
        self._rows = list(repo.list_ingredients(self.ctx.conn))
        limit = (date.today() + timedelta(days=EXPIRING_DAYS)).isoformat()
        self._status = {}
        self._expiring = set()
        for row in self._rows:
            ing_id = int(row["id"])
            is_expiring = bool(row["nearest_expire"]) and row["nearest_expire"] <= limit
            if is_expiring:
                self._expiring.add(ing_id)
            self._status[ing_id] = inventory.status_of(
                float(row["balance"]), float(row["safety_stock"]), is_expiring)
        self._rebuild_categories()
        self._fill()

    def _matches(self, row) -> bool:
        ing_id = int(row["id"])
        status = self._status.get(ing_id, "正常")
        if self.category != "全部" and str(row["category"]) != self.category:
            return False
        if self.status == "alert" and status not in ("偏低", "缺货"):
            if ing_id not in self._expiring:
                return False
        elif self.status == "low" and status != "偏低":
            return False
        elif self.status == "out" and status != "缺货":
            return False
        elif self.status == "expiring" and ing_id not in self._expiring:
            return False
        if self.keyword:
            haystack = " ".join(str(row[k]) for k in
                                ("name", "category", "spec", "unit",
                                 "allergen_tags")).lower()
            if self.keyword not in haystack:
                return False
        return True

    def _visible_rows(self) -> list:
        rows = [row for row in self._rows if self._matches(row)]
        key = dict((label, code) for label, code in ORDERS).get(
            self.order_var.get(), "default")
        if key == "purchase":
            rows.sort(key=lambda r: -float(r["purchase_amt"] or 0))
        elif key == "value":
            rows.sort(key=lambda r: -(float(r["balance"]) * float(r["current_price"])))
        elif key == "balance":
            rows.sort(key=lambda r: -float(r["balance"]))
        return rows

    def _fill(self) -> None:
        clear(self.tree)
        shown = 0
        value_sum = 0.0
        purchase_sum = 0.0
        for row in self._visible_rows():
            ing_id = int(row["id"])
            unit = row["unit"]
            status = self._status.get(ing_id, "正常")
            value_sum += float(row["balance"]) * float(row["current_price"])
            bought = float(row["purchase_amt"] or 0)
            purchase_sum += bought
            self.tree.insert("", "end", iid=str(ing_id), values=(
                row["name"], row["spec"] or "—", row["category"],
                (row["allergen_tags"] or "").replace(",", " · ") or "—",
                f"{row['balance']:.2f} {unit}",
                f"{row['safety_stock']:.2f} {unit}",
                status,
                f"{row['current_price']:.2f} 元/{unit}",
                f"{bought:,.2f} 元" if bought else "—",
                row["nearest_expire"] or "-"),
                tags=row_tags(shown, status))
            shown += 1

        total = len(self._rows)
        alerts = sum(1 for v in self._status.values() if v in ("偏低", "缺货"))
        conds = []
        if self.category != "全部":
            conds.append(f"分类「{self.category}」")
        if self.status != "all":
            conds.append(dict((k, l) for k, l in STATUS_FILTERS)[self.status])
        if self.keyword:
            conds.append(f"关键字「{self.keyword}」")
        cond_text = "　筛选：" + " + ".join(conds) if conds else ""
        all_purchase = sum(float(r["purchase_amt"] or 0) for r in self._rows)
        # 全选时不再重复报一遍全库数，只有在筛选后才补一句对照
        extra = ("" if abs(purchase_sum - all_purchase) < 0.005
                 else f"（全库 {all_purchase:,.2f} 元）")
        self.summary.configure(
            text=f"显示 {shown} / {total} 种食材{cond_text}　·　"
                 f"库存值 {value_sum:,.2f} 元　·　"
                 f"累计购入 {purchase_sum:,.2f} 元{extra}　·　"
                 f"预警 {alerts} 项　·　临期 {len(self._expiring)} 项")
        self.after_idle(self._refit)

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请先在列表中选择一种食材", parent=self)
            return None
        ing = repo.get_ingredient(self.ctx.conn, int(sel[0]))
        if ing is None:
            messagebox.showerror("数据异常", "该食材已不存在，请刷新", parent=self)
        return ing

    # ------------------------------------------------------------ 动作
    def on_new(self) -> None:
        NewIngredientDialog(self, self.ctx, on_done=self.refresh)

    def on_backfill(self) -> None:
        """一条命令补齐食材档案：规格、过敏原、菜品标签，外加按分类配供应商。"""
        try:
            result = catalog_service.backfill_profiles(self.ctx.conn, self.ctx.operator)
            goods = supply_service.ensure_supplier_coverage(
                self.ctx.conn, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("补全失败", str(exc), parent=self)
            return
        messagebox.showinfo(
            "档案补全完成",
            f"规格补 {result['spec']} 项　·　过敏原补 {result['allergen']} 项\n"
            f"菜品过敏原标签更新 {result['dish']} 道\n"
            f"供应商新增 {len(goods['created'])} 家　·　"
            f"新补供货关系 {goods['links']} 条　·　"
            f"覆盖率 {goods['covered']}/{goods['total']} 种\n\n"
            "只填了空着的字段，手工维护过的内容不会被覆盖。", parent=self)
        self.refresh()

    def on_action(self, mode: str) -> None:
        ing = self._selected()
        if ing is not None:
            StockDialog(self, self.ctx, ing, mode, on_done=self.refresh)

    def on_batch_out(self) -> None:
        BatchOutDialog(self, self.ctx, on_done=self.refresh)

    def on_batches(self) -> None:
        ing = self._selected()
        if ing is not None:
            BatchesDialog(self, self.ctx, int(ing["id"]), on_done=self.refresh)

    def on_ledger(self) -> None:
        ing = self._selected()
        if ing is not None:
            LedgerDialog(self, self.ctx, int(ing["id"]), on_done=self.refresh)

    def on_suppliers(self) -> None:
        """一种食材从哪几家买过、各家什么价 —— 比价与换供应商都看这张表。"""
        ing = self._selected()
        if ing is None:
            return
        ing_id = int(ing["id"])
        # 结存要现算：get_ingredient 只取 ingredient 表这一行，没有 balance 字段，
        # 之前直接读 ing["balance"] 会抛 KeyError 被 Tk 吞掉，点了就像没反应。
        balance = repo.balance(self.ctx.conn, ing_id)
        rows = supply_data.ingredient_suppliers(self.ctx.conn, ing_id)
        if not rows:
            messagebox.showinfo(
                "暂无供货来源",
                f"「{ing['name']}」还没有对应的供应商。\n\n"
                "去「采购与供应商 → 供应商档案」点「按分类补齐供货」，"
                "或在本页点「补全档案」，系统会按食材分类配好供应商与报价。",
                parent=self)
            return
        total_amt = sum(row["amount"] for row in rows)
        supply_count = sum(1 for row in rows if row["qty"] > 0)
        for row in rows:
            if row["primary"]:
                row["name"] = f"{row['name']}（主供）"
        show_table(self, f"{ing['name']} · 供货来源",
                   f"共 {len(rows)} 家供应商（已供货 {supply_count} 家）　·　"
                   f"累计入库 {total_amt:,.2f} 元　·　"
                   f"当前结存 {balance:,.2f} {ing['unit']}",
                   (("name", "供应商", 186, "w"), ("state", "状态", 82, "center"),
                    ("qty", "累计入库", 96, "e"), ("amount", "入库金额", 108, "e"),
                    ("share", "金额占比", 86, "e"),
                    ("quote_price", "最新报价", 96, "e"),
                    ("quote_date", "报价日期", 102, "center"),
                    ("last_at", "最近进货", 102, "center")),
                   [(row["name"], row["state"], f"{row['qty']:,.2f}",
                     f"{row['amount']:,.2f}",
                     f"{(row['amount'] / total_amt * 100) if total_amt else 0:.1f}%",
                     f"{row['quote_price']:.2f}" if row["quote_price"] else "—",
                     row["quote_date"] or "—", row["last_at"] or "—")
                    for row in rows],
                   note="「已供货」按实际上货流水统计，「仅报价」是还没下过单的备选供应商；"
                        "金额占比只算入库，领用与报损不计入")
