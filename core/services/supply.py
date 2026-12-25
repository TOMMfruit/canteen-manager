"""供应商与采购服务：申请、审批、下单、收货入库、退货。

关键约束：收货必须在**一个事务**里完成「收货单 → 批次 → 流水 → 订单回写」，
任何一行失败整单回滚，绝不出现「货收了但订单没变」的中间态。
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any, Sequence

from core import repo
from core.data import basis, supply, sysm
from core.errors import ServiceError
from core.services import inventory, validate as v
from core.services import finance as finance_svc

from core.services.inventory import EPS


# ---------------------------------------------------------------- 供应商
# 每个食材分类都该有一家对口的供应商，否则入库没法记价、比价表也是空的。
# 名称、联系人都是虚构的演示档案，接了真实供应商后直接在档案里改名即可。
SUPPLIER_SEEDS = (
    # 类别, 名称, 联系人, 电话, 评级, 说明
    ("蔬菜", "青禾蔬菜合作社", "郑春生", "13500010006", "合格",
     "叶菜与根茎类，凌晨采摘早市直送"),
    ("肉类", "兴牧鲜肉配送", "马国栋", "13500010007", "合格",
     "猪牛羊分割肉，冷链配送，可临时补单"),
    ("米面粮油", "禾丰粮油贸易", "许文静", "13500010008", "合格",
     "大米、面粉、食用油，整袋整桶起订"),
    ("蛋奶", "康乐蛋奶配送中心", "周慧", "13500010001", "优秀",
     "鸡蛋、牛奶、豆奶，每日早班配送"),
    ("豆制品", "永和豆制品加工坊", "黄志明", "13500010002", "合格",
     "豆腐、豆干、腐竹，凌晨现做当日送"),
    ("干货", "广源南北干货行", "林小满", "13500010003", "合格",
     "木耳、香菇、粉丝、虾皮，整箱起订"),
    ("调料", "味珍调味品商行", "吴天成", "13500010004", "优秀",
     "酱油、醋、糖、香料，月结账期"),
    ("水果", "四季鲜果批发中心", "何雪", "13500010005", "合格",
     "当季水果，隔日配送"),
)


def ensure_supplier_coverage(conn: sqlite3.Connection,
                             operator: str = "admin") -> dict[str, Any]:
    """按分类把「哪种食材归谁供」补齐：每个分类都有供应商，每种食材都有报价。

    大宗的蔬菜、肉类、粮油各配两家，比价表才有得比；其余分类一家即可。
    库房里有哪几类食材就建哪几类的供应商，不会凭空多出一排空档案。
    可重复执行：已有的档案、报价与进货记录一律不动，只填空缺。
    """
    today = date.today()
    present = {str(row["category"] or "其他")
               for row in conn.execute("SELECT DISTINCT category FROM ingredient")}
    created: list[str] = []
    with conn:
        for category, name, contact, phone, rating, note in SUPPLIER_SEEDS:
            # 进货表里根本没有这类食材（比如测试库只有蔬菜和肉），
            # 就不建这家供应商，免得档案里出现一排「供货 0 种」的空壳。
            if present and category not in present:
                continue
            if supply.find_supplier(conn, name) is not None:
                continue
            supply.insert_supplier(conn, {
                "name": name, "category": category, "contact": contact,
                "phone": phone, "address": "本地配送", "rating": rating,
                "contract_start": (today - timedelta(days=120)).isoformat(),
                "contract_end": (today + timedelta(days=245)).isoformat(),
                "note": note,
            })
            created.append(name)

    links = 0
    with conn:
        by_category: dict[str, list[int]] = {}
        for row in conn.execute("""SELECT id, category FROM supplier
                                   WHERE is_active = 1 ORDER BY id"""):
            by_category.setdefault(str(row["category"] or "综合"), []).append(
                int(row["id"]))
        for row in conn.execute("""
                SELECT id, name, category, current_price FROM ingredient
                ORDER BY id"""):
            gid = int(row["id"])
            # 这条食材已经报过价的供应商：逐家判断，而不是「有一条就整条跳过」。
            # 进货数据通常只覆盖小半食材，一刀切跳过会让新补的对口供应商
            # 档案建好了却一件货都没挂上，供货来源照样查不到。
            quoted = {int(r["supplier_id"]) for r in conn.execute(
                "SELECT DISTINCT supplier_id FROM supplier_price "
                "WHERE ingredient_id = ?", (gid,))}
            category = str(row["category"] or "其他")
            key = supply.CATEGORY_TO_SUPPLY.get(category, "综合")
            pool = by_category.get(key) or []
            if not pool:
                sid = supply.supplier_for_category(conn, category)
                pool = [sid] if sid else []
            base = float(row["current_price"] or 0) or 8.0
            # 主供就按参考价报；备选供应商贵 4%~9%，比价表才真能比出高低。
            # 价差用 id 算确定值，重复运行不会一天一变，也不会两家报同一个价。
            for slot, sid in enumerate(pool[:2]):
                if int(sid) in quoted:
                    continue
                if slot == 0:
                    price = round(base, 2)
                else:
                    drift = ((gid * 5 + int(sid)) % 6 + 4) / 100
                    price = round(max(0.5, base * (1 + drift)), 2)
                quote_day = (today - timedelta(days=(gid + slot) % 5)).isoformat()
                supply.record_quote(conn, int(sid), gid, price, quote_day,
                                    "按分类建档")
                links += 1

    total = conn.execute("SELECT COUNT(*) FROM ingredient").fetchone()[0]
    covered = conn.execute(
        "SELECT COUNT(DISTINCT ingredient_id) FROM supplier_price").fetchone()[0]
    if created or links:
        with conn:
            sysm.audit(conn, operator, "供应商", "按分类补齐供货",
                       f"{len(created)} 家新供应商 · {links} 条供货关系",
                       "只补空缺，未覆盖已有档案与报价")
    return {"created": created, "links": links,
            "covered": int(covered), "total": int(total)}


def save_supplier(conn: sqlite3.Connection, values: dict[str, Any],
                  operator: str = "admin", supplier_id: int | None = None) -> int:
    name = v.text(values.get("name"), "供应商名称", required=True, maxlen=60)
    data = {
        "name": name,
        "category": v.text(values.get("category"), "供货类别", maxlen=30, default="综合"),
        "contact": v.text(values.get("contact"), "联系人", maxlen=30),
        "phone": v.phone(values.get("phone")),
        "address": v.text(values.get("address"), "地址", maxlen=120),
        "credit_code": v.text(values.get("credit_code"), "统一社会信用代码", maxlen=40),
        "contract_no": v.text(values.get("contract_no"), "合同号", maxlen=40),
        "contract_start": v.date_str(values.get("contract_start"), "合同开始"),
        "contract_end": v.date_str(values.get("contract_end"), "合同到期"),
        "rating": v.choice(values.get("rating"), "评级",
                           ["优秀", "合格", "观察", "淘汰"], default="合格"),
        "note": v.text(values.get("note"), "备注", maxlen=200),
    }
    if data["contract_start"] and data["contract_end"] \
            and data["contract_end"] < data["contract_start"]:
        raise ServiceError("合同到期日早于开始日，请核对")
    exists = supply.find_supplier(conn, name)
    if exists is not None and (supplier_id is None or int(exists["id"]) != supplier_id):
        raise ServiceError(f"供应商「{name}」已存在")

    with conn:
        if supplier_id is None:
            supplier_id = supply.insert_supplier(conn, data)
            sysm.audit(conn, operator, "供应商", "新增供应商", name,
                       f"类别 {data['category']} 联系人 {data['contact'] or '—'}")
        else:
            supply.update_supplier(conn, int(supplier_id), data)
            sysm.audit(conn, operator, "供应商", "修改供应商", name, "")
    return int(supplier_id)


def set_supplier_active(conn: sqlite3.Connection, supplier_id: int, active: bool,
                        operator: str = "admin") -> None:
    row = supply.get_supplier(conn, supplier_id)
    if row is None:
        raise ServiceError("供应商不存在")
    with conn:
        supply.set_supplier_active(conn, supplier_id, active)
        sysm.audit(conn, operator, "供应商", "启用" if active else "停用",
                   row["name"], "")


def sync_supplier_ingredients(conn: sqlite3.Connection,
                              operator: str = "admin") -> dict:
    """把已经发生的进货归到供应商名下（可重复执行，不会重复记账）。

    三步，缺一不可：
        1. 认供应商 —— 批次上有外键就照用，只有名字就按名字对档案，
           名字是「期初盘点 / 早市」这类来源的，按食材类别落到对应供应商；
        2. 回填批次外键 —— 回填之后「这家送过哪些货」才查得出来；
        3. 按每次进货写一条报价 —— 同一家同一种食材同一天只留一条。
    """
    suppliers = supply.supplier_map(conn)
    batches = conn.execute("""
        SELECT b.id, b.ingredient_id, b.supplier, b.supplier_id
        FROM stock_batch b""").fetchall()
    adopted = 0
    with conn:
        for batch in batches:
            sid = supply.resolve_supplier_id(
                conn, batch["supplier"], batch["supplier_id"], batch["ingredient_id"])
            if sid is None:
                continue
            if batch["supplier_id"] is None or int(batch["supplier_id"]) != sid:
                conn.execute("UPDATE stock_batch SET supplier_id = ? WHERE id = ?",
                             (sid, int(batch["id"])))
                adopted += 1

    quotes = 0
    links: set[tuple[int, int]] = set()
    with conn:
        for row in conn.execute("""
                SELECT b.supplier_id AS sid, t.ingredient_id AS gid,
                       t.unit_price AS price, t.occurred_at AS at
                FROM stock_transaction t
                JOIN stock_batch b ON b.id = t.batch_id
                WHERE t.tx_type = 'in' AND b.supplier_id IS NOT NULL
                ORDER BY t.occurred_at, t.id"""):
            quote_id = supply.record_quote(
                conn, int(row["sid"]), int(row["gid"]), float(row["price"] or 0),
                str(row["at"])[:10], "按进货记录写入")
            if quote_id:
                quotes += 1
                links.add((int(row["sid"]), int(row["gid"])))
        if links:
            sysm.audit(conn, operator, "供应商", "按进货补录供货清单",
                       f"{len(links)} 组供货关系",
                       f"回填批次 {adopted} 个 · 报价 {quotes} 条 · "
                       f"涉及供应商 {len({s for s, _ in links})} 家")
    return {"suppliers": len({s for s, _ in links}), "links": len(links),
            "quotes": quotes, "batches": adopted, "known": len(suppliers)}


# ---------------------------------------------------------------- 采购申请
def create_request(conn: sqlite3.Connection, values: dict[str, Any],
                   items: Sequence[dict[str, Any]], operator: str = "admin",
                   submit: bool = True) -> int:
    if not items:
        raise ServiceError("请先添加要采购的食材")
    req_date = v.date_str(values.get("req_date"), "申请日期", required=True)
    need_date = v.date_str(values.get("need_date"), "需求日期")
    if need_date and need_date < req_date:
        raise ServiceError("需求日期不能早于申请日期")
    dept = v.text(values.get("dept"), "申请部门", maxlen=40)
    requester = v.text(values.get("requester"), "申请人", maxlen=30, default=operator)
    reason = v.text(values.get("reason"), "申请理由", maxlen=200)
    status = "待审批" if submit else "草稿"

    cleaned: list[tuple[int, float, float, str]] = []
    for item in items:
        gid = v.integer(item.get("ingredient_id"), "食材", minimum=1)
        if repo.get_ingredient(conn, gid) is None:
            raise ServiceError("食材不存在")
        qty = v.number(item.get("qty"), "申请数量", minimum=0.001, maximum=1e6,
                       digits=3)
        price = v.number(item.get("unit_price"), "参考单价", required=False,
                         minimum=0, maximum=1e6, digits=2)
        cleaned.append((gid, qty, price, v.text(item.get("note"), "备注", maxlen=80)))

    with conn:
        req_no = supply.next_req_no(conn)
        request_id = supply.insert_request(conn, {
            "req_no": req_no, "req_date": req_date, "dept": dept,
            "requester": requester, "need_date": need_date, "status": status,
            "reason": reason, "total_amount": 0,
        })
        for gid, qty, price, note in cleaned:
            try:
                supply.insert_request_item(conn, request_id, gid, qty, price, note)
            except sqlite3.IntegrityError:
                raise ServiceError("同一食材只能出现一次，请合并数量")
        total = supply.update_request_total(conn, request_id)
        sysm.audit(conn, operator, "采购", "新建采购申请", req_no,
                   f"{len(cleaned)} 项 · 预估 {total:.2f} 元 · {status}")
    return request_id


def approve_request(conn: sqlite3.Connection, request_id: int, approved: bool,
                    note: str = "", operator: str = "admin") -> None:
    row = supply.get_request(conn, request_id)
    if row is None:
        raise ServiceError("采购申请不存在")
    if row["status"] != "待审批":
        raise ServiceError(f"当前状态为「{row['status']}」，只有待审批的申请可以审批")
    status = "已批准" if approved else "已驳回"
    if not approved and not note.strip():
        raise ServiceError("驳回必须填写理由")
    with conn:
        supply.update_request_status(conn, request_id, status, operator,
                                     repo.now(), note.strip())
        sysm.audit(conn, operator, "采购", f"审批{status}", row["req_no"],
                   note.strip() or "同意采购")


# ---------------------------------------------------------------- 采购订单
def create_order(conn: sqlite3.Connection, values: dict[str, Any],
                 items: Sequence[dict[str, Any]], operator: str = "admin") -> int:
    supplier_id = v.integer(values.get("supplier_id"), "供应商", minimum=1)
    supplier = supply.get_supplier(conn, supplier_id)
    if supplier is None:
        raise ServiceError("供应商不存在")
    if not supplier["is_active"]:
        raise ServiceError(f"供应商「{supplier['name']}」已停用，不能下单")
    if not items:
        raise ServiceError("订单至少需要一行食材")
    order_date = v.date_str(values.get("order_date"), "下单日期", required=True)
    expect_date = v.date_str(values.get("expect_date"), "预计到货")
    if expect_date and expect_date < order_date:
        raise ServiceError("预计到货日期不能早于下单日期")
    buyer = v.text(values.get("buyer"), "采购员", maxlen=30, default=operator)
    request_id = values.get("request_id")
    note = v.text(values.get("note"), "备注", maxlen=200)

    cleaned = []
    for item in items:
        gid = v.integer(item.get("ingredient_id"), "食材", minimum=1)
        qty = v.number(item.get("qty"), "订购数量", minimum=0.001, maximum=1e6)
        price = v.number(item.get("unit_price"), "单价", required=False, minimum=0,
                         maximum=1e6, digits=2)
        cleaned.append((gid, qty, price, v.text(item.get("note"), "备注", maxlen=80)))

    with conn:
        po_no = supply.next_po_no(conn)
        order_id = supply.insert_order(conn, {
            "po_no": po_no, "supplier_id": supplier_id,
            "request_id": int(request_id) if request_id else None,
            "order_date": order_date, "expect_date": expect_date,
            "status": "待收货", "total_amount": 0, "buyer": buyer, "note": note,
        })
        for gid, qty, price, line_note in cleaned:
            if repo.get_ingredient(conn, gid) is None:
                raise ServiceError("食材不存在")
            try:
                supply.insert_order_item(conn, order_id, gid, qty, price, line_note)
            except sqlite3.IntegrityError:
                raise ServiceError("同一食材只能出现一次，请合并数量")
        total = supply.update_order_total(conn, order_id)
        if request_id:
            supply.update_request_status(conn, int(request_id), "已下单")
        sysm.audit(conn, operator, "采购", "创建采购订单", po_no,
                   f"{supplier['name']} · {len(cleaned)} 项 · {total:.2f} 元")
    return order_id


def create_order_from_request(conn: sqlite3.Connection, request_id: int,
                              supplier_id: int, expect_date: str = "",
                              operator: str = "admin") -> int:
    row = supply.get_request(conn, request_id)
    if row is None:
        raise ServiceError("采购申请不存在")
    if row["status"] not in ("已批准",):
        raise ServiceError(f"申请状态为「{row['status']}」，需先审批通过才能下单")
    items = [{"ingredient_id": int(i["ingredient_id"]), "qty": float(i["qty"]),
              "unit_price": float(i["unit_price"]), "note": i["note"]}
             for i in supply.request_items(conn, request_id)]
    return create_order(conn, {
        "supplier_id": supplier_id, "request_id": request_id,
        "order_date": date.today().isoformat(), "expect_date": expect_date,
        "buyer": operator, "note": f"由申请 {row['req_no']} 生成",
    }, items, operator)


def cancel_order(conn: sqlite3.Connection, order_id: int, reason: str,
                 operator: str = "admin") -> None:
    row = supply.get_order(conn, order_id)
    if row is None:
        raise ServiceError("订单不存在")
    if row["status"] == "已完成":
        raise ServiceError("已完成的订单不能取消")
    if float(row["total_qty"] or 0) - float(row["received_qty"] or 0) <= EPS \
            and row["status"] == "部分收货":
        raise ServiceError("该订单已全部收货，不能取消")
    with conn:
        supply.update_order_status(conn, order_id, "已取消")
        sysm.audit(conn, operator, "采购", "取消采购订单", row["po_no"], reason.strip())


# ---------------------------------------------------------------- 收货入库
def receive(conn: sqlite3.Connection, order_id: int, header: dict[str, Any],
            lines: Sequence[dict[str, Any]], operator: str = "admin") -> dict:
    """按订单收货：逐行入库并生成批次，同时写收货单与查验信息。"""
    order = supply.get_order(conn, order_id)
    if order is None:
        raise ServiceError("采购订单不存在")
    if order["status"] == "已取消":
        raise ServiceError("该订单已取消，不能收货")
    if order["status"] == "已完成":
        raise ServiceError("该订单已全部收货")

    receive_date = v.date_str(header.get("receive_date"), "收货日期", required=True)
    receiver = v.text(header.get("receiver"), "收货人", maxlen=30, default=operator)
    inspector = v.text(header.get("inspector"), "验收人", maxlen=30, required=True)
    bill_no = v.text(header.get("bill_no"), "票据号", maxlen=40)
    cert_ok = v.flag(header.get("cert_ok"))
    note = v.text(header.get("note"), "备注", maxlen=200)
    warehouse_id = header.get("warehouse_id") or basis.default_warehouse_id(conn)
    warehouse_name = basis.warehouse_name(conn, warehouse_id) or "主仓"

    pending = {int(i["id"]): i for i in supply.order_items(conn, order_id)}
    plan = []
    for line in lines:
        oid = v.integer(line.get("order_item_id"), "订单行", minimum=1)
        if oid not in pending:
            raise ServiceError("收货行与订单不匹配，请刷新后重试")
        item = pending[oid]
        qty = v.number(line.get("qty"), f"{item['ingredient_name']} 收货数量",
                       minimum=0.001, maximum=1e6)
        left = float(item["qty"]) - float(item["received_qty"])
        if qty > left + EPS:
            raise ServiceError(
                f"{item['ingredient_name']}：本次收货 {qty} 超过待收 {round(left, 3)}"
                f"{item['unit']}")
        price = v.number(line.get("unit_price"), f"{item['ingredient_name']} 单价",
                         required=False, minimum=0, maximum=1e6, digits=4)
        if not price:
            price = float(item["unit_price"])
        prod = v.date_str(line.get("production_date"), "生产日期")
        expire = v.date_str(line.get("expire_date"), "到期日")
        ok = v.flag(line.get("ok", 1))
        plan.append({"order_item_id": oid, "ingredient_id": int(item["ingredient_id"]),
                     "name": item["ingredient_name"], "unit": item["unit"],
                     "qty": qty, "price": price, "prod": prod, "expire": expire,
                     "ok": ok, "note": v.text(line.get("note"), "备注", maxlen=80)})

    if not plan:
        raise ServiceError("请填写至少一行收货数量")
    if not cert_ok:
        raise ServiceError("索证索票未齐（证照/票据），不能入库。请补齐后再收货")

    with conn:
        receive_no = supply.next_receive_no(conn)
        receiving_id = supply.insert_receiving(conn, {
            "receive_no": receive_no, "order_id": order_id,
            "receive_date": receive_date, "warehouse_id": warehouse_id,
            "receiver": receiver, "inspector": inspector, "status": "已入库",
            "total_amount": 0, "cert_ok": cert_ok, "bill_no": bill_no, "note": note,
        })
        total = 0.0
        batches = []
        for row in plan:
            if not row["ok"]:
                raise ServiceError(f"{row['name']} 验收不合格，应走退货流程，不能入库")
            res = inventory.stock_in_core(
                conn, row["ingredient_id"], row["qty"], row["price"],
                supplier=order["supplier_name"], production_date=row["prod"],
                expire_date=row["expire"], operator=operator,
                note=f"采购入库 {order['po_no']}（{warehouse_name}）",
                warehouse_id=int(warehouse_id),
                supplier_id=int(order["supplier_id"]),
                ref_type="receiving", ref_id=receiving_id)
            supply.insert_receiving_item(conn, {
                "receiving_id": receiving_id, "order_item_id": row["order_item_id"],
                "ingredient_id": row["ingredient_id"], "qty": row["qty"],
                "unit_price": row["price"], "batch_id": res["batch_id"],
                "production_date": row["prod"], "expire_date": res["expire_date"],
                "ok": 1, "note": row["note"],
            })
            supply.add_received_qty(conn, row["order_item_id"], row["qty"])
            total += row["qty"] * row["price"]
            batches.append({"name": row["name"], "qty": row["qty"],
                            "unit": row["unit"], "batch_no": res["batch_no"],
                            "expire": res["expire_date"]})
        conn.execute("UPDATE receiving SET total_amount = ? WHERE id = ?",
                     (round(total, 2), receiving_id))
        # 收货即记账：食材采购支出与批次同生共死，账面成本当天就能看到
        finance_svc.add_purchase_expense(
            conn, receive_date, total, str(order["supplier_name"] or "供应商"),
            receiving_id, note=f"采购收货 {receive_no}", operator=operator)
        _refresh_order_status(conn, order_id)
        sysm.audit(conn, operator, "采购", "收货入库", receive_no,
                   f"{order['po_no']} · {len(plan)} 行 · {total:.2f} 元 · "
                   f"验收人 {inspector}")
    return {"receiving_id": receiving_id, "receive_no": receive_no,
            "total": round(total, 2), "batches": batches,
            "warehouse": warehouse_name}


def _refresh_order_status(conn: sqlite3.Connection, order_id: int) -> None:
    rows = supply.order_items(conn, order_id)
    if all(float(r["received_qty"]) + EPS >= float(r["qty"]) for r in rows):
        supply.update_order_status(conn, order_id, "已完成")
    elif any(float(r["received_qty"]) > EPS for r in rows):
        supply.update_order_status(conn, order_id, "部分收货")
    else:
        supply.update_order_status(conn, order_id, "待收货")


# ---------------------------------------------------------------- 退货
def return_goods(conn: sqlite3.Connection, receiving_id: int, ingredient_id: int,
                 qty, reason: str, handler: str = "",
                 operator: str = "admin") -> dict:
    rec = supply.get_receiving(conn, receiving_id)
    if rec is None:
        raise ServiceError("收货单不存在")
    qty = v.number(qty, "退货数量", minimum=0.001, maximum=1e6)
    reason = v.text(reason, "退货原因", required=True, maxlen=120)
    item = conn.execute("""
        SELECT * FROM receiving_item WHERE receiving_id = ? AND ingredient_id = ?
        ORDER BY id LIMIT 1
    """, (receiving_id, ingredient_id)).fetchone()
    if item is None:
        raise ServiceError("该收货单没有这项食材")
    batch = repo.one(conn, "SELECT * FROM stock_batch WHERE id = ?",
                     (item["batch_id"],))
    if batch is None:
        raise ServiceError("对应批次已不存在，无法退货")
    if float(batch["remaining"]) + EPS < qty:
        raise ServiceError(
            f"批次 {batch['batch_no']} 余量仅 {batch['remaining']}，不足退货"
            "（部分已领用，请改用报损）")

    ingredient = repo.get_ingredient(conn, ingredient_id)
    with conn:
        return_no = supply.next_return_no(conn)
        repo.set_batch_remaining(conn, int(batch["id"]),
                                 float(batch["remaining"]) - qty)
        repo.insert_tx(conn, ingredient_id, int(batch["id"]), "out", -qty,
                       float(batch["unit_price"]), operator,
                       f"退货 {rec['supplier_name'] or ''}：{reason}",
                       ref_type="purchase_return")
        supply.insert_return(conn, {
            "return_no": return_no, "receiving_id": receiving_id,
            "supplier_id": rec["supplier_id"], "return_date": date.today().isoformat(),
            "ingredient_id": ingredient_id, "batch_id": int(batch["id"]),
            "qty": qty, "amount": round(qty * float(batch["unit_price"]), 2),
            "reason": reason, "handler": handler or operator,
        })
        sysm.audit(conn, operator, "采购", "退货", return_no,
                   f"{ingredient['name'] if ingredient else ingredient_id} "
                   f"{qty}{batch['batch_no']} · {reason}")
    return {"return_no": return_no, "balance": repo.balance(conn, ingredient_id)}


def stats(conn: sqlite3.Connection) -> dict[str, float | int]:
    return supply.stats(conn)
