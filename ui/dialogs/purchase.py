"""采购相关弹窗：供应商档案、采购申请、采购订单、收货入库、退货。

流程按需求文档串起来：
    申请（可审批）→ 订单 → 收货（索证索票 + 验收）→ 自动生成批次入库 → 退货
每一步都调用服务层，界面不写业务判断。
"""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk

from core.data import basis, supply as supply_data
from core.services import supply as supply_service
from ui.dialogs.form import (CHOICE, DATE, ENTITY, MULTILINE, NUMBER, TEXT,
                             ask_form, field)
from ui.dialogs.lines import LinesDialog
from ui.theme import PALETTE
from ui.widgets import clear, table


# ---------------------------------------------------------------- 供应商
def supplier_dialog(parent, ctx, row: dict | None = None):
    fields = [
        field("name", "供应商名称", TEXT, required=True, width=32),
        field("category", "供货类别", CHOICE, width=32,
              options=["综合", "蔬菜", "肉类", "水产", "蛋奶", "米面粮油",
                       "调料", "豆制品", "干货", "冷冻食品"]),
        field("contact", "联系人", TEXT, width=32),
        field("phone", "联系电话", TEXT, width=32, hint="手机或座机，可留空"),
        field("credit_code", "统一社会信用代码", TEXT, width=32),
        field("address", "地址", TEXT, width=32),
        field("contract_no", "合同号", TEXT, width=32),
        field("contract_start", "合同开始", DATE, width=32),
        field("contract_end", "合同到期", DATE, width=32),
        field("rating", "评级", CHOICE,
              options=["优秀", "合格", "观察", "淘汰"]),
        field("note", "备注", MULTILINE, width=32),
    ]
    initial = dict(row) if row else {"rating": "合格", "category": "综合"}
    return ask_form(parent, "供应商档案" if row else "新增供应商", fields,
                    initial=initial, width=500,
                    submit=lambda v: supply_service.save_supplier(
                        ctx.conn, v, ctx.operator, row["id"] if row else None),
                    subtitle="食品经营许可证等资质在「供应商资质」里单独登记，"
                             "到期前 30 天自动预警")


# ---------------------------------------------------------------- 申请
REQUEST_FIELDS = [
    field("req_date", "申请日期", DATE, required=True, width=28),
    field("dept", "申请部门", TEXT, width=28, hint="例如：后厨一班 / 库房"),
    field("requester", "申请人", TEXT, width=28),
    field("need_date", "需求日期", DATE, width=28, hint="希望到货的日期"),
    field("reason", "申请理由", MULTILINE, width=28),
]


def request_dialog(parent, ctx) -> int | None:
    head = ask_form(parent, "新建采购申请", REQUEST_FIELDS,
                    initial={"req_date": date.today().isoformat(),
                             "requester": ctx.operator},
                    subtitle="先填单据头，再添加需要采购的食材",
                    width=430)
    if not head:
        return None
    lines = LinesDialog(parent, ctx, "采购申请明细",
                        subtitle=f"{head['req_date']} · {head.get('dept') or '未填部门'}"
                                 "　填好数量后点「确定」提交审批").show()
    if not lines:
        return None
    try:
        return supply_service.create_request(ctx.conn, head, lines,
                                            ctx.operator, submit=True)
    except Exception as exc:
        messagebox.showerror("提交失败", str(exc), parent=parent)
        return None


# ---------------------------------------------------------------- 订单
def order_dialog(parent, ctx, request: dict | None = None) -> int | None:
    suppliers = supply_data.supplier_options(ctx.conn)
    if not suppliers:
        messagebox.showinfo("没有供应商", "请先建立供应商档案再下单", parent=parent)
        return None
    fields = [
        field("supplier_id", "供应商", ENTITY, options=suppliers, required=True,
              width=30),
        field("order_date", "下单日期", DATE, required=True, width=30),
        field("expect_date", "预计到货", DATE, width=30),
        field("buyer", "采购员", TEXT, width=30),
        field("note", "备注", MULTILINE, width=30),
    ]
    head = ask_form(parent, "新建采购订单", fields,
                    initial={"order_date": date.today().isoformat(),
                             "buyer": ctx.operator,
                             "note": f"由申请 {request['req_no']} 生成"
                                     if request else ""},
                    subtitle="订单按供应商分别下单；收货时会校验索证索票",
                    width=440)
    if not head:
        return None

    preset = []
    if request:
        preset = [{"ingredient_id": int(i["ingredient_id"]), "qty": float(i["qty"]),
                   "unit_price": float(i["unit_price"]), "note": i["note"]}
                  for i in supply_data.request_items(ctx.conn, int(request["id"]))]
    lines = LinesDialog(parent, ctx, "采购订单明细",
                        subtitle="单价默认取食材参考价，可改成约定价，"
                                 "确定后即生成订单", lines=preset).show()
    if not lines:
        return None
    try:
        if request:
            return supply_service.create_order(
                ctx.conn, {**head, "request_id": request["id"]}, lines, ctx.operator)
        return supply_service.create_order(ctx.conn, head, lines, ctx.operator)
    except Exception as exc:
        messagebox.showerror("下单失败", str(exc), parent=parent)
        return None


# ---------------------------------------------------------------- 收货
class ReceiveDialog(tk.Toplevel):
    """收货入库：逐行填实收数量与批次日期，验收合格才能入库。"""

    def __init__(self, parent, ctx, order: dict) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.order = order
        self.result = None
        self.title(f"收货入库 · {order['po_no']}")
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)
        self._rows: list[dict] = []

        wrap = ttk.Frame(self, padding=(22, 16, 22, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=f"收货入库 · {order['po_no']}",
                  style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text=f"供应商 {order['supplier_name']}　·　"
                             f"下单 {order['order_date']}　·　"
                             f"状态 {order['status']}",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 0))

        head = ttk.Frame(wrap)
        head.pack(fill="x", pady=(12, 10))
        self.vars: dict[str, tk.Variable] = {
            "receive_date": tk.StringVar(value=date.today().isoformat()),
            "receiver": tk.StringVar(value=ctx.operator),
            "inspector": tk.StringVar(value=""),
            "bill_no": tk.StringVar(),
            "note": tk.StringVar(),
            "cert_ok": tk.IntVar(value=1),
        }
        warehouses = basis.list_warehouses(ctx.conn, active_only=True)
        names = [w["name"] for w in warehouses]
        self.warehouse = tk.StringVar(value=names[0] if names else "主仓")
        labels = [("receive_date", "收货日期", 12), ("receiver", "收货人", 10),
                  ("inspector", "验收人", 10), ("bill_no", "票据号", 14)]
        for index, (key, label, width) in enumerate(labels):
            box = ttk.Frame(head)
            box.grid(row=0, column=index, sticky="w", padx=(0, 14))
            ttk.Label(box, text=label, style="Muted.TLabel").pack(anchor="w")
            ttk.Entry(box, textvariable=self.vars[key], width=width).pack(anchor="w")
        box = ttk.Frame(head)
        box.grid(row=0, column=len(labels), sticky="w", padx=(0, 14))
        ttk.Label(box, text="入库仓库", style="Muted.TLabel").pack(anchor="w")
        ttk.Combobox(box, textvariable=self.warehouse, values=names,
                     state="readonly", width=12).pack(anchor="w")

        ttk.Checkbutton(wrap, text="已索取并查验供货方许可证、食品合格证明与购货凭证",
                        variable=self.vars["cert_ok"]).pack(anchor="w", pady=(2, 8))

        cols = (("name", "食材", 150, "w"), ("unit", "单位", 52, "center"),
                ("qty", "订购", 76, "e"), ("received", "已收", 76, "e"),
                ("take", "本次收货", 96, "e"), ("prod", "生产日期", 104, "center"),
                ("expire", "到期日", 104, "center"), ("ok", "合格", 60, "center"))
        _wrap, self.tree = table(wrap, cols, height=9, selectmode="browse")
        self.detail = ttk.Label(wrap, text="双击一行可修改本行收货信息；"
                                           "不合格品请整行取消勾选并走退货",
                                style="Muted.TLabel")
        self.detail.pack(anchor="w", pady=(8, 0))

        foot = ttk.Frame(wrap)
        foot.pack(fill="x", pady=(10, 0))
        self.hint = ttk.Label(foot, text="", style="Muted.TLabel")
        self.hint.pack(side="left")
        ttk.Button(foot, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(foot, text="确认入库", style="Accent.TButton",
                   command=self.on_ok).pack(side="right", padx=(0, 10))

        self._load()
        self.tree.bind("<Double-1>", lambda _e: self.on_edit())
        self.update_idletasks()
        w, h = 980, 640
        self.geometry(f"{w}x{h}+{parent.winfo_rootx() + 40}+"
                      f"{parent.winfo_rooty() + 30}")
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _load(self) -> None:
        items = supply_data.order_items(self.ctx.conn, int(self.order["id"]))
        self._rows = []
        clear(self.tree)
        for index, item in enumerate(items):
            left = round(float(item["qty"]) - float(item["received_qty"]), 3)
            ing = self.ctx.conn.execute(
                "SELECT shelf_life_days FROM ingredient WHERE id = ?",
                (int(item["ingredient_id"]),)).fetchone()
            shelf = int(ing["shelf_life_days"] or 0) if ing else 0
            prod = date.today().isoformat()
            expire = ""
            if shelf:
                from datetime import timedelta
                expire = (date.today() + timedelta(days=shelf)).isoformat()
            row = {"order_item_id": int(item["id"]),
                   "ingredient_id": int(item["ingredient_id"]),
                   "name": item["ingredient_name"], "unit": item["unit"],
                   "qty": float(item["qty"]), "received": float(item["received_qty"]),
                   "take": left, "prod": prod, "expire": expire, "ok": 1,
                   "unit_price": float(item["unit_price"])}
            self._rows.append(row)
            self.tree.insert("", "end", iid=str(index), values=(
                row["name"], row["unit"], f"{row['qty']:g}",
                f"{row['received']:g}", f"{row['take']:g}",
                row["prod"], row["expire"], "是"),
                tags=(("odd",) if index % 2 else ()))

    def _repaint(self) -> None:
        clear(self.tree)
        for index, row in enumerate(self._rows):
            self.tree.insert("", "end", iid=str(index), values=(
                row["name"], row["unit"], f"{row['qty']:g}",
                f"{row['received']:g}", f"{row['take']:g}",
                row["prod"], row["expire"], "是" if row["ok"] else "否"),
                tags=(("warn",) if not row["ok"] else ("odd",) if index % 2 else ()))

    def on_edit(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        index = int(sel[0])
        row = self._rows[index]
        left = round(row["qty"] - row["received"], 3)
        values = ask_form(self, f"修改收货行 · {row['name']}", [
            field("take", "本次收货数量", NUMBER, required=True, width=16,
                  hint=f"最多可收 {left:g}{row['unit']}"),
            field("prod", "生产日期", DATE, width=16),
            field("expire", "到期日", DATE, width=16,
                  hint="留空则按食材保质期自动推算"),
            field("ok", "验收合格", CHOICE, options=["是", "否"], width=16,
                  hint="选「否」则该行不入库，需走退货"),
        ], initial={"take": row["take"], "prod": row["prod"],
                    "expire": row["expire"], "ok": "是" if row["ok"] else "否"},
            width=380)
        if not values:
            return
        try:
            take = float(values["take"] or 0)
        except (TypeError, ValueError):
            return
        row.update({"take": max(0.0, min(take, left)), "prod": values["prod"],
                    "expire": values["expire"], "ok": values["ok"] == "是"})
        self._repaint()

    def on_ok(self) -> None:
        header = {k: (v.get() if hasattr(v, "get") else v)
                  for k, v in self.vars.items()}
        header["warehouse_id"] = next(
            (int(w["id"]) for w in basis.list_warehouses(self.ctx.conn, True)
             if w["name"] == self.warehouse.get()), None)
        lines = [{"order_item_id": r["order_item_id"], "qty": r["take"],
                  "unit_price": r["unit_price"], "production_date": r["prod"],
                  "expire_date": r["expire"], "ok": r["ok"]}
                 for r in self._rows if r["take"] > 0]
        if not lines:
            self.hint.configure(text="请至少填写一行收货数量")
            return
        try:
            self.result = supply_service.receive(self.ctx.conn, int(self.order["id"]),
                                                 header, lines, self.ctx.operator)
        except Exception as exc:
            self.hint.configure(text=str(exc))
            return
        self.destroy()

    def show(self):
        self.wait_window(self)
        return self.result


def receive_dialog(parent, ctx, order: dict):
    return ReceiveDialog(parent, ctx, order).show()


# ---------------------------------------------------------------- 退货
def return_dialog(parent, ctx, receiving: dict) -> dict | None:
    items = supply_data.receiving_items(ctx.conn, int(receiving["id"]))
    if not items:
        messagebox.showinfo("没有明细", "该收货单没有可退货的明细", parent=parent)
        return None
    options = []
    for item in items:
        batch = ctx.conn.execute(
            "SELECT remaining FROM stock_batch WHERE id = ?",
            (item["batch_id"],)).fetchone()
        remain = float(batch["remaining"]) if batch else 0.0
        if remain <= 0:
            continue
        options.append((int(item["id"]),
                        f"{item['ingredient_name']}　可退 {remain:g}{item['unit']}"))
    if not options:
        messagebox.showinfo("无可退数量", "该收货单对应批次已用完，请改用报损",
                            parent=parent)
        return None

    fields = [
        field("item", "退货食材", ENTITY, options=options, required=True, width=30),
        field("qty", "退货数量", NUMBER, required=True, width=18),
        field("reason", "退货原因", TEXT, required=True, width=30,
              hint="例如：验收发现变质 / 规格不符"),
        field("handler", "经办人", TEXT, width=30),
    ]
    values = ask_form(parent, f"退货 · {receiving['receive_no']}", fields,
                      initial={"handler": ctx.operator},
                      subtitle="退货会回冲对应批次余量并生成出库流水，"
                               "金额按批次成本价计算", width=460)
    if not values:
        return None
    item = next((i for i in items if int(i["id"]) == int(values["item"] or 0)), None)
    if item is None:
        return None
    try:
        return supply_service.return_goods(
            ctx.conn, int(receiving["id"]), int(item["ingredient_id"]),
            values["qty"], values["reason"], values.get("handler", ""),
            ctx.operator)
    except Exception as exc:
        messagebox.showerror("退货失败", str(exc), parent=parent)
        return None


__all__ = ["supplier_dialog", "request_dialog", "order_dialog",
           "receive_dialog", "return_dialog", "ReceiveDialog"]
