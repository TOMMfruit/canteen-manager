"""库存动作对话框：入库 / 出库 / 报损 / 盘点，四种模式共用一套表单骨架。

窗口构建做了失败保护：任何一个字段建错，窗口立刻销毁并弹出错误说明，
不会把"半截窗口"留在屏幕上（这是之前新增食材只显示一行说明的原因）。
"""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk

from core import repo
from core.errors import ServiceError
from core.services import inventory
from ui.theme import FONT, PALETTE

TITLES = {"in": "入库", "out": "领用出库", "waste": "报损", "stocktake": "盘点"}

HINTS = {
    "in": "入库将同时生成批次与一条 in 流水，结束自动按保质期推算到期日。",
    "out": "出库按到期日先到期先出（FEFO）自动拆分批次，过期批次不计入。",
    "waste": "报损只从指定批次扣减，必须填写原因。",
    "stocktake": "录入实盘数，系统按「实盘 − 账面」生成盘点差异流水。",
}

CATEGORIES = ["蔬菜", "肉类", "水产", "蛋奶", "米面粮油", "调料", "豆制品", "干货", "其他"]
UNITS = ["kg", "g", "个", "袋", "瓶", "盒"]


class _BaseDialog(tk.Toplevel):
    """通用弹窗骨架：标题区 + 表单区 + 按钮区。子类只需实现 build()。"""

    def __init__(self, master, ctx, title: str, subtitle: str) -> None:
        super().__init__(master)
        self.ctx = ctx
        self.vars: dict[str, tk.StringVar] = {}
        self._row = 0
        self._built = False

        self.title(title)
        self.resizable(False, False)
        self.configure(bg=PALETTE["bg"])
        try:
            self.transient(master.winfo_toplevel())
        except Exception:
            pass

        wrap = ttk.Frame(self, padding=(24, 18, 24, 16))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=title, style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text=subtitle, style="Muted.TLabel").pack(anchor="w", pady=(5, 14))
        self.body = ttk.Frame(wrap)
        self.body.pack(fill="x")
        self.footer = ttk.Frame(wrap)
        self.footer.pack(fill="x", pady=(18, 0))

        try:
            self.build()
        except Exception as exc:      # 建窗失败：销毁残窗 + 明确报错，不再静默半成品
            self.destroy()
            messagebox.showerror("窗口打开失败",
                                 f"{type(exc).__name__}: {exc}",
                                 parent=master.winfo_toplevel())
            raise
        self._built = True
        self.finish()
        self.update_idletasks()
        self._center()

    # ------------------------------------------------------------ 子类实现
    def build(self) -> None:
        raise NotImplementedError

    # ------------------------------------------------------------ 零件
    def v(self, key: str, default: str = "") -> tk.StringVar:
        var = tk.StringVar(value=default)
        self.vars[key] = var
        return var

    def field(self, label: str, var, width: int = 22, hint: str = "") -> ttk.Entry:
        ttk.Label(self.body, text=label).grid(row=self._row, column=0, sticky="e",
                                              padx=(0, 10), pady=6)
        entry = ttk.Entry(self.body, textvariable=var, width=width,
                          font=(FONT, 11))
        entry.grid(row=self._row, column=1, sticky="w", pady=6)
        if hint:
            ttk.Label(self.body, text=hint, style="Muted.TLabel").grid(
                row=self._row, column=2, sticky="w", padx=(10, 0))
        self._row += 1
        return entry

    def widget(self, label: str, w, hint: str = "") -> None:
        ttk.Label(self.body, text=label).grid(row=self._row, column=0, sticky="e",
                                              padx=(0, 10), pady=6)
        w.grid(row=self._row, column=1, sticky="w", pady=6)
        if hint:
            ttk.Label(self.body, text=hint, style="Muted.TLabel").grid(
                row=self._row, column=2, sticky="w", padx=(10, 0))
        self._row += 1

    def combo(self, label: str, var, values, width: int = 20,
              editable: bool = False, hint: str = "") -> ttk.Combobox:
        box = ttk.Combobox(self.body, textvariable=var, values=values, width=width,
                           state="normal" if editable else "readonly",
                           font=(FONT, 11))
        self.widget(label, box, hint)
        return box

    def button(self, text: str, cmd, accent: bool = False) -> ttk.Button:
        style = "Accent.TButton" if accent else "TButton"
        btn = ttk.Button(self.footer, text=text, command=cmd, style=style)
        btn.pack(side="right", padx=(8, 0))
        return btn

    def finish(self) -> None:
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _center(self) -> None:
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        x = (self.winfo_screenwidth() - w) // 2
        y = max((self.winfo_screenheight() - h) // 3, 20)
        self.geometry(f"+{x}+{y}")


class StockDialog(_BaseDialog):
    def __init__(self, master, ctx, ingredient, mode: str, on_done=None) -> None:
        self.ing = ingredient
        self.mode = mode
        self.on_done = on_done
        self.batch_map: dict[str, int] = {}
        self.preview: ttk.Label | None = None
        self.diff_label: ttk.Label | None = None
        super().__init__(master, ctx, f"{TITLES[mode]} · {ingredient['name']}",
                         HINTS[mode])

    def build(self) -> None:
        if self.mode == "in":
            self._build_in()
        elif self.mode == "out":
            self._build_out()
        elif self.mode == "waste":
            self._build_waste()
        else:
            self._build_stocktake()
        self.button("取消", self.destroy)
        self.button("确认", self.submit, accent=True)

    # ------------------------------------------------------------ 各模式
    def _build_in(self) -> None:
        unit = self.ing["unit"]
        self.field(f"入库数量（{unit}）", self.v("qty"))
        self.field("采购单价（元）", self.v("price", f"{self.ing['current_price']:.2f}"))
        self.field("供应商", self.v("supplier", "本地供应商"))
        self.field("生产日期", self.v("production_date", date.today().isoformat()),
                   hint="YYYY-MM-DD")
        self.field("到期日", self.v("expire_date"),
                   hint=f"留空则按 {self.ing['shelf_life_days']} 天保质期推算")

        # 事前提示：已有批次（含临期）会让管理员明确知道新旧货如何区分
        batches = repo.list_batches(self.ctx.conn, int(self.ing["id"]))
        active = [b for b in batches if float(b["remaining"]) > 0]
        if active:
            expiring = inventory.expiring_batches(self.ctx.conn, int(self.ing["id"]))
            text = (f"现有 {len(active)} 个在用批次；本次入库将生成独立新批次，"
                    f"出库仍按到期日先扣旧的")
            if expiring:
                text += f"\n注意：其中 {len(expiring)} 个已临期/过期，建议优先使用或报损"
            ttk.Label(self.body, text=text, justify="left",
                      style="Muted.TLabel",
                      foreground=PALETTE["warn"] if expiring else PALETTE["accent"]
                      ).grid(row=self._row, column=0, columnspan=3,
                             sticky="w", pady=(12, 0))
            self._row += 1

    def _build_out(self) -> None:
        unit = self.ing["unit"]
        book = repo.balance(self.ctx.conn, int(self.ing["id"]))
        ttk.Label(self.body, text=f"当前结存 {book:.2f} {unit}",
                  style="H2.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        self._row = 1
        qty_var = self.v("qty")
        self.field(f"出库数量（{unit}）", qty_var)
        names = repo.department_names(self.ctx.conn) or ["后厨一班"]
        self.combo("领用部门", self.v("dept", names[0]), names, width=20,
                   hint="在「部门管理」里维护")
        self.preview = ttk.Label(self.body, text="", style="Muted.TLabel",
                                 foreground=PALETTE["accent"],
                                 font=(FONT, 9), justify="left")
        self.preview.grid(row=self._row, column=0, columnspan=3, sticky="w", pady=(8, 0))
        qty_var.trace_add("write", lambda *_: self._update_preview())

    def _update_preview(self) -> None:
        raw = self.vars["qty"].get().strip()
        if not raw or self.preview is None:
            if self.preview is not None:
                self.preview.configure(text="")
            return
        try:
            plan = inventory.plan_issue(self.ctx.conn, int(self.ing["id"]), raw)
        except ServiceError as exc:
            self.preview.configure(text=f"⚠ {exc}", foreground=PALETTE["danger"])
            return
        if not plan:
            self.preview.configure(text="⚠ 无可用批次", foreground=PALETTE["danger"])
            return
        detail = "、".join(f"{no} 扣 {qty:g}" for no, qty in plan)
        self.preview.configure(text=f"FEFO 预演：{detail}", foreground=PALETTE["accent"])

    def _build_waste(self) -> None:
        batches = [b for b in repo.list_batches(self.ctx.conn, int(self.ing["id"]))
                   if float(b["remaining"]) > 0]
        labels = []
        for b in batches:
            label = f"{b['batch_no']}（余 {b['remaining']:g}）"
            self.batch_map[label] = int(b["id"])
            labels.append(label)
        self.combo("选择批次", self.v("batch", labels[0] if labels else ""), labels,
                   width=26, hint="只能从未过期的批次里选" if not labels else "")
        self.field(f"报损数量（{self.ing['unit']}）", self.v("qty"))
        self.field("报损原因", self.v("reason"), hint="必填，例如「冷链断供变质」")

    def _build_stocktake(self) -> None:
        book = repo.balance(self.ctx.conn, int(self.ing["id"]))
        ttk.Label(self.body, text=f"账面结存 {book:.2f} {self.ing['unit']}",
                  style="H2.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        self._row = 1
        var = self.v("actual", f"{book:.2f}")
        self.field(f"实盘数（{self.ing['unit']}）", var)
        self.field("差异原因", self.v("reason"), hint="有差异必填")
        self.diff_label = ttk.Label(self.body, text="", style="Muted.TLabel",
                                    font=(FONT, 9))
        self.diff_label.grid(row=self._row, column=0, columnspan=3,
                             sticky="w", pady=(8, 0))
        var.trace_add("write", lambda *_: self._update_diff(book))

    def _update_diff(self, book: float) -> None:
        if self.diff_label is None:
            return
        try:
            actual = float(self.vars["actual"].get())
        except ValueError:
            self.diff_label.configure(text="", foreground=PALETTE["muted"])
            return
        diff = round(actual - book, 3)
        if abs(diff) < 1e-9:
            self.diff_label.configure(text="账实相符，无需调整", foreground=PALETTE["ok"])
        else:
            word = "盘盈" if diff > 0 else "盘亏"
            color = PALETTE["ok"] if diff > 0 else PALETTE["danger"]
            self.diff_label.configure(text=f"{word} {abs(diff):.3f} {self.ing['unit']}",
                                      foreground=color)

    # ------------------------------------------------------------ 提交
    def submit(self) -> None:
        conn, iid = self.ctx.conn, int(self.ing["id"])
        op = self.ctx.operator
        try:
            if self.mode == "in":
                res = inventory.stock_in(
                    conn, iid, self.vars["qty"].get(),
                    unit_price=self.vars["price"].get(),
                    supplier=self.vars["supplier"].get(),
                    production_date=self.vars["production_date"].get(),
                    expire_date=self.vars["expire_date"].get(),
                    operator=op)
                msg = (f"入库成功\n批次 {res['batch_no']}  到期 "
                       f"{res['expire_date'] or '不限'}\n当前结存 {res['balance']:.2f}")
            elif self.mode == "out":
                res = inventory.stock_out(conn, iid, self.vars["qty"].get(),
                                          operator=op,
                                          department=self.vars["dept"].get())
                detail = "、".join(f"{n} 扣 {q:g}" for n, q in res["plan"])
                msg = f"出库成功\n{detail}\n当前结存 {res['balance']:.2f}"
            elif self.mode == "waste":
                batch_id = self.batch_map.get(self.vars["batch"].get())
                if batch_id is None:
                    raise ServiceError("请选择要报损的批次")
                res = inventory.waste(conn, iid, batch_id, self.vars["qty"].get(),
                                      self.vars["reason"].get(), operator=op)
                msg = f"报损成功\n当前结存 {res['balance']:.2f}"
            else:
                res = inventory.stocktake(conn, iid, self.vars["actual"].get(),
                                          self.vars["reason"].get(), operator=op)
                if not res["plan"]:
                    msg = "账实相符，未产生调整流水"
                else:
                    detail = "、".join(f"{n} {q:+g}" for n, q in res["plan"])
                    msg = (f"盘点完成，差异 {res['diff']:+.3f}\n{detail}\n"
                           f"当前结存 {res['balance']:.2f}")
        except ServiceError as exc:
            messagebox.showerror("操作未完成", str(exc), parent=self)
            return
        except Exception as exc:
            messagebox.showerror("系统错误", str(exc), parent=self)
            return

        messagebox.showinfo("完成", msg, parent=self)
        if self.on_done:
            self.on_done()
        self.destroy()


class NewIngredientDialog(_BaseDialog):
    def __init__(self, master, ctx, on_done=None) -> None:
        self.on_done = on_done
        super().__init__(master, ctx, "新增食材", "只需维护主数据，库存数量由流水决定")

    def build(self) -> None:
        self.field("食材名称", self.v("name"))
        self.combo("分类", self.v("category", "蔬菜"), CATEGORIES,
                   hint="可直接输入自定义分类")
        self.combo("计量单位", self.v("unit", "kg"), UNITS, width=12)
        self.field("规格", self.v("spec", ""), width=24,
                   hint="如「25kg 袋装」，采购下单与验收按这个口径对")
        self.field("过敏原", self.v("allergen", ""), width=24,
                   hint="多个用逗号分隔，如「蛋,大豆」；留空由档案补全自动判断")
        self.field("安全库存", self.v("safety", "10"), width=14,
                   hint="低于该值进入预警")
        self.field("参考单价（元）", self.v("price", "0.00"), width=14,
                   hint="成本核算与入库默认价")
        self.field("保质期（天）", self.v("shelf", "15"), width=14,
                   hint="入库时自动推算到期日")
        self.button("取消", self.destroy)
        self.button("保存并入库", self.submit, accent=True)

    def submit(self) -> None:
        name = self.vars["name"].get().strip()
        if not name:
            messagebox.showerror("无法保存", "食材名称不能为空", parent=self)
            return
        if repo.find_ingredient_by_name(self.ctx.conn, name):
            messagebox.showerror("无法保存", f"食材「{name}」已存在", parent=self)
            return
        try:
            safety = float(self.vars["safety"].get() or 0)
            price = float(self.vars["price"].get() or 0)
            shelf = int(float(self.vars["shelf"].get() or 0))
        except ValueError:
            messagebox.showerror("无法保存", "安全库存 / 单价 / 保质期必须是数字",
                                 parent=self)
            return
        if safety < 0 or price < 0 or shelf < 0:
            messagebox.showerror("无法保存", "安全库存 / 单价 / 保质期不能为负",
                                 parent=self)
            return

        allergen = self.vars["allergen"].get().strip().replace(" ", "")
        with self.ctx.conn:
            repo.insert_ingredient(
                self.ctx.conn, name=name,
                category=self.vars["category"].get().strip() or "其他",
                unit=self.vars["unit"].get().strip() or "kg",
                safety_stock=safety, current_price=price,
                shelf_life_days=shelf, is_allergen=1 if allergen else 0,
                is_custom=1,
                spec=self.vars["spec"].get().strip(),
                allergen_tags=allergen)
        row = repo.find_ingredient_by_name(self.ctx.conn, name)
        if self.on_done:
            self.on_done()

        master = self.master
        self.destroy()
        messagebox.showinfo(
            "已创建",
            f"食材「{name}」已建档。\n接下来录入首批入库——库存数量只能由入库流水产生。",
            parent=master)
        if row is not None:
            StockDialog(master, self.ctx, row, "in", on_done=self.on_done)
