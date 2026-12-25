"""采购与供应商：档案 → 申请审批 → 订单 → 收货入库 → 退货，一条链走完。

四个页签对应单据流转的四个阶段，状态色与库存域一致（绿=正常、黄=待办、红=异常）。
"""
from __future__ import annotations

from tkinter import messagebox, ttk

from core.data import supply as supply_data
from core.services import supply as supply_service
from ui.dialogs.child import open_children
from ui.dialogs.detail import show_table
from ui.dialogs.menu import PromptDialog
from ui.dialogs.purchase import (order_dialog, receive_dialog, request_dialog,
                                 return_dialog, supplier_dialog)
from ui.dialogs.suggest import SuggestDialog
from ui.widgets import DataTab, metric_card, page_header

# 状态 → 色标
TAG = {"待审批": "warn", "已批准": "ok", "已驳回": "danger", "已下单": "ok",
       "草稿": "warn", "已关闭": "warn",
       "待收货": "warn", "部分收货": "warn", "已完成": "ok", "已取消": "danger",
       "已入库": "ok", "已退货": "danger",
       "优秀": "ok", "合格": "ok", "观察": "warn", "淘汰": "danger"}


class PurchasePage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 12))
        self.ctx = ctx
        page_header(self, "采购与供应商",
                    "供应商建档与资质 → 采购申请审批 → 订单 → 收货入库（索证索票）"
                    " → 退货，全过程可追溯到批次")

        cards = ttk.Frame(self)
        cards.pack(fill="x", pady=(16, 6))
        self.metrics: dict[str, ttk.Label] = {}
        for index, (key, title, hint) in enumerate((
                ("suppliers", "在用供应商", "含资质与合同台账"),
                ("pending_requests", "待审批申请", "部门提交的采购需求"),
                ("open_orders", "待收货订单", "含部分收货"),
                ("month_amount", "本月入库金额", "按收货单合计"))):
            card, value = metric_card(cards, title, hint)
            card.grid(row=0, column=index, sticky="ew", padx=(0, 12))
            cards.columnconfigure(index, weight=1, uniform="card")
            self.metrics[key] = value

        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True, pady=(12, 0))
        self._build_suppliers()
        self._build_requests()
        self._build_orders()
        self._build_receivings()
        self.book.bind("<<NotebookTabChanged>>", lambda _e: self.refresh())

    # ---------------------------------------------------------- 供应商
    def _build_suppliers(self) -> None:
        tab = DataTab(self.book, (
            # 10 列要在一屏里放下：合计 742，留出余量给最后一列拉伸
            ("name", "供应商", 140, "w"), ("category", "类别", 64, "center"),
            ("phone", "电话", 96, "w"),
            ("rating", "评级", 50, "center"), ("contract_end", "合同到期", 86, "center"),
            ("cert_count", "资质", 44, "center"),
            ("nearest_cert", "最近到期", 86, "center"),
            ("ingredient_count", "供货", 46, "e"),
            ("purchase_amount", "入库额", 80, "e"),
            ("state", "状态", 50, "center")),
            actions=(("＋ 新增供应商", self.on_supplier_add, True),
                     ("供货食材", self.on_supplier_goods),
                     ("修改档案", self.on_supplier_edit),
                     ("资质证照", self.on_supplier_cert),
                     ("报价记录", self.on_supplier_price),
                     ("评价记录", self.on_supplier_review),
                     ("启用 / 停用", self.on_supplier_toggle),
                     ("按进货补录供货", self.on_sync_goods),
                     ("按分类补齐供货", self.on_cover_goods),
                     ("刷新", self.refresh)),
            note="「供货」是该供应商供过的食材品种数（报价与实际进货合并）；"
                 "双击可修改档案；停用后不能再下单，历史订单不受影响")
        tab.on_activate = lambda row: self.on_supplier_edit()
        self.tab_supplier = tab
        self.book.add(tab, text=" 供应商档案 ")

    def on_supplier_add(self) -> None:
        if supplier_dialog(self, self.ctx):
            self.refresh()

    def on_supplier_edit(self) -> None:
        row = self.tab_supplier.selected_or_warn("供应商", self)
        if row is None:
            return
        full = supply_data.get_supplier(self.ctx.conn, int(row["id"]))
        if supplier_dialog(self, self.ctx, dict(full)):
            self.refresh()

    def on_supplier_cert(self) -> None:
        row = self.tab_supplier.selected_or_warn("供应商", self)
        if row is None:
            return
        open_children(self, self.ctx, "supplier_cert", int(row["id"]),
                      f"{row['name']} · 资质证照",
                      "营业执照、食品经营/生产许可证、检验报告、检疫证明")

    def on_supplier_price(self) -> None:
        row = self.tab_supplier.selected_or_warn("供应商", self)
        if row is None:
            return
        open_children(self, self.ctx, "supplier_price", int(row["id"]),
                      f"{row['name']} · 报价记录",
                      "录入报价后会自动更新食材参考单价，菜品成本随之重算")

    def on_supplier_review(self) -> None:
        row = self.tab_supplier.selected_or_warn("供应商", self)
        if row is None:
            return
        open_children(self, self.ctx, "supplier_review", int(row["id"]),
                      f"{row['name']} · 评价记录",
                      "质量、交付、服务三项打分，结论用于年度评审与淘汰")

    def on_supplier_goods(self) -> None:
        """这家供应商到底送过什么：报价与实际进货并成一张清单。"""
        row = self.tab_supplier.selected_or_warn("供应商", self)
        if row is None:
            return
        items = supply_data.supplier_ingredients(self.ctx.conn, int(row["id"]))
        total_qty = sum(i["qty"] for i in items)
        total_amt = sum(i["amount"] for i in items)
        show_table(self, f"{row['name']} · 供货食材",
                   f"类别 {row['category']}　·　共 {len(items)} 种食材　·　"
                   f"累计入库 {total_qty:,.2f}　·　金额 {total_amt:,.2f} 元",
                   (("name", "食材", 150, "w"), ("category", "分类", 76, "center"),
                    ("unit", "单位", 56, "center"),
                    ("quote_price", "最新报价", 92, "e"),
                    ("quote_date", "报价日期", 100, "center"),
                    ("qty", "累计入库", 96, "e"), ("amount", "入库金额", 104, "e"),
                    ("last_price", "最近进价", 92, "e"),
                    ("last_at", "最近进货", 100, "center")),
                   [(i["name"], i["category"], i["unit"],
                     f"{i['quote_price']:.2f}" if i["quote_price"] else "—",
                     i["quote_date"] or "—", f"{i['qty']:,.2f}",
                     f"{i['amount']:,.2f}",
                     f"{i['last_price']:.2f}" if i["last_price"] else "—",
                     i["last_at"] or "—") for i in items],
                   note="报价来自供应商报价表，进货来自入库批次；"
                        "两边合并后，「报了价还没下单」的新品也不会漏",
                   width=960, height=460)

    def on_sync_goods(self) -> None:
        """把已有进货记录归到供应商名下：回填批次 + 按次写报价。"""
        try:
            result = supply_service.sync_supplier_ingredients(
                self.ctx.conn, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("补录失败", str(exc), parent=self)
            return
        messagebox.showinfo(
            "补录完成",
            f"识别供应商 {result['suppliers']} 家，供货关系 {result['links']} 组，"
            f"写入报价 {result['quotes']} 条，回填批次 {result['batches']} 个。",
            parent=self)
        self.refresh()

    def on_cover_goods(self) -> None:
        """按分类补齐：每个分类都有供应商，每种食材都有报价。只补空缺。"""
        try:
            result = supply_service.ensure_supplier_coverage(
                self.ctx.conn, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("补齐失败", str(exc), parent=self)
            return
        created = "、".join(result["created"]) if result["created"] else "无"
        messagebox.showinfo(
            "按分类补齐完成",
            f"新建供应商：{created}\n"
            f"新增供货关系 {result['links']} 条\n"
            f"覆盖率 {result['covered']} / {result['total']} 种食材\n\n"
            "只补空缺：已有的供应商档案、报价与进货记录都没动。"
            "之后入库会自动按实际进价更新报价。", parent=self)
        self.refresh()

    def on_supplier_toggle(self) -> None:
        row = self.tab_supplier.selected_or_warn("供应商", self)
        if row is None:
            return
        active = not bool(row["is_active"])
        if not messagebox.askyesno("确认", f"确定{'启用' if active else '停用'}"
                                           f"「{row['name']}」？", parent=self):
            return
        try:
            supply_service.set_supplier_active(self.ctx.conn, int(row["id"]),
                                               active, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("操作失败", str(exc), parent=self)
            return
        self.refresh()

    # ---------------------------------------------------------- 申请
    def _build_requests(self) -> None:
        tab = DataTab(self.book, (
            ("req_no", "申请单号", 130, "w"), ("req_date", "申请日期", 96, "center"),
            ("dept", "部门", 110, "w"), ("requester", "申请人", 90, "w"),
            ("need_date", "需求日期", 96, "center"), ("item_count", "项数", 60, "e"),
            ("total_amount", "预估金额", 100, "e"), ("status", "状态", 80, "center"),
            ("approver", "审批人", 90, "w"), ("reason", "理由", 200, "w")),
            actions=(("＋ 新建申请", self.on_request_add, True),
                     ("采购建议", self.on_suggest),
                     ("审批通过", self.on_request_approve),
                     ("驳回", self.on_request_reject),
                     ("转采购订单", self.on_request_to_order),
                     ("查看明细", self.on_request_detail),
                     ("刷新", self.refresh)),
            note="审批通过后可直接转成订单；驳回必须填写理由")
        tab.on_activate = lambda row: self.on_request_detail()
        self.tab_request = tab
        self.book.add(tab, text=" 采购申请 ")

    def on_request_add(self) -> None:
        if request_dialog(self, self.ctx):
            self.refresh()

    def on_suggest(self) -> None:
        """按安全库存与预计消耗算出缺口，一键转采购申请。"""
        SuggestDialog(self, self.ctx, on_done=self.refresh)

    def _request_row(self):
        row = self.tab_request.selected_or_warn("采购申请", self)
        if row is None:
            return None
        return supply_data.get_request(self.ctx.conn, int(row["id"]))

    def on_request_approve(self) -> None:
        row = self._request_row()
        if row is None:
            return
        if not messagebox.askyesno("审批", f"批准申请 {row['req_no']}？", parent=self):
            return
        try:
            supply_service.approve_request(self.ctx.conn, int(row["id"]), True,
                                           "同意采购", self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("审批失败", str(exc), parent=self)
            return
        self.refresh()

    def on_request_reject(self) -> None:
        row = self._request_row()
        if row is None:
            return
        reason = PromptDialog(self, "驳回申请", "驳回理由",
                              "例如：库存充足，暂不采购").ask()
        if not reason:
            return
        try:
            supply_service.approve_request(self.ctx.conn, int(row["id"]), False,
                                           reason, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("驳回失败", str(exc), parent=self)
            return
        self.refresh()

    def on_request_to_order(self) -> None:
        row = self._request_row()
        if row is None:
            return
        if row["status"] != "已批准":
            messagebox.showinfo("状态不符",
                                f"当前状态为「{row['status']}」，只有已批准的申请能下单",
                                parent=self)
            return
        if order_dialog(self, self.ctx, dict(row)):
            self.refresh()
            self.book.select(2)

    def on_request_detail(self) -> None:
        row = self._request_row()
        if row is None:
            return
        items = supply_data.request_items(self.ctx.conn, int(row["id"]))
        show_table(self, f"采购申请 {row['req_no']}",
                   f"{row['req_date']} · {row['dept'] or '未填部门'} · "
                   f"{row['requester']} · 状态 {row['status']}",
                   (("name", "食材", 180, "w"), ("qty", "数量", 90, "e"),
                    ("unit", "单位", 60, "center"), ("unit_price", "参考单价", 100, "e"),
                    ("amount", "金额", 110, "e"), ("note", "备注", 220, "w")),
                   [(i["ingredient_name"], f"{float(i['qty']):g}", i["unit"],
                     f"{float(i['unit_price']):.2f}", f"{float(i['amount']):.2f}",
                     i["note"]) for i in items],
                   note=f"预估合计 {float(row['total_amount']):.2f} 元　·　"
                        f"{row['reason'] or '未填理由'}",
                   width=860, height=420)

    # ---------------------------------------------------------- 订单
    def _build_orders(self) -> None:
        tab = DataTab(self.book, (
            ("po_no", "订单号", 130, "w"), ("supplier_name", "供应商", 160, "w"),
            ("order_date", "下单日期", 96, "center"), ("expect_date", "预计到货", 96, "center"),
            ("item_count", "项数", 56, "e"), ("total_qty", "订购量", 80, "e"),
            ("received_qty", "已收量", 80, "e"), ("total_amount", "金额", 110, "e"),
            ("status", "状态", 80, "center"), ("buyer", "采购员", 90, "w")),
            actions=(("＋ 新建订单", self.on_order_add, True),
                     ("收货入库", self.on_order_receive),
                     ("查看明细", self.on_order_detail),
                     ("取消订单", self.on_order_cancel),
                     ("刷新", self.refresh)),
            note="收货时按订单行填实收数量与批次日期，自动生成库存批次与流水")
        tab.on_activate = lambda row: self.on_order_detail()
        self.tab_order = tab
        self.book.add(tab, text=" 采购订单 ")

    def on_order_add(self) -> None:
        if order_dialog(self, self.ctx):
            self.refresh()

    def _order_row(self):
        row = self.tab_order.selected_or_warn("采购订单", self)
        if row is None:
            return None
        return supply_data.get_order(self.ctx.conn, int(row["id"]))

    def on_order_receive(self) -> None:
        row = self._order_row()
        if row is None:
            return
        result = receive_dialog(self, self.ctx, dict(row))
        if not result:
            return
        lines = "\n".join(f"{b['name']} {b['qty']:g}{b['unit']} → 批次 {b['batch_no']}"
                          for b in result["batches"][:8])
        more = "" if len(result["batches"]) <= 8 else \
            f"\n…… 共 {len(result['batches'])} 行"
        messagebox.showinfo(
            "入库完成",
            f"收货单 {result['receive_no']} 已入库 {result['warehouse']}\n"
            f"金额 {result['total']:.2f} 元\n\n{lines}{more}", parent=self)
        self.refresh()

    def on_order_detail(self) -> None:
        row = self._order_row()
        if row is None:
            return
        items = supply_data.order_items(self.ctx.conn, int(row["id"]))
        show_table(self, f"采购订单 {row['po_no']}",
                   f"{row['supplier_name']} · 下单 {row['order_date']} · "
                   f"状态 {row['status']} · 采购员 {row['buyer'] or '—'}",
                   (("name", "食材", 170, "w"), ("qty", "订购", 84, "e"),
                    ("received", "已收", 84, "e"), ("unit", "单位", 56, "center"),
                    ("unit_price", "单价", 90, "e"), ("amount", "金额", 100, "e"),
                    ("note", "备注", 200, "w")),
                   [(i["ingredient_name"], f"{float(i['qty']):g}",
                     f"{float(i['received_qty']):g}", i["unit"],
                     f"{float(i['unit_price']):.2f}", f"{float(i['amount']):.2f}",
                     i["note"]) for i in items],
                   note=f"订单金额 {float(row['total_amount']):.2f} 元　·　"
                        f"{row['note'] or ''}", width=860, height=440)

    def on_order_cancel(self) -> None:
        row = self._order_row()
        if row is None:
            return
        reason = PromptDialog(self, "取消订单", "取消原因",
                              "例如：供应商缺货，改由他处采购").ask()
        if not reason:
            return
        try:
            supply_service.cancel_order(self.ctx.conn, int(row["id"]), reason,
                                        self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("取消失败", str(exc), parent=self)
            return
        self.refresh()

    # ---------------------------------------------------------- 收货
    def _build_receivings(self) -> None:
        tab = DataTab(self.book, (
            ("receive_no", "收货单号", 130, "w"), ("receive_date", "收货日期", 96, "center"),
            ("po_no", "订单号", 130, "w"), ("supplier_name", "供应商", 150, "w"),
            ("warehouse_name", "仓库", 90, "center"), ("item_count", "项数", 56, "e"),
            ("total_amount", "金额", 110, "e"), ("inspector", "验收人", 90, "w"),
            ("bill_no", "票据号", 110, "w"), ("cert_ok", "索证", 60, "center"),
            ("status", "状态", 76, "center")),
            actions=(("查看明细", self.on_receive_detail),
                     ("退货", self.on_receive_return),
                     ("刷新", self.refresh)),
            note="索证索票未齐不能入库；验收不合格应整行拒收并走退货")
        tab.on_activate = lambda row: self.on_receive_detail()
        self.tab_receive = tab
        self.book.add(tab, text=" 收货与退货 ")

    def on_receive_detail(self) -> None:
        row = self.tab_receive.selected_or_warn("收货单", self)
        if row is None:
            return
        items = supply_data.receiving_items(self.ctx.conn, int(row["id"]))
        show_table(self, f"收货单 {row['receive_no']}",
                   f"{row['supplier_name'] or '—'} · {row['receive_date']} · "
                   f"{row['warehouse_name'] or '—'} · 验收人 {row['inspector'] or '—'}",
                   (("name", "食材", 160, "w"), ("qty", "数量", 80, "e"),
                    ("unit", "单位", 56, "center"), ("unit_price", "单价", 90, "e"),
                    ("amount", "金额", 100, "e"), ("batch_no", "批次", 140, "w"),
                    ("production_date", "生产日期", 100, "center"),
                    ("expire_date", "到期日", 100, "center")),
                   [(i["ingredient_name"], f"{float(i['qty']):g}", i["unit"],
                     f"{float(i['unit_price']):.2f}",
                     f"{float(i['qty']) * float(i['unit_price']):.2f}",
                     i["batch_no"] or "—", i["production_date"] or "—",
                     i["expire_date"] or "—") for i in items],
                   note=f"金额 {float(row['total_amount']):.2f} 元　·　"
                        f"票据 {row['bill_no'] or '未登记'}　·　"
                        f"索证索票{'齐全' if row['cert_ok'] else '缺失'}",
                   width=940, height=440)

    def on_receive_return(self) -> None:
        row = self.tab_receive.selected_or_warn("收货单", self)
        if row is None:
            return
        result = return_dialog(self, self.ctx, dict(row))
        if result:
            messagebox.showinfo("退货完成",
                                f"退货单 {result['return_no']} 已生成，"
                                f"该食材结存 {result['balance']:g}", parent=self)
            self.refresh()

    # ---------------------------------------------------------- 刷新
    def refresh(self) -> None:
        conn = self.ctx.conn
        stats = supply_service.stats(conn)
        self.metrics["suppliers"].configure(text=str(stats["suppliers"]))
        self.metrics["pending_requests"].configure(text=str(stats["pending_requests"]))
        self.metrics["open_orders"].configure(text=str(stats["open_orders"]))
        self.metrics["month_amount"].configure(text=f"{stats['month_amount']:,.0f}")

        self.tab_supplier.set_rows(
            supply_data.list_suppliers(conn),
            values=lambda r: (
                r["name"], r["category"], r["phone"] or "—",
                r["rating"], r["contract_end"] or "—", r["cert_count"],
                r["nearest_cert"] or "—", int(r["ingredient_count"] or 0),
                f"{float(r['purchase_amount'] or 0):.2f}",
                "在用" if r["is_active"] else "停用"),
            tag=lambda r, i: (TAG.get(r["rating"], ""),) if not r["is_active"]
            else ((TAG.get(r["rating"], ""),) if r["rating"] in ("观察", "淘汰")
                  else ("odd",) if i % 2 else ()))

        self.tab_request.set_rows(
            supply_data.list_requests(conn),
            values=lambda r: (
                r["req_no"], r["req_date"], r["dept"] or "—", r["requester"] or "—",
                r["need_date"] or "—", r["item_count"],
                f"{float(r['total_amount'] or 0):.2f}", r["status"],
                r["approver"] or "—", r["reason"] or "—"),
            tag=lambda r, i: (TAG.get(r["status"], ""),) if r["status"] in TAG
            else ("odd",) if i % 2 else ())

        self.tab_order.set_rows(
            supply_data.list_orders(conn),
            values=lambda r: (
                r["po_no"], r["supplier_name"], r["order_date"],
                r["expect_date"] or "—", r["item_count"],
                f"{float(r['total_qty'] or 0):g}", f"{float(r['received_qty'] or 0):g}",
                f"{float(r['total_amount'] or 0):.2f}", r["status"],
                r["buyer"] or "—"),
            tag=lambda r, i: (TAG.get(r["status"], ""),) if r["status"] in TAG
            else ("odd",) if i % 2 else ())

        self.tab_receive.set_rows(
            supply_data.list_receivings(conn),
            values=lambda r: (
                r["receive_no"], r["receive_date"], r["po_no"] or "—",
                r["supplier_name"] or "—", r["warehouse_name"] or "—",
                r["item_count"], f"{float(r['total_amount'] or 0):.2f}",
                r["inspector"] or "—", r["bill_no"] or "—",
                "齐全" if r["cert_ok"] else "缺失", r["status"]),
            tag=lambda r, i: ("warn",) if not r["cert_ok"]
            else ("danger",) if r["status"] == "已退货"
            else ("odd",) if i % 2 else ())
