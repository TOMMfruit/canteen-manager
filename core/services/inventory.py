"""库存服务：唯一允许写批次余量与流水的地方。

所有函数都在调用方的事务里跑（with conn:），任何一步失败整体回滚。
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from core import repo
from core.data import supply as supply_data
from core.errors import ServiceError

EPS = 1e-9


def _q(value, label: str) -> float:
    """数量：必须是有限正数。NaN / inf 会被 SQLite 存成 NULL 或无穷，必须挡在门外。"""
    try:
        qty = float(value)
    except (TypeError, ValueError):
        raise ServiceError(f"{label}必须是数字")
    if not math.isfinite(qty):
        raise ServiceError(f"{label}必须是有限数字")
    qty = round(qty, 3)
    if qty <= 0:
        raise ServiceError(f"{label}必须大于 0")
    return qty


def _price(value, default: float, label: str = "单价") -> float:
    text = "" if value is None else str(value).strip()
    if not text:
        return round(float(default), 4)
    try:
        price = float(text)
    except ValueError:
        raise ServiceError(f"{label}必须是数字")
    if not math.isfinite(price) or price < 0:
        raise ServiceError(f"{label}必须是不小于 0 的有限数字")
    return round(price, 4)


def _d(value, label: str) -> str | None:
    """校验 ISO 日期，空串转 None。"""
    text = (value or "").strip()
    if not text:
        return None
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ServiceError(f"{label}格式应为 YYYY-MM-DD")
    return text


# ---------------------------------------------------------------- 入库
def stock_in(conn, ingredient_id: int, qty, unit_price=0, supplier: str = "",
             production_date: str = "", expire_date: str = "",
             operator: str = "admin", note: str = "", warehouse_id: int = 1,
             supplier_id: int | None = None, ref_type: str = "",
             ref_id: int | None = None) -> dict:
    """独立入库：自带事务。采购收货走 stock_in_core，与收货单同一事务提交。"""
    with conn:
        return stock_in_core(conn, ingredient_id, qty, unit_price, supplier,
                             production_date, expire_date, operator, note,
                             warehouse_id, supplier_id, ref_type, ref_id)


def stock_in_core(conn, ingredient_id: int, qty, unit_price=0, supplier: str = "",
                  production_date: str = "", expire_date: str = "",
                  operator: str = "admin", note: str = "", warehouse_id: int = 1,
                  supplier_id: int | None = None, ref_type: str = "",
                  ref_id: int | None = None) -> dict:
    """入库主体：不包事务，供收货单等外部单据复用，保证单据与库存同生共死。"""
    qty = _q(qty, "入库数量")
    ing = repo.get_ingredient(conn, ingredient_id)
    if ing is None:
        raise ServiceError("食材不存在")
    expire = _d(expire_date, "到期日")
    prod = _d(production_date, "生产日期")
    if prod and expire and expire < prod:
        raise ServiceError(f"到期日 {expire} 早于生产日期 {prod}，请核对")
    if expire is None and prod and ing["shelf_life_days"]:
        expire = (date.fromisoformat(prod)
                  + timedelta(days=int(ing["shelf_life_days"]))).isoformat()
    price = _price(unit_price, ing["current_price"], "采购单价")

    batch_no = repo.next_batch_no(conn, ingredient_id)
    batch_id = repo.insert_batch(
        conn, ingredient_id=ingredient_id, batch_no=batch_no,
        quantity_in=qty, remaining=qty, production_date=prod,
        expire_date=expire, unit_price=price, supplier=supplier.strip(),
        warehouse_id=warehouse_id or 1, supplier_id=supplier_id)
    repo.insert_tx(conn, ingredient_id, batch_id, "in", qty, price,
                   operator, note or f"入库 {qty}{ing['unit']}",
                   ref_type=ref_type, ref_id=ref_id)
    # 入库即记价：供应商报价表跟着进货走，采购员不用再逐条补录
    supply_data.record_intake_quote(conn, ingredient_id, price,
                                    supplier=supplier, supplier_id=supplier_id,
                                    when=date.today().isoformat())
    return {"batch_id": batch_id, "batch_no": batch_no, "expire_date": expire,
            "balance": repo.balance(conn, ingredient_id)}


# ---------------------------------------------------------------- 出库（FEFO）
def plan_issue(conn, ingredient_id: int, qty) -> list[tuple[str, float]]:
    """预演：返回 [(批次号, 扣减量)]，供界面先确认再落库。"""
    qty = _q(qty, "出库数量")
    plan, need = [], qty
    for b in repo.fefo_batches(conn, ingredient_id):
        take = round(min(float(b["remaining"]), need), 3)
        if take <= EPS:
            continue
        plan.append((b["batch_no"], take))
        need = round(need - take, 3)
        if need <= EPS:
            break
    return plan


def _issue(conn, ingredient_id: int, qty, operator: str,
           department: str, label: str = "出库数量") -> dict:
    """出库核心：不含事务包装，供单条与批量共用。"""
    qty = _q(qty, label)
    ing = repo.get_ingredient(conn, ingredient_id)
    if ing is None:
        raise ServiceError("食材不存在")
    candidates = repo.fefo_batches(conn, ingredient_id)
    available = round(sum(float(b["remaining"]) for b in candidates), 3)
    if available + EPS < qty:
        raise ServiceError(
            f"{ing['name']}：出库数量 {qty} {ing['unit']} 超过可出结存 "
            f"{available} {ing['unit']}（已过期批次不计入，请先报损）")

    plan, need = [], qty
    for b in candidates:
        take = round(min(float(b["remaining"]), need), 3)
        if take <= EPS:
            continue
        repo.set_batch_remaining(conn, b["id"], float(b["remaining"]) - take)
        repo.insert_tx(conn, ingredient_id, b["id"], "out", -take,
                       float(b["unit_price"]), operator, department or "领用出库")
        plan.append([b["batch_no"], take])
        need = round(need - take, 3)
        if need <= EPS:
            break
    return {"plan": plan, "balance": repo.balance(conn, ingredient_id),
            "name": ing["name"], "unit": ing["unit"], "qty": qty}


def stock_out(conn, ingredient_id: int, qty, operator: str = "admin",
              department: str = "") -> dict:
    with conn:
        return _issue(conn, ingredient_id, qty, operator, department)


def stock_out_many(conn, lines, operator: str = "admin",
                   department: str = "") -> dict:
    """批量出库：一次事务内逐条按 FEFO 扣减，任一条失败全量回滚。"""
    lines = [(int(iid), qty) for iid, qty in lines if str(qty).strip() != ""]
    if not lines:
        raise ServiceError("请先添加要出库的食材")
    seen: dict[int, float] = {}
    for iid, qty in lines:
        seen[iid] = round(seen.get(iid, 0.0) + float(qty), 3)

    results = []
    with conn:
        for ingredient_id, qty in seen.items():
            results.append(_issue(conn, ingredient_id, qty, operator, department))
    return {
        "count": len(results),
        "total": round(sum(r["qty"] for r in results), 3),
        "details": results,
    }


# ---------------------------------------------------------------- 报损
def waste(conn, ingredient_id: int, batch_id: int, qty, reason: str,
          operator: str = "admin") -> dict:
    qty = _q(qty, "报损数量")
    if not reason.strip():
        raise ServiceError("报损必须填写原因")
    batch = repo.one(conn, "SELECT * FROM stock_batch WHERE id = ?", (batch_id,))
    if batch is None:
        raise ServiceError("批次不存在")
    if int(batch["ingredient_id"]) != int(ingredient_id):
        raise ServiceError(f"批次 {batch['batch_no']} 不属于该食材，请核对后再报损")
    if float(batch["remaining"]) + EPS < qty:
        raise ServiceError(f"批次 {batch['batch_no']} 余量仅 {batch['remaining']}，不足报损")
    with conn:
        repo.set_batch_remaining(conn, batch_id, float(batch["remaining"]) - qty)
        repo.insert_tx(conn, ingredient_id, batch_id, "waste", -qty,
                       float(batch["unit_price"]), operator, reason.strip())
    return {"balance": repo.balance(conn, ingredient_id)}


# ---------------------------------------------------------------- 盘点
def stocktake(conn, ingredient_id: int, actual, reason: str,
              operator: str = "admin") -> dict:
    """实盘 − 账面 = 差异；差异全额分摊到批次，保证批次余量与总账一致。"""
    try:
        actual = round(float(actual), 3)
    except (TypeError, ValueError):
        raise ServiceError("实盘数必须是数字")
    if actual < 0:
        raise ServiceError("实盘数不能为负")
    ing = repo.get_ingredient(conn, ingredient_id)
    if ing is None:
        raise ServiceError("食材不存在")
    book = repo.balance(conn, ingredient_id)
    diff = round(actual - book, 3)
    if abs(diff) <= EPS:
        return {"diff": 0.0, "plan": [], "balance": book}
    if not reason.strip():
        raise ServiceError("盘点有差异，必须填写差因")

    plan = []
    with conn:
        if diff < 0:
            need = -diff
            for b in repo.fefo_batches(conn, ingredient_id, allow_expired=True):
                take = round(min(float(b["remaining"]), need), 3)
                if take <= EPS:
                    continue
                repo.set_batch_remaining(conn, b["id"], float(b["remaining"]) - take)
                repo.insert_tx(conn, ingredient_id, b["id"], "adjust", -take, 0,
                               operator, f"盘亏：{reason.strip()}")
                plan.append([b["batch_no"], -take])
                need = round(need - take, 3)
                if need <= EPS:
                    break
            if need > EPS:
                raise ServiceError("账面不足以冲减该差异，请检查历史流水")
        else:
            # 盘盈没有采购来源，单独开一个「盘盈批次」，避免污染历史批次的入库量语义
            batch_no = repo.next_prefixed_batch_no(conn, ingredient_id, "盘盈")
            batch_id = repo.insert_batch(
                conn, ingredient_id=ingredient_id, batch_no=batch_no,
                quantity_in=diff, remaining=diff, production_date=None,
                expire_date=None, unit_price=float(ing["current_price"]),
                supplier="盘点盘盈")
            repo.insert_tx(conn, ingredient_id, batch_id, "adjust", diff, 0,
                           operator, f"盘盈：{reason.strip()}")
            plan.append([batch_no, diff])
    return {"diff": diff, "plan": plan, "balance": repo.balance(conn, ingredient_id)}


# ---------------------------------------------------------------- 冲正
def reverse(conn, tx_id: int, reason: str, operator: str = "admin") -> dict:
    if not reason.strip():
        raise ServiceError("冲正必须填写原因")
    orig = repo.get_tx(conn, tx_id)
    if orig is None:
        raise ServiceError("流水不存在")
    if orig["tx_type"] == "reversal":
        raise ServiceError("冲正记录不能再冲正")
    exists = repo.one(conn,
                      "SELECT id FROM stock_transaction WHERE reversal_of = ?", (tx_id,))
    if exists:
        raise ServiceError("该笔流水已被冲正过")
    with conn:
        if orig["batch_id"]:
            b = repo.one(conn, "SELECT * FROM stock_batch WHERE id = ?", (orig["batch_id"],))
            if b is not None:
                target = float(b["remaining"]) - float(orig["quantity"])
                if target < -EPS:
                    raise ServiceError(
                        f"批次 {b['batch_no']} 余量不足以冲正（冲正后会变成 "
                        f"{target:.3f}）。该批货已出库或报损，请改用「盘点」调整")
                repo.set_batch_remaining(conn, b["id"], target)
        repo.insert_tx(conn, orig["ingredient_id"], orig["batch_id"], "reversal",
                       -float(orig["quantity"]), float(orig["unit_price"]),
                       operator, reason.strip(), reversal_of=tx_id)
    return {"balance": repo.balance(conn, int(orig["ingredient_id"]))}


# ---------------------------------------------------------------- 自检
def verify_consistency(conn) -> list[dict]:
    """批次余量 vs 流水结存，逐食材比对。返回问题清单（空=健康）。"""
    issues = []
    for row in repo.list_ingredients(conn):
        bal, batch_sum = float(row["balance"]), float(row["batch_sum"])
        if abs(bal - batch_sum) > 1e-6:
            issues.append({
                "level": "错误", "ingredient": row["name"],
                "message": f"流水结存 {bal} 与批次余量 {batch_sum} 不一致",
            })
    for b in repo.all_(conn, "SELECT * FROM stock_batch WHERE remaining < 0"):
        issues.append({"level": "错误", "ingredient": str(b["batch_no"]),
                       "message": f"批次余量为负：{b['remaining']}"})
    for b in repo.all_(conn, "SELECT * FROM stock_batch WHERE quantity_in < remaining"):
        issues.append({"level": "警告", "ingredient": str(b["batch_no"]),
                       "message": "批次余量大于入库量"})
    for v in repo.all_(conn, """
            SELECT menu_id, COUNT(*) c FROM menu_version
            WHERE status = 'published' GROUP BY menu_id HAVING c > 1"""):
        issues.append({"level": "错误", "ingredient": f"菜单 {v['menu_id']}",
                       "message": f"存在 {v['c']} 条已发布版本"})
    return issues


def status_of(balance: float, safety: float, expiring: bool = False) -> str:
    """食材级四态枚举，供界面配色。"""
    if balance <= 0:
        return "缺货"
    if expiring:
        return "临期"
    if balance < safety:
        return "偏低"
    return "正常"


def batch_status(batch, today: date | None = None, days: int = 3) -> str:
    """批次级状态：用完 / 过期 / 临期 / 正常。

    区分新旧食材就靠这个 —— 每批的到期日不同，状态自然不同。
    """
    if float(batch["remaining"]) <= 0:
        return "已用完"
    expire = batch["expire_date"]
    if not expire:
        return "正常"
    today = today or date.today()
    try:
        expire_date = date.fromisoformat(str(expire))
    except ValueError:
        return "正常"
    if expire_date < today:
        return "已过期"
    if (expire_date - today).days <= days:
        return "临期"
    return "正常"


def expiring_batches(conn, ingredient_id: int, days: int = 3) -> list:
    """该食材仍有余量、且即将到期（含已过期）的批次。"""
    return [b for b in repo.fefo_batches(conn, ingredient_id, allow_expired=True)
            if batch_status(b, days=days) in ("临期", "已过期")]
