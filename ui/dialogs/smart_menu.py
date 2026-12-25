"""智能配餐窗：给参数 → 出窗口草案 → 看一眼 → 落库。

食堂正餐的做法是「多个窗口摆菜、学生自己挑」，不是一人一份套餐：
主食、大荤、小炒、素菜、汤粥、凉菜各一个档口，每档摆三五样，
每样只备几十份 —— 菜多、量少，卖完为止，剩菜自然少。
所以这里按窗口出方案，档口名会写进菜单备注，厨房照着备料。

依旧「先预览再应用」：算法只给建议，排不排、改不改由人决定。
"""
from __future__ import annotations

import tkinter as tk
from datetime import date, timedelta
from tkinter import messagebox, ttk

from core.errors import ServiceError
from core.services import smart
from ui.theme import FONT, PALETTE, SIZE_BODY
from ui.widgets import autosize, button, clear, table

MEALS = (("breakfast", "早餐"), ("lunch", "午餐"), ("dinner", "晚餐"))

COLS = (("date", "供餐日期", 100, "center"), ("weekday", "星期", 56, "center"),
        ("meal", "餐次", 58, "center"), ("window", "窗口", 96, "w"),
        ("dish", "菜品", 190, "w"), ("portions", "备餐份数", 84, "e"),
        ("cost", "单份成本", 84, "e"), ("price", "售价", 70, "e"),
        ("heat", "人气", 60, "e"))

WINDOW_HINT = ("　".join(f"{w['window']}" for w in smart.WINDOW_TEMPLATE["lunch"]))


class SmartMenuDialog(tk.Toplevel):
    def __init__(self, parent, ctx, on_done=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.on_done = on_done
        self.plan: dict | None = None

        self.title("智能配餐 · 窗口自选")
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)
        self.geometry("1060x720")
        self.minsize(940, 600)

        wrap = ttk.Frame(self, padding=(22, 16, 22, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="智能配餐 · 多窗口自选",
                  style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="按食堂真实卖法排菜：每个窗口摆几样、学生自己挑，"
                            "菜多量少；份数按「就餐人数 × 窗口参与率 ÷ 菜数」拆分，"
                            "库存、临期、成本、人气一起算分。",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 10))

        form = ttk.Frame(wrap)
        form.pack(fill="x")
        self.start = tk.StringVar(value=(date.today() + timedelta(days=1)).isoformat())
        self.days = tk.StringVar(value="3")
        self.diners = tk.StringVar(value=str(smart.DEFAULT_PORTIONS["lunch"]))
        self.cap = tk.StringVar(value="")
        self.meal_vars = {code: tk.BooleanVar(value=code != "breakfast")
                          for code, _ in MEALS}

        ttk.Label(form, text="起始日期", style="Muted.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 6))
        ttk.Entry(form, textvariable=self.start, width=13,
                  font=(FONT, SIZE_BODY)).grid(row=0, column=1, padx=(0, 16))

        ttk.Label(form, text="配餐天数", style="Muted.TLabel").grid(
            row=0, column=2, sticky="w", padx=(0, 6))
        ttk.Spinbox(form, from_=1, to=14, textvariable=self.days, width=5,
                    font=(FONT, SIZE_BODY)).grid(row=0, column=3, padx=(0, 16))

        ttk.Label(form, text="就餐人数", style="Muted.TLabel").grid(
            row=0, column=4, sticky="w", padx=(0, 6))
        ttk.Entry(form, textvariable=self.diners, width=8,
                  font=(FONT, SIZE_BODY)).grid(row=0, column=5)
        ttk.Label(form, text="人（按午餐人数填，晚餐自动按窗口参与率折算）",
                  style="Muted.TLabel").grid(row=0, column=6, sticky="w", padx=(6, 0))

        form2 = ttk.Frame(wrap)
        form2.pack(fill="x", pady=(8, 0))
        ttk.Label(form2, text="餐次", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        for code, label in MEALS:
            ttk.Checkbutton(form2, text=label, variable=self.meal_vars[code],
                            style="TCheckbutton").pack(side="left", padx=(0, 12))
        ttk.Label(form2, text="单份成本上限", style="Muted.TLabel").pack(
            side="left", padx=(14, 6))
        ttk.Entry(form2, textvariable=self.cap, width=8,
                  font=(FONT, SIZE_BODY)).pack(side="left")
        ttk.Label(form2, text="元（留空不限）", style="Muted.TLabel").pack(
            side="left", padx=(4, 0))

        ttk.Label(wrap, text=f"窗口设置：{WINDOW_HINT}",
                  style="Muted.TLabel").pack(anchor="w", pady=(8, 0))

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(12, 6))
        button(bar, "生成方案", self.on_generate, accent=True)
        button(bar, "写入菜单", self.on_apply)
        button(bar, "关闭", self.destroy)

        self.summary = ttk.Label(wrap, text="尚未生成方案", style="Muted.TLabel")
        self.summary.pack(anchor="w", pady=(0, 4))
        self.summary2 = ttk.Label(wrap, text="", style="Muted.TLabel")
        self.summary2.pack(anchor="w", pady=(0, 6))

        wrap2, self.tree = table(wrap, COLS, height=15, selectmode="browse")
        wrap2.pack(fill="both", expand=True)

    # ---------------------------------------------------------- 动作
    def _meals(self) -> tuple[str, ...]:
        return tuple(code for code, _ in MEALS if self.meal_vars[code].get())

    def on_generate(self) -> None:
        cap = None
        raw = self.cap.get().strip()
        if raw:
            try:
                cap = float(raw)
            except ValueError:
                messagebox.showwarning("成本上限无效", "单份成本上限请填数字，或留空不限",
                                       parent=self)
                return
            if cap <= 0:
                messagebox.showwarning("成本上限无效", "成本上限要大于 0", parent=self)
                return
        try:
            days = int(self.days.get())
        except ValueError:
            messagebox.showwarning("天数无效", "天数请填 1 ~ 14 的整数", parent=self)
            return
        try:
            diners = int(self.diners.get())
        except ValueError:
            messagebox.showwarning("人数无效", "就餐人数请填整数", parent=self)
            return
        try:
            self.plan = smart.suggest_canteen_menu(
                self.ctx.conn, start=self.start.get().strip() or None, days=days,
                meals=self._meals(), diners=diners, target_cost=cap)
        except (ServiceError, ValueError) as exc:
            messagebox.showerror("无法生成", str(exc), parent=self)
            return
        self._draw()

    def _draw(self) -> None:
        clear(self.tree)
        if not self.plan:
            return
        drawn = []
        for day in self.plan["days"]:
            for meal in day["meals"]:
                for window in meal["windows"]:
                    for item in window["items"]:
                        cells = [day["date"], day["weekday"], meal["label"],
                                 window["window"], item["name"], item["portions"],
                                 f"{item['cost']:.2f}", f"{item['price']:.2f}",
                                 f"{item['heat']:.2f}" if item["heat"] else "—"]
                        drawn.append(cells)
                        self.tree.insert("", "end", values=cells)
        autosize(self.tree, COLS, drawn)

        s = self.plan["summary"]
        self.summary.configure(
            text=f"{len(self.plan['days'])} 天 · {s['meal_count']} 餐 · "
                 f"{s['window_count']} 个档口 · {s['dish_count']} 道菜 · "
                 f"合计 {s['servings']:,} 份 · 人均材料成本 "
                 f"{s['avg_cost_per_diner']:.2f} 元 · 人均 "
                 f"{s['avg_dishes_per_diner']:.2f} 道")
        mix = " · ".join(f"{k} {v} 道" for k, v in s["by_category"].items())
        self.summary2.configure(
            text=f"结构：{mix}　·　排完后见底的食材 {s['shortage_count']} 种，"
                 f"可在「采购与供应商」里一键补货")

    def on_apply(self) -> None:
        if not self.plan:
            messagebox.showinfo("还没有方案", "请先点「生成方案」", parent=self)
            return
        try:
            result = smart.apply_menu_plan(self.ctx.conn, self.plan, self.ctx.operator)
        except ServiceError as exc:
            messagebox.showerror("写入失败", str(exc), parent=self)
            return
        created, skipped = result["created"], result["skipped"]
        if skipped:
            messagebox.showwarning(
                "部分未写入",
                f"已写入 {len(created)} 张菜单。\n"
                f"以下 {len(skipped)} 张已存在同日期同餐次，未覆盖：\n  "
                + "\n  ".join(skipped[:8]) + ("\n  ……" if len(skipped) > 8 else ""),
                parent=self)
        else:
            messagebox.showinfo("已写入", f"共写入 {len(created)} 张菜单，"
                                        "档口名已写进菜品备注。", parent=self)
        if self.on_done:
            self.on_done()
        self.destroy()
