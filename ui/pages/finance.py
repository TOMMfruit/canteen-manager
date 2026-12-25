"""收支与工资：营业登记、支出登记、日/月汇总、工资表与经营分析。

一页看全「钱从哪来、花到哪去、赚了多少」：
    收支总览  每天的收入 / 支出 / 利润，以及逐月对比
    收入登记  按菜品或按餐次登记营业额，可删可改
    支出登记  手工支出 + 采购自动 / 工资发放回写的支出，一笔不落
    工资表    按月生成、逐人调整、发放并自动记支出
    经营分析  卖了什么、买了多少、该补什么、什么该下架
"""
from __future__ import annotations

import tkinter as tk
from datetime import date, timedelta
from tkinter import messagebox, ttk

from core.data import finance as fin
from core.services import analytics, finance as finance_svc
from ui.dialogs.form import (CHOICE, DATE, ENTITY, MULTILINE, NUMBER, TEXT,
                             ask_form, field)
from ui.theme import FONT, PALETTE
from ui.widgets import (DataTab, button, clear, fit_rows_to_data, metric_card,
                        page_header, row_tags, scroll_container, table)

MEAL = fin.MEAL_LABELS
PERIODS = (("本月", "month"), ("上月", "last"), ("近 7 天", "d7"),
           ("近 30 天", "d30"), ("今年", "year"), ("自定义", "custom"))
# 指标卡标题前缀：上面的框必须和下面的天数说同一件事，
# 否则「本月收入」配着一张近 7 天的日表，看的人第一眼就糊涂。
PERIOD_PREFIX = {"month": "本月", "last": "上月", "d7": "近 7 天",
                 "d30": "近 30 天", "year": "今年", "custom": "所选期间"}

SALE_COLS = (("sale_date", "日期", 118, "center"), ("meal", "餐次", 66, "center"),
             ("dish_name", "菜品", 150, "w"), ("category", "分类", 74, "center"),
             ("portions", "份数", 70, "e"), ("unit_price", "单价", 76, "e"),
             ("amount", "金额", 96, "e"), ("channel", "收款", 70, "center"),
             ("operator", "登记人", 84, "w"), ("note", "备注", 170, "w"))

EXPENSE_COLS = (("expense_date", "日期", 118, "center"), ("category", "类别", 100, "w"),
                ("amount", "金额", 100, "e"), ("payee", "收款方", 150, "w"),
                ("method", "方式", 70, "center"), ("source", "来源", 90, "center"),
                ("operator", "登记人", 84, "w"), ("note", "备注", 200, "w"))

PAY_COLS = (("month", "月份", 92, "center"), ("emp_name", "姓名", 80, "w"),
            ("dept", "部门", 96, "w"), ("base_salary", "基本工资", 90, "e"),
            ("post_allow", "津贴", 76, "e"), ("overtime_pay", "加班", 76, "e"),
            ("bonus", "奖金", 76, "e"), ("attendance_deduct", "考勤扣", 80, "e"),
            ("insurance", "社保", 76, "e"), ("other_deduct", "其他扣", 80, "e"),
            ("gross", "应发", 92, "e"), ("net", "实发", 92, "e"),
            ("attend", "出勤/请/缺", 96, "center"), ("status", "状态", 66, "center"))

DAILY_COLS = (("day", "日期", 108, "center"), ("income", "收入", 94, "e"),
              ("food_cost", "食材成本", 90, "e"), ("payroll", "人工工资", 90, "e"),
              ("other_cost", "其他支出", 90, "e"), ("expense", "支出合计", 96, "e"),
              ("profit", "利润", 96, "e"), ("margin", "利润率", 74, "e"))

MONTH_COLS = (("ym", "月份", 96, "center"), ("income", "收入", 104, "e"),
              ("expense", "支出", 100, "e"), ("profit", "利润", 100, "e"),
              ("margin", "利润率", 80, "e"), ("portions", "份数", 90, "e"),
              ("avg_price", "客单价", 86, "e"))

RANK_COLS = (("name", "菜品", 150, "w"), ("category", "分类", 74, "center"),
             ("portions", "销量(份)", 90, "e"), ("per_day", "日均", 70, "e"),
             ("amount", "销额", 100, "e"), ("gross", "毛利", 100, "e"),
             ("margin", "毛利率", 80, "e"))

ADVICE_COLS = (("name", "食材", 130, "w"), ("category", "分类", 80, "center"),
               ("balance", "结存", 84, "e"), ("daily", "日均用量", 92, "e"),
               ("days_left", "可用天数", 90, "e"), ("suggest_qty", "建议进货", 96, "e"),
               ("amount", "预计金额", 96, "e"))

SLOW_COLS = (("name", "菜品", 150, "w"), ("category", "分类", 80, "center"),
             ("portions", "近30天销量", 100, "e"), ("last_sale", "最后卖出", 100, "center"),
             ("tip", "建议", 260, "w"))

BOUGHT_COLS = (("name", "食材", 140, "w"), ("category", "分类", 80, "center"),
               ("qty", "入库量", 90, "e"), ("unit", "单位", 60, "center"),
               ("amount", "金额", 100, "e"), ("share", "占比", 70, "e"),
               ("last_price", "最近进价", 92, "e"))


def _period_range(code: str, custom: tuple[str, str] | None = None) -> tuple[str, str]:
    today = date.today()
    if code == "month":
        return today.replace(day=1).isoformat(), today.isoformat()
    if code == "last":
        last_day = today.replace(day=1) - timedelta(days=1)
        return last_day.replace(day=1).isoformat(), last_day.isoformat()
    if code == "d7":
        return (today - timedelta(days=6)).isoformat(), today.isoformat()
    if code == "d30":
        return (today - timedelta(days=29)).isoformat(), today.isoformat()
    if code == "year":
        return today.replace(month=1, day=1).isoformat(), today.isoformat()
    if custom:
        return custom
    return today.replace(day=1).isoformat(), today.isoformat()


class FinancePage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 12))
        self.ctx = ctx
        today = date.today()
        self.start_var = tk.StringVar(value=today.replace(day=1).isoformat())
        self.end_var = tk.StringVar(value=today.isoformat())
        self.period_var = tk.StringVar(value=PERIODS[0][0])
        self.month_var = tk.StringVar(value=today.strftime("%Y-%m"))
        self.ana_days = tk.StringVar(value="30")

        page_header(self, "收支与工资",
                    "营业收入、各类支出、每日与每月利润，以及按月工资表 —— "
                    "工资发放自动记一笔「人工工资」支出，账实一致")

        cards = ttk.Frame(self)
        cards.pack(fill="x", pady=(14, 6))
        self.metrics: dict[str, ttk.Label] = {}
        self.metric_hints: dict[str, ttk.Label] = {}
        self.metric_cards: dict[str, ttk.Frame] = {}
        for index, (key, title, hint) in enumerate((
                ("income", "收入", "含各餐次各渠道"),
                ("expense", "支出", "食材 + 工资 + 其他"),
                ("profit", "利润", "收入 − 支出"),
                ("rate", "食材成本率", "食材成本 ÷ 收入"),
                ("pending", "本月待发工资", "本月未发放"))):
            card, value, hint_label = metric_card(cards, title, hint,
                                                  compact=True, hint_slot=True)
            card.grid(row=0, column=index, sticky="ew", padx=(0, 10))
            cards.columnconfigure(index, weight=1, uniform="card")
            self.metrics[key] = value
            self.metric_hints[key] = hint_label
            self.metric_cards[key] = card

        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True, pady=(10, 0))
        self._build_overview()
        self._build_sales()
        self._build_expenses()
        self._build_payroll()
        self._build_analysis()
        self.book.bind("<<NotebookTabChanged>>", lambda _e: self.refresh())

    # ------------------------------------------------------------ 总览
    def _build_overview(self) -> None:
        # 两张表叠在一起，窗口不够高时下面的月度表会被裁掉，所以整页可滚动
        outer, tab, _canvas = scroll_container(self.book)
        self.book.add(outer, text=" 收支总览 ")
        tab.configure(padding=(2, 10, 2, 4))

        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="期间", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        box = ttk.Combobox(bar, textvariable=self.period_var, state="readonly",
                           values=[p[0] for p in PERIODS], width=9, font=(FONT, 10))
        box.pack(side="left", padx=(0, 10))
        box.bind("<<ComboboxSelected>>", lambda _e: self._on_period())
        ttk.Label(bar, text="起", style="Muted.TLabel").pack(side="left")
        ttk.Entry(bar, textvariable=self.start_var, width=11).pack(side="left", padx=4)
        ttk.Label(bar, text="止", style="Muted.TLabel").pack(side="left")
        ttk.Entry(bar, textvariable=self.end_var, width=11).pack(side="left", padx=4)
        ttk.Button(bar, text="查询", style="Accent.TButton",
                   command=self.refresh_overview).pack(side="left", padx=(8, 6))
        ttk.Button(bar, text="补记采购支出",
                   command=self.on_backfill).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="刷新", command=self.refresh).pack(side="left")

        self.over_summary = ttk.Label(tab, text="", style="Muted.TLabel",
                                      justify="left")
        self.over_summary.pack(anchor="w", pady=(0, 2))
        # 把「这段日子到底有多少天、几个月有记录」写明白：
        # 「今年」是 1 月 1 日累计到昨天，不是 12 个月 × 月均，
        # 数据只有三个月时，全年数看着比「上月 × 12」小很多，不解释容易被当成算错。
        self.period_note = ttk.Label(tab, text="", style="Muted.TLabel",
                                     justify="left")
        self.period_note.pack(anchor="w", pady=(0, 8))
        # 窗口变窄时自动折行，宁可多占一行，也不要被右边裁掉半句话
        tab.bind("<Configure>", self._fit_labels, add="+")

        ttk.Label(tab, text="每日收支", style="H2.TLabel").pack(anchor="w", pady=(2, 4))
        _w1, self.daily_tree = table(tab, DAILY_COLS, height=6, xscroll=False,
                                expand=False)

        head = ttk.Frame(tab)
        head.pack(fill="x", pady=(14, 4))
        ttk.Label(head, text="月度收支与利润", style="H2.TLabel").pack(side="left")
        ttk.Label(head, text="固定最近 12 个月，与上方期间无关",
                  style="Muted.TLabel").pack(side="right")
        _w2, self.month_tree = table(tab, MONTH_COLS, height=5, xscroll=False,
                                expand=False)
        for tree in (self.daily_tree, self.month_tree):
            # 合计行用中性浅灰蓝：绿色留给「赚了」，合计本身不是状态
            tree.tag_configure("total", background="#F3EDE4",
                               foreground=PALETTE["text"])

    # ------------------------------------------------------------ 收入
    def _build_sales(self) -> None:
        tab = DataTab(self.book, SALE_COLS,
                      actions=(("＋ 登记收入", self.on_add_sale, True),
                               ("按菜单批量登记", self.on_quick_sale),
                               ("删除选中", self.on_del_sale),
                               ("刷新", self.refresh_sales)),
                      height=14,
                      note="登记时选菜品会自动带出售价与分类；只想记餐次总额时，"
                           "菜品留空、直接填金额即可")
        tab.on_activate = lambda _row: self.on_add_sale()
        self.tab_sales = tab
        self.filter_bar = ttk.Frame(tab)
        self.filter_bar.pack(fill="x", pady=(0, 8), before=tab.summary)
        self.sales_keyword = tk.StringVar()
        ttk.Label(self.filter_bar, text="日期从", style="Muted.TLabel").pack(side="left")
        self.sales_start = tk.StringVar(value=date.today().replace(day=1).isoformat())
        ttk.Entry(self.filter_bar, textvariable=self.sales_start, width=11).pack(
            side="left", padx=(4, 8))
        ttk.Label(self.filter_bar, text="到", style="Muted.TLabel").pack(side="left")
        self.sales_end = tk.StringVar(value=date.today().isoformat())
        ttk.Entry(self.filter_bar, textvariable=self.sales_end, width=11).pack(
            side="left", padx=(4, 8))
        ttk.Label(self.filter_bar, text="关键字", style="Muted.TLabel").pack(side="left")
        entry = ttk.Entry(self.filter_bar, textvariable=self.sales_keyword, width=16)
        entry.pack(side="left", padx=(4, 8))
        entry.bind("<Return>", lambda _e: self.refresh_sales())
        button(self.filter_bar, "查询", self.refresh_sales)
        self.book.add(tab, text=" 收入登记 ")

    # ------------------------------------------------------------ 支出
    def _build_expenses(self) -> None:
        tab = DataTab(self.book, EXPENSE_COLS,
                      actions=(("＋ 登记支出", self.on_add_expense, True),
                               ("删除选中", self.on_del_expense),
                               ("刷新", self.refresh_expenses)),
                      height=14,
                      note="采购收货与工资发放会自动生成支出，这类记录不能单独删除，"
                           "要走退货或撤销发放")
        self.tab_expenses = tab
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(0, 8), before=tab.summary)
        self.exp_keyword = tk.StringVar()
        ttk.Label(bar, text="日期从", style="Muted.TLabel").pack(side="left")
        self.exp_start = tk.StringVar(value=date.today().replace(day=1).isoformat())
        ttk.Entry(bar, textvariable=self.exp_start, width=11).pack(side="left", padx=(4, 8))
        ttk.Label(bar, text="到", style="Muted.TLabel").pack(side="left")
        self.exp_end = tk.StringVar(value=date.today().isoformat())
        ttk.Entry(bar, textvariable=self.exp_end, width=11).pack(side="left", padx=(4, 8))
        ttk.Label(bar, text="类别", style="Muted.TLabel").pack(side="left")
        self.exp_cat = tk.StringVar(value="全部")
        ttk.Combobox(bar, textvariable=self.exp_cat, state="readonly", width=10,
                     values=["全部", *fin.EXPENSE_CATEGORIES]).pack(side="left", padx=(4, 8))
        ttk.Label(bar, text="关键字", style="Muted.TLabel").pack(side="left")
        ent = ttk.Entry(bar, textvariable=self.exp_keyword, width=14)
        ent.pack(side="left", padx=(4, 8))
        ent.bind("<Return>", lambda _e: self.refresh_expenses())
        button(bar, "查询", self.refresh_expenses)
        self.book.add(tab, text=" 支出登记 ")

    # ------------------------------------------------------------ 工资
    def _build_payroll(self) -> None:
        tab = DataTab(self.book, PAY_COLS,
                      actions=(("生成工资表", self.on_gen_payroll, True),
                               ("调整加班/奖金", self.on_edit_payroll),
                               ("发放选中", self.on_pay_one),
                               ("整月发放", self.on_pay_month),
                               ("撤销发放", self.on_revoke_payroll),
                               ("刷新", self.refresh_payroll)),
                      height=14,
                      note="应发 = 基本工资 + 岗位津贴 + 加班费 + 奖金 − 考勤扣款；"
                           "实发 = 应发 − 社保 − 其他扣款。已发放的不会被重新生成覆盖")
        self.tab_payroll = tab
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(0, 8), before=tab.summary)
        ttk.Label(bar, text="月份", style="Muted.TLabel").pack(side="left")
        ent = ttk.Entry(bar, textvariable=self.month_var, width=9)
        ent.pack(side="left", padx=(4, 10))
        ent.bind("<Return>", lambda _e: self.refresh_payroll())
        ttk.Label(bar, text="格式 YYYY-MM；员工薪资在「员工与健康证」里维护，"
                            "基本工资与津贴都为 0 的人不参与",
                  style="Muted.TLabel").pack(side="left")
        button(bar, "查询", self.refresh_payroll)
        self.book.add(tab, text=" 工资表 ")

    # ------------------------------------------------------------ 分析
    def _build_analysis(self) -> None:
        outer, body, _canvas = scroll_container(self.book)
        self.book.add(outer, text=" 经营分析 ")
        body.configure(padding=(2, 8, 2, 8))

        bar = ttk.Frame(body)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="统计天数", style="Muted.TLabel").pack(side="left")
        ttk.Combobox(bar, textvariable=self.ana_days, state="readonly", width=6,
                     values=["7", "30", "60", "90"]).pack(side="left", padx=(4, 10))
        ttk.Button(bar, text="重新统计", style="Accent.TButton",
                   command=self.refresh_analysis).pack(side="left")

        self.ana_summary = ttk.Label(body, text="", style="Muted.TLabel")
        self.ana_summary.pack(anchor="w", pady=(0, 8))

        self.insight_box = ttk.Frame(body)
        self.insight_box.pack(fill="x", pady=(0, 10))

        # 一句长结论不折行会把整页顶宽，横向滚动条一出来表格就被裁在屏幕外。
        # 折行宽度跟着画布走：窗口变窄就多折两行，永远是「刚刚铺满」。
        self.ana_canvas = _canvas
        self._wrap_labels = [self.ana_summary]
        _canvas.bind("<Configure>", self._rewrap_analysis, add="+")

        ttk.Label(body, text="卖得最好的菜", style="H2.TLabel").pack(anchor="w", pady=(4, 4))
        _w1, self.rank_tree = table(body, RANK_COLS, height=8, expand=False,
                                    xscroll=False)

        ttk.Label(body, text="该多进什么料（按销量反推的日均用量）", style="H2.TLabel").pack(
            anchor="w", pady=(14, 4))
        _w2, self.advice_tree = table(body, ADVICE_COLS, height=8, expand=False,
                                      xscroll=False)

        ttk.Label(body, text="近 30 天几乎没卖动的菜", style="H2.TLabel").pack(
            anchor="w", pady=(14, 4))
        _w3, self.slow_tree = table(body, SLOW_COLS, height=6, expand=False,
                                    xscroll=False)

        ttk.Label(body, text="买过多少（按食材汇总入库）", style="H2.TLabel").pack(
            anchor="w", pady=(14, 4))
        _w4, self.bought_tree = table(body, BOUGHT_COLS, height=8, expand=False,
                                      xscroll=False)
        ttk.Label(body, text="销量反推 = 卖出份数 × 每份用量 ÷ 出成率；"
                             "与出库登记对不上时，说明出库记得太粗",
                  style="Muted.TLabel").pack(anchor="w", pady=(8, 6))

    def _wrap_width(self) -> int:
        """结论文字的折行宽度：按当前画布宽度留出边距，取不到宽度时给个保守值。"""
        width = self.ana_canvas.winfo_width()
        if width <= 1:                      # 还没显示过，画布宽度是 1
            width = 900
        return max(360, width - 40)

    def _rewrap_analysis(self, event) -> None:
        width = max(360, event.width - 40)
        for label in self._wrap_labels:
            try:
                label.configure(wraplength=width)
            except tk.TclError:
                pass

    # ------------------------------------------------------------ 刷新
    def refresh(self) -> None:
        self.refresh_metrics()
        index = self.book.index(self.book.select())
        if index == 0:
            self.refresh_overview()
        elif index == 1:
            self.refresh_sales()
        elif index == 2:
            self.refresh_expenses()
        elif index == 3:
            self.refresh_payroll()
        else:
            self.refresh_analysis()

    def refresh_metrics(self) -> None:
        """顶部五张卡，口径跟着「期间」走 —— 框和下面的日表永远说的是同一段日子。"""
        conn = self.ctx.conn
        start, end = self.start_var.get().strip(), self.end_var.get().strip()
        prefix = PERIOD_PREFIX.get(self._period_code(), "所选期间")
        try:
            stat = finance_svc.summary(conn, start, end)
            data = finance_svc.overview(conn)
        except Exception:
            return
        span = (f"{start[5:]} ~ {end[5:]}"
                if len(start) == 10 and len(end) == 10 else f"{start} ~ {end}")
        self._set_card("income", f"{prefix}收入", f"{stat['income']:,.0f} 元",
                       f"{span} · 含各渠道")
        self._set_card("expense", f"{prefix}支出", f"{stat['expense']:,.0f} 元",
                       f"食材 {stat['food_cost']:,.0f} · 工资 {stat['payroll']:,.0f}")
        self._set_card("profit", f"{prefix}利润", f"{stat['profit']:,.0f} 元",
                       f"利润率 {stat['margin']:.1f}% · {stat['portions']:,} 份")
        self._set_card("rate", f"{prefix}食材成本率", f"{stat['cost_rate']:.1f}%",
                       f"食材 {stat['food_cost']:,.0f} 元")
        self._set_card("pending", "本月待发工资", f"{data['pending_payroll']:,.0f} 元",
                       f"{data['pending_people']} 人本月未发")

    def _set_card(self, key: str, title: str, value: str, hint: str = "") -> None:
        card = self.metric_cards.get(key)
        if card is not None:
            card.title_label.configure(text=title)
        self.metrics[key].configure(text=value)
        self.metric_hints[key].configure(text=hint)

    def _period_code(self) -> str:
        return dict(PERIODS).get(self.period_var.get(), "month")

    def _on_period(self) -> None:
        code = dict(PERIODS).get(self.period_var.get(), "month")
        if code == "custom":
            return
        start, end = _period_range(code)
        self.start_var.set(start)
        self.end_var.set(end)
        self.refresh_overview()

    def refresh_overview(self) -> None:
        conn = self.ctx.conn
        start, end = self.start_var.get().strip(), self.end_var.get().strip()
        try:
            stat = finance_svc.summary(conn, start, end)
        except Exception as exc:
            messagebox.showerror("查询失败", str(exc), parent=self)
            return
        self.refresh_metrics()          # 改期间/改日期后，上面的框同步换口径
        rows = finance_svc.daily_rows(conn, start, end)
        months = finance_svc.monthly_rows(conn, 12)
        self._render_note(start, end, stat, rows)
        self.over_summary.configure(
            text=f"{start} ~ {end}　收入 {stat['income']:,.2f} 元　"
                 f"支出 {stat['expense']:,.2f} 元　利润 {stat['profit']:,.2f} 元　"
                 f"利润率 {stat['margin']:.1f}%　共 {stat['portions']:,} 份　"
                 f"客单价 {stat['avg_price']:.2f} 元")
        self._fill_daily(rows)
        self._fill_months(months)

    def _render_note(self, start: str, end: str, stat: dict,
                     rows: list[dict]) -> None:
        """写清口径：这段时间有多少天、几个月真的录过营业。

        「今年」= 1 月 1 日累计到昨天，不是 12 个月 × 月均。只有三个月数据时，
        全年数自然远小于「上月 × 12」，不标明就容易被当成算错。
        """
        code = self._period_code()
        head = PERIOD_PREFIX.get(code, "所选期间")
        days = len(rows)
        span = sorted({str(row["day"])[:7] for row in rows})
        if not days:
            self.period_note.configure(
                text=f"口径：{head} = {start} ~ {end}　·　"
                     "这段时间没有任何营业或支出记录，所以各项都是 0。")
            return
        months = ("、".join(f"{int(m[5:])} 月" for m in span) if len(span) <= 4
                  else f"{span[0]} ~ {span[-1]}")
        head_line = (f"口径：{head} = {start} ~ {end}　·　有记录 {days} 天，"
                     f"覆盖 {len(span)} 个月（{months}）")
        if stat["income"]:
            head_line += f"　·　日均收入 {stat['income'] / days:,.0f} 元"
        if code == "year" and len(span) < 12:
            tail = ("「今年」是 1 月 1 日累计至今的实有流水，等于上面各月之和，"
                    "不是月均 × 12；没录的月份没有金额，不是漏算。")
        else:
            tail = "指标卡、日表合计、月表合计三处同源，逐项可对。"
        self.period_note.configure(text=f"{head_line}\n{tail}")

    def _fit_labels(self, event) -> None:
        """窗口变窄时让两行说明自动折行，不许被右边缘裁掉。"""
        width = max(320, int(event.width) - 28)
        for label in (self.over_summary, self.period_note):
            label.configure(wraplength=width)

    def _fill_daily(self, rows: list[dict]) -> None:
        clear(self.daily_tree)
        for index, row in enumerate(rows):
            # 只有亏损才标红；赚钱的行走斑马纹，不然整张表一片绿
            tag = "danger" if float(row["profit"]) < 0 else row_tags(index)
            self.daily_tree.insert("", "end", values=(
                row["day"], f"{row['income']:,.2f}", f"{row['food_cost']:,.2f}",
                f"{row['payroll']:,.2f}", f"{row['other_cost']:,.2f}",
                f"{row['expense']:,.2f}", f"{row['profit']:,.2f}",
                f"{row['margin']:.1f}%"), tags=(tag,))
        if not rows:
            self.daily_tree.insert("", "end", values=(
                "—", "0.00", "0.00", "0.00", "0.00", "0.00", "0.00", "—"))
            fit_rows_to_data(self.daily_tree, max_rows=8)
            return
        # 合计行：把「这些天加起来是多少」直接摆出来，和顶部指标卡一眼可对
        totals = {key: sum(float(row[key] or 0) for row in rows)
                  for key in ("income", "food_cost", "payroll", "other_cost",
                              "expense", "profit")}
        margin = totals["profit"] / totals["income"] * 100 if totals["income"] else 0
        self.daily_tree.insert("", "end", values=(
            f"合计 {len(rows)} 天", f"{totals['income']:,.2f}",
            f"{totals['food_cost']:,.2f}", f"{totals['payroll']:,.2f}",
            f"{totals['other_cost']:,.2f}", f"{totals['expense']:,.2f}",
            f"{totals['profit']:,.2f}", f"{margin:.1f}%"), tags=("total",))
        fit_rows_to_data(self.daily_tree, max_rows=8)

    def _fill_months(self, rows: list[dict]) -> None:
        clear(self.month_tree)
        for index, row in enumerate(rows):
            tag = "danger" if float(row["profit"]) < 0 else row_tags(index)
            self.month_tree.insert("", "end", values=(
                row["ym"], f"{row['income']:,.2f}", f"{row['expense']:,.2f}",
                f"{row['profit']:,.2f}", f"{row['margin']:.1f}%",
                f"{row['portions']:,}", f"{row['avg_price']:.2f}"), tags=(tag,))
        if not rows:
            self.month_tree.insert("", "end", values=(
                "—", "0.00", "0.00", "0.00", "—", "0", "0.00"))
            fit_rows_to_data(self.month_tree, max_rows=7)
            return
        totals = {key: sum(float(row[key] or 0) for row in rows)
                  for key in ("income", "expense", "profit", "portions")}
        margin = totals["profit"] / totals["income"] * 100 if totals["income"] else 0
        avg = totals["income"] / totals["portions"] if totals["portions"] else 0
        self.month_tree.insert("", "end", values=(
            f"合计 {len(rows)} 月", f"{totals['income']:,.2f}",
            f"{totals['expense']:,.2f}", f"{totals['profit']:,.2f}",
            f"{margin:.1f}%", f"{int(totals['portions']):,}", f"{avg:.2f}"),
            tags=("total",))
        fit_rows_to_data(self.month_tree, max_rows=7)

    def refresh_sales(self) -> None:
        conn = self.ctx.conn
        rows = fin.list_sales(conn, self.sales_start.get().strip(),
                              self.sales_end.get().strip(),
                              keyword=self.sales_keyword.get())
        self.tab_sales.set_rows(
            rows, iid_key="id",
            values=lambda r: (
                r["sale_date"], MEAL.get(str(r["meal_type"]), r["meal_type"]),
                r["dish_name"] or "（餐次合计）", r["category"] or "—",
                int(r["portions"]), f"{float(r['unit_price']):.2f}",
                f"{float(r['amount']):,.2f}", r["channel"], r["operator"],
                r["note"]))
        total = sum(float(r["amount"] or 0) for r in rows)
        portions = sum(int(r["portions"] or 0) for r in rows)
        self.tab_sales.set_summary(
            f"共 {len(rows)} 笔　合计 {total:,.2f} 元　{portions:,} 份")

    def refresh_expenses(self) -> None:
        conn = self.ctx.conn
        cat = "" if self.exp_cat.get() == "全部" else self.exp_cat.get()
        rows = fin.list_expenses(conn, self.exp_start.get().strip(),
                                 self.exp_end.get().strip(), category=cat,
                                 keyword=self.exp_keyword.get())
        self.tab_expenses.set_rows(
            rows, iid_key="id",
            values=lambda r: (
                r["expense_date"], r["category"], f"{float(r['amount']):,.2f}",
                r["payee"] or "—", r["method"], r["source"], r["operator"],
                r["note"]),
            tag=lambda r, i: ("warn",) if r["source"] != "手工" else row_tags(i))
        total = sum(float(r["amount"] or 0) for r in rows)
        by_cat: dict[str, float] = {}
        for row in rows:
            by_cat[row["category"]] = by_cat.get(row["category"], 0.0) + float(row["amount"])
        detail = "　".join(f"{k} {v:,.0f}" for k, v in
                           sorted(by_cat.items(), key=lambda x: -x[1])[:4])
        self.tab_expenses.set_summary(
            f"共 {len(rows)} 笔　合计 {total:,.2f} 元" + (f"　（{detail}）" if detail else ""))

    def refresh_payroll(self) -> None:
        conn = self.ctx.conn
        month = self.month_var.get().strip()
        rows = fin.list_payroll(conn, month)
        total = finance_svc.payroll_totals(rows)
        self.tab_payroll.set_rows(
            rows, iid_key="id",
            values=lambda r: (
                r["month"], r["emp_name"], r["dept"] or "—",
                f"{float(r['base_salary']):,.2f}", f"{float(r['post_allow']):,.2f}",
                f"{float(r['overtime_pay']):,.2f}", f"{float(r['bonus']):,.2f}",
                f"{float(r['attendance_deduct']):,.2f}", f"{float(r['insurance']):,.2f}",
                f"{float(r['other_deduct']):,.2f}", f"{float(r['gross']):,.2f}",
                f"{float(r['net']):,.2f}",
                f"{float(r['work_days']):g}/{float(r['leave_days']):g}/"
                f"{float(r['absent_days']):g}",
                r["status"]),
            tag=lambda r, i: ("ok",) if r["status"] == "已发" else row_tags(i))
        self.tab_payroll.set_summary(
            f"{month}　{len(rows)} 人　应发 {total['gross']:,.2f} 元　"
            f"实发 {total['net']:,.2f} 元　已发 {total['paid']:,.2f} 元　"
            f"待发 {total['pending']:,.2f} 元")

    def refresh_analysis(self) -> None:
        conn = self.ctx.conn
        days = int(self.ana_days.get() or 30)
        stat = analytics.summary(conn, days)
        self.ana_summary.configure(
            text=f"近 {days} 天　销额 {stat['income']:,.2f} 元　"
                 f"{stat['portions']:,} 份　客单价 {stat['avg_price']:.2f} 元　"
                 f"食材成本率 {stat['cost_rate']:.1f}%　利润 {stat['profit']:,.2f} 元　"
                 f"（利润率 {stat['margin']:.1f}%）　动销 "
                 f"{stat['sold_dishes']}/{stat['active_dishes']} 道"
                 f"（{stat['move_rate']:.0f}%）")

        self._wrap_labels = [self.ana_summary]
        wrap = self._wrap_width()
        for child in self.insight_box.winfo_children():
            child.destroy()
        tips = analytics.insights(conn, days)
        if not tips:
            label = ttk.Label(self.insight_box,
                              text="数据还不够，先登记几天营业与支出再看结论",
                              style="Muted.TLabel", wraplength=wrap)
            label.pack(anchor="w")
            self._wrap_labels.append(label)
        for tip in tips:
            line = ttk.Frame(self.insight_box)
            line.pack(fill="x", pady=1)
            color = {"ok": PALETTE["accent"], "warn": PALETTE["warn"],
                     "danger": PALETTE["danger"]}.get(tip["level"], PALETTE["text"])
            ttk.Label(line, text=f"● {tip['title']}", style="Muted.TLabel",
                      foreground=color).pack(side="left")
            body = ttk.Label(line, text=tip["text"], style="Muted.TLabel",
                             wraplength=wrap, justify="left")
            body.pack(side="left", padx=(8, 0))
            self._wrap_labels.append(body)

        clear(self.rank_tree)
        rank = analytics.sales_rank(conn, limit=20)
        for index, row in enumerate(rank):
            tag = "warn" if row["margin"] < 45 else row_tags(index)
            self.rank_tree.insert("", "end", values=(
                row["name"], row["category"], int(row["portions"]),
                f"{row['per_day']:.0f}", f"{float(row['amount']):,.2f}",
                f"{row['gross']:,.2f}", f"{row['margin']:.1f}%"), tags=(tag,))
        if not rank:
            self.rank_tree.insert("", "end", values=(
                "—", "—", 0, "0", "0.00", "0.00", "—"))

        clear(self.advice_tree)
        advice = analytics.restock_advice(conn, 7, days)
        for index, row in enumerate(advice[:20]):
            tag = "danger" if row["days_left"] <= 2 else row_tags(index)
            self.advice_tree.insert("", "end", values=(
                row["name"], row["category"], f"{row['balance']:.2f}",
                f"{row['daily']:.2f} {row['unit']}",
                f"{row['days_left']:.1f} 天", f"{row['suggest_qty']:g} {row['unit']}",
                f"{row['amount']:,.2f}"), tags=(tag,))
        if not advice:
            self.advice_tree.insert("", "end", values=(
                "—", "—", "—", "—", "—", "库存充足，暂不需要补货", "—"))

        clear(self.slow_tree)
        slow = analytics.slow_movers(conn, days, limit=15)
        for row in slow:
            self.slow_tree.insert("", "end", values=(
                row["name"], row["category"], int(row["portions"]),
                row["last_sale"] or "从未卖出", row["tip"]), tags=("warn",))
        if not slow:
            self.slow_tree.insert("", "end", values=(
                "—", "—", 0, "—", "在售菜品都有销量，没有明显滞销"), tags=("ok",))

        clear(self.bought_tree)
        bought = analytics.purchase_stats(conn, limit=20)
        for index, row in enumerate(bought):
            self.bought_tree.insert("", "end", values=(
                row["name"], row["category"], f"{float(row['qty']):,.2f}",
                row["unit"], f"{float(row['amount']):,.2f}", f"{row['share']:.1f}%",
                f"{float(row['last_price']):.2f}"), tags=row_tags(index))
        if not bought:
            self.bought_tree.insert("", "end", values=(
                "—", "—", "0.00", "—", "0.00", "—", "0.00"))

    # ------------------------------------------------------------ 收入动作
    def _dish_options(self) -> list[tuple[int, str]]:
        rows = self.ctx.conn.execute("""
            SELECT id, name, category, sale_price FROM dish
            WHERE is_active = 1 ORDER BY category, name
        """).fetchall()
        return [(int(r["id"]), f"{r['name']}（{r['category']} {float(r['sale_price']):.2f} 元）")
                for r in rows]

    def on_add_sale(self) -> None:
        fields = [
            field("sale_date", "营业日期", DATE, required=True,
                  default=date.today().isoformat()),
            field("meal_type", "餐次", CHOICE, required=True,
                  options=[MEAL[k] for k in ("breakfast", "lunch", "dinner", "snack")],
                  default="午餐"),
            field("dish_id", "菜品", ENTITY, options=self._dish_options(),
                  hint="只想记餐次总额时留空，直接在下面填金额"),
            field("portions", "份数", NUMBER, default="0"),
            field("unit_price", "单价（元）", NUMBER, default=""),
            field("amount", "金额（元）", NUMBER, default=""),
            field("channel", "收款方式", CHOICE, options=list(fin.SALE_CHANNELS),
                  default="刷卡"),
            field("note", "备注", TEXT, default=""),
        ]

        def submit(values):
            back = {"早餐": "breakfast", "午餐": "lunch", "晚餐": "dinner", "加餐": "snack"}
            values["meal_type"] = back.get(values.get("meal_type"), "lunch")
            return finance_svc.record_sale(self.ctx.conn, values, self.ctx.operator)

        done = ask_form(self, "登记营业收入", fields, submit=submit,
                        subtitle="按份数 × 单价自动算金额；只填金额则按金额记账")
        if done:
            self.refresh_all()

    def on_quick_sale(self) -> None:
        rows = self.ctx.conn.execute("""
            SELECT d.id, d.name, d.category, d.sale_price FROM dish d
            WHERE d.is_active = 1
              AND EXISTS (SELECT 1 FROM recipe_item r WHERE r.dish_id = d.id)
            ORDER BY d.category, d.name LIMIT 400
        """).fetchall()
        if not rows:
            messagebox.showinfo("没有可登记菜品", "菜品库里还没有维护配料的在售菜品",
                                parent=self)
            return
        from ui.dialogs.multipick import MultiPickDialog
        picked = MultiPickDialog(
            self, "按菜单批量登记",
            [(int(r["id"]), str(r["name"]), str(r["category"]),
              float(r["sale_price"] or 0)) for r in rows],
            note="按各自售价各记一笔，份数可随后到收入登记里逐条补").show()
        if not picked:
            return

        def submit(vals):
            back = {"早餐": "breakfast", "午餐": "lunch", "晚餐": "dinner", "加餐": "snack"}
            return finance_svc.quick_sale(
                self.ctx.conn, picked, vals["sale_date"],
                back.get(vals["meal_type"], "lunch"), self.ctx.operator)

        result = ask_form(self, "批量登记", [
            field("sale_date", "营业日期", DATE, required=True,
                  default=date.today().isoformat()),
            field("meal_type", "餐次", CHOICE, required=True,
                  options=["早餐", "午餐", "晚餐", "加餐"], default="午餐"),
        ], submit=submit, subtitle=f"已选 {len(picked)} 道菜，将各记一笔营业额")
        if result:
            msg = f"已登记 {result['done']} 道菜品的营业额"
            if result["skipped"]:
                msg += f"；跳过 {len(result['skipped'])} 个没有配料表的菜品"
            messagebox.showinfo("完成", msg, parent=self)
            self.refresh_all()

    def on_del_sale(self) -> None:
        row = self.tab_sales.selected_or_warn("收入记录", parent=self)
        if row is None:
            return
        if not messagebox.askyesno(
                "确认删除", f"删除 {row['sale_date']} {row['dish_name'] or '餐次合计'} "
                            f"{float(row['amount']):,.2f} 元的记录？", parent=self):
            return
        try:
            finance_svc.delete_sale(self.ctx.conn, int(row["id"]), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("删除失败", str(exc), parent=self)
            return
        self.refresh_all()

    # ------------------------------------------------------------ 支出动作
    def on_add_expense(self) -> None:
        fields = [
            field("expense_date", "支出日期", DATE, required=True,
                  default=date.today().isoformat()),
            field("category", "支出类别", CHOICE, required=True,
                  options=list(fin.EXPENSE_CATEGORIES), default="食材采购"),
            field("amount", "金额（元）", NUMBER, required=True),
            field("payee", "收款方", TEXT),
            field("method", "支付方式", CHOICE, options=list(fin.PAY_METHODS),
                  default="转账"),
            field("note", "备注", MULTILINE),
        ]
        done = ask_form(self, "登记支出", fields,
                        submit=lambda values: finance_svc.record_expense(
                            self.ctx.conn, values, self.ctx.operator),
                        subtitle="采购收货与工资发放会自动记账，这里只登记水电、维修、"
                                 "临时采购等手工支出")
        if done:
            self.refresh_all()

    def on_del_expense(self) -> None:
        row = self.tab_expenses.selected_or_warn("支出记录", parent=self)
        if row is None:
            return
        if not messagebox.askyesno(
                "确认删除", f"删除 {row['expense_date']} {row['category']} "
                            f"{float(row['amount']):,.2f} 元的记录？", parent=self):
            return
        try:
            finance_svc.delete_expense(self.ctx.conn, int(row["id"]), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("删除失败", str(exc), parent=self)
            return
        self.refresh_all()

    def on_backfill(self) -> None:
        try:
            res = finance_svc.backfill_purchase_expense(self.ctx.conn, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("补记失败", str(exc), parent=self)
            return
        if res["count"]:
            messagebox.showinfo(
                "补记完成",
                f"补记 {res['count']} 张收货单，合计 {res['amount']:,.2f} 元", parent=self)
        else:
            messagebox.showinfo("无需补记", "所有收货单都已经生成支出记录", parent=self)
        self.refresh_overview()

    # ------------------------------------------------------------ 工资动作
    def on_gen_payroll(self) -> None:
        month = self.month_var.get().strip()
        values = ask_form(self, "生成工资表", [
            field("month", "月份", TEXT, required=True, default=month,
                  hint="格式 YYYY-MM"),
            field("std_days", "标准出勤天数", NUMBER, default="",
                  hint="留空按当月工作日算；没录考勤的人视作全勤不扣"),
            field("overwrite", "覆盖待发工资单", "flag", default=1,
                  hint="已发放的不会被覆盖"),
        ], submit=lambda vals: finance_svc.generate_payroll(
            self.ctx.conn, vals["month"],
            self.ctx.operator,
            std_days=float(vals["std_days"]) if str(vals["std_days"]).strip() else None,
            overwrite=bool(int(vals.get("overwrite") or 0))))
        if values is None:
            return
        self.month_var.set(values["month"])
        msg = (f"{values['month']} 生成 {values['made']} 人，"
               f"实发合计 {values['total_net']:,.2f} 元")
        if values["kept"]:
            msg += f"；{values['kept']} 人已有工资单（未覆盖）"
        if values["skipped"]:
            msg += f"；{len(values['skipped'])} 人未设薪资，已跳过"
        messagebox.showinfo("工资表已生成", msg, parent=self)
        self.refresh_all()

    def on_edit_payroll(self) -> None:
        row = self.tab_payroll.selected_or_warn("工资单", parent=self)
        if row is None:
            return
        done = ask_form(self, f"调整 {row['emp_name']} 的工资", [
            field("overtime_pay", "加班费（元）", NUMBER,
                  default=f"{float(row['overtime_pay']):.2f}"),
            field("bonus", "奖金（元）", NUMBER, default=f"{float(row['bonus']):.2f}"),
            field("other_deduct", "其他扣款（元）", NUMBER,
                  default=f"{float(row['other_deduct']):.2f}"),
            field("note", "备注", TEXT, default=row["note"]),
        ], submit=lambda vals: finance_svc.update_payroll(
            self.ctx.conn, int(row["id"]), vals, self.ctx.operator),
            subtitle=f"基本工资 {float(row['base_salary']):,.2f} 元、"
                     f"津贴 {float(row['post_allow']):,.2f} 元、"
                     f"考勤扣款 {float(row['attendance_deduct']):,.2f} 元"
                     "（这几项在员工档案里维护）")
        if done is not None:
            self.refresh_payroll()

    def on_pay_one(self) -> None:
        row = self.tab_payroll.selected_or_warn("工资单", parent=self)
        if row is None:
            return
        if not messagebox.askyesno(
                "确认发放",
                f"发放 {row['emp_name']} {row['month']} 工资 "
                f"{float(row['net']):,.2f} 元？将自动记一笔「人工工资」支出。",
                parent=self):
            return
        try:
            res = finance_svc.pay_payroll(self.ctx.conn, int(row["id"]),
                                          self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("发放失败", str(exc), parent=self)
            return
        messagebox.showinfo("已发放",
                            f"实发 {res['amount']:,.2f} 元，已记入 {res['pay_date']} 支出",
                            parent=self)
        self.refresh_all()

    def on_pay_month(self) -> None:
        month = self.month_var.get().strip()
        if not messagebox.askyesno(
                "确认整月发放", f"发放 {month} 所有「待发」工资？"
                                f"已发放的会自动跳过。", parent=self):
            return
        try:
            res = finance_svc.pay_month(self.ctx.conn, month, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("发放失败", str(exc), parent=self)
            return
        messagebox.showinfo("已发放",
                            f"{res['paid']} 人，合计 {res['amount']:,.2f} 元", parent=self)
        self.refresh_all()

    def on_revoke_payroll(self) -> None:
        row = self.tab_payroll.selected_or_warn("工资单", parent=self)
        if row is None:
            return
        if not messagebox.askyesno(
                "确认撤销", f"撤销 {row['emp_name']} {row['month']} 的发放，"
                            f"并删除对应的工资支出？", parent=self):
            return
        try:
            finance_svc.revoke_payroll(self.ctx.conn, int(row["id"]), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("撤销失败", str(exc), parent=self)
            return
        self.refresh_all()

    # ------------------------------------------------------------ 汇总刷新
    def refresh_all(self) -> None:
        self.refresh_metrics()
        self.refresh_sales()
        self.refresh_expenses()
        self.refresh_payroll()
        self.refresh_overview()
