"""经营分析：卖了什么、买了什么、该多买什么、什么该下架。

四个问题对应四组函数：
    卖得怎样   sales_rank / category_sales / slow_movers
    买了多少   purchase_stats
    该补什么   usage_compare / restock_advice
    怎么调     insights（给仪表板与人看的结论）

全部只读，页面与报表共用同一口径；智能配餐和采购建议也调这里取人气与耗用，
不再各算一套。
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from core.data import finance as fin


def _rows(conn: sqlite3.Connection, sql: str, params=()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, tuple(params))]


def _window(days: int) -> tuple[str, str]:
    end = date.today()
    start = end - timedelta(days=max(1, int(days)) - 1)
    return start.isoformat(), end.isoformat()


# ---------------------------------------------------------------- 卖出去
def sales_rank(conn: sqlite3.Connection, start: str = "", end: str = "",
               limit: int = 50) -> list[dict[str, Any]]:
    """菜品销量排行：带上成本、毛利、毛利率与日均份数。"""
    if not start or not end:
        start, end = _window(30)
    rows = [dict(r) for r in fin.dish_sales_rank(conn, start, end, limit)]
    try:
        span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    except ValueError:
        span = 1
    for row in rows:
        amount = float(row["amount"] or 0)
        gross = float(row["gross"] or 0)
        portions = float(row["portions"] or 0)
        row["margin"] = round(gross / amount * 100, 1) if amount else 0.0
        row["per_day"] = round(portions / max(1, span), 1)
        row["cost"] = round(float(row["cost"] or 0), 2)
        row["gross"] = round(gross, 2)
    return rows


def category_sales(conn: sqlite3.Connection, start: str = "",
                   end: str = "") -> list[dict[str, Any]]:
    """按菜品分类看销量：哪一类是真正的主力。"""
    if not start or not end:
        start, end = _window(30)
    rows = _rows(conn, """
        SELECT COALESCE(NULLIF(s.category, ''), '未分类') AS category,
               ROUND(SUM(s.amount), 2) AS amount,
               SUM(s.portions) AS portions,
               COUNT(DISTINCT COALESCE(s.dish_id, 0)) AS dishes
        FROM sale_record s WHERE s.sale_date BETWEEN ? AND ?
        GROUP BY category ORDER BY amount DESC
    """, (start, end))
    total = sum(float(r["amount"] or 0) for r in rows) or 1.0
    for row in rows:
        row["share"] = round(float(row["amount"] or 0) / total * 100, 1)
    return rows


def slow_movers(conn: sqlite3.Connection, days: int = 30,
                min_portions: float = 10.0,
                limit: int = 30) -> list[dict[str, Any]]:
    """滞销菜：在售、有配料表，但近 N 天几乎没卖动。

    食堂最大的浪费不是买贵了，是排了没人吃。这份清单直接给「该下架或改做法」。
    """
    start, end = _window(days)
    rows = _rows(conn, """
        SELECT d.id AS dish_id, d.name, d.category, d.sale_price,
               ROUND(COALESCE(d.cost_price, 0), 2) AS cost,
               COALESCE((SELECT SUM(s.portions) FROM sale_record s
                         WHERE s.dish_id = d.id AND s.sale_date BETWEEN ? AND ?), 0)
                   AS portions,
               (SELECT MAX(s.sale_date) FROM sale_record s WHERE s.dish_id = d.id)
                   AS last_sale
        FROM dish d
        WHERE d.is_active = 1
          AND EXISTS (SELECT 1 FROM recipe_item r WHERE r.dish_id = d.id)
        ORDER BY portions ASC, d.name
        LIMIT ?
    """, (start, end, int(limit)))
    out = []
    for row in rows:
        portions = float(row["portions"] or 0)
        if portions > min_portions:
            continue
        row["portions"] = int(portions)
        if not row["last_sale"]:
            row["tip"] = "从未卖出，考虑下架或换做法"
        elif portions <= 0:
            row["tip"] = f"近 {days} 天没卖动"
        else:
            row["tip"] = f"近 {days} 天仅 {int(portions)} 份，低于日均 1 份"
        out.append(row)
    return out


# ---------------------------------------------------------------- 买进来
def purchase_stats(conn: sqlite3.Connection, start: str = "",
                   end: str = "", limit: int = 60) -> list[dict[str, Any]]:
    """买了多少：按食材汇总入库数量、金额、批次与最近进价。"""
    if not start or not end:
        start, end = _window(30)
    rows = [dict(r) for r in fin.ingredient_purchase_stats(conn, start, end)]
    total = sum(float(r["amount"] or 0) for r in rows) or 1.0
    for row in rows:
        row["share"] = round(float(row["amount"] or 0) / total * 100, 1)
    return rows[:limit]


def usage_compare(conn: sqlite3.Connection, days: int = 30) -> list[dict[str, Any]]:
    """三条口径对照：卖出反推的耗用、实际出库、实际入库。

    反推耗用 = 销量 × 每份净用量 ÷ 出成率。出库记得粗（整批领到档口）时，
    这个数比出库量更接近真实用量；两者差太多说明出库登记有问题。
    """
    days = max(1, int(days))
    start, end = _window(days)
    by_sales = fin.ingredient_usage_from_sales(conn, days)
    out_use = {int(r["ingredient_id"]): float(r["qty"] or 0) for r in conn.execute("""
        SELECT ingredient_id, SUM(-quantity) AS qty FROM stock_transaction
        WHERE tx_type = 'out' AND occurred_at >= date('now', 'localtime', ?)
        GROUP BY ingredient_id""", (f"-{days} day",))}
    bought = {int(r["ingredient_id"]): float(r["qty"] or 0) for r in conn.execute("""
        SELECT ingredient_id, SUM(quantity_in) AS qty FROM stock_batch
        WHERE date(created_at) BETWEEN ? AND ? GROUP BY ingredient_id""", (start, end))}

    ids = set(by_sales) | set(out_use) | set(bought)
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    info = {int(r["id"]): dict(r) for r in conn.execute(f"""
        SELECT i.id, i.name, i.unit, i.category, i.safety_stock, i.current_price,
               ROUND(COALESCE((SELECT SUM(t.quantity) FROM stock_transaction t
                               WHERE t.ingredient_id = i.id), 0), 3) AS balance
        FROM ingredient i WHERE i.id IN ({marks})
    """, tuple(ids))}

    result = []
    for gid in ids:
        base = info.get(gid)
        if base is None:
            continue
        est = float(by_sales.get(gid, 0.0))
        used = float(out_use.get(gid, 0.0))
        buy = float(bought.get(gid, 0.0))
        reference = max(est, used)
        diff = est - used
        if est <= 0 and used <= 0:
            flag = "无数据"
        elif est <= 0:
            flag = "无销量支撑"
        elif abs(diff) <= max(est, used) * 0.35:
            flag = "对得上"
        elif diff > 0:
            flag = "出库偏少"
        else:
            flag = "出库偏多"
        result.append({
            "ingredient_id": gid, "name": base["name"], "unit": base["unit"],
            "category": base["category"], "balance": round(float(base["balance"]), 3),
            "safety": float(base["safety_stock"] or 0),
            "by_sales": round(est, 2), "out": round(used, 2), "bought": round(buy, 2),
            "daily": round(reference / days, 3),
            "unit_price": round(float(base["current_price"] or 0), 2),
            "flag": flag,
        })
    result.sort(key=lambda r: (-r["daily"], r["name"]))
    return result


def restock_advice(conn: sqlite3.Connection, horizon_days: int = 7,
                   days: int = 30) -> list[dict[str, Any]]:
    """「卖得多的菜要多进什么料」：按销量反推的耗用排，给出建议进货量。

    与 smart.purchase_suggestions 的区别：这里只看卖出去的，不看菜单计划，
    适合「菜单还没排、先看接着该补什么」的场景。
    """
    horizon = max(1, min(60, int(horizon_days)))
    rows = usage_compare(conn, days)
    out = []
    for row in rows:
        daily = float(row["daily"])
        if daily <= 0:
            continue
        target = float(row["safety"]) + daily * horizon
        gap = target - float(row["balance"])
        if gap <= 0.001:
            continue
        qty = round(gap * 2 + 0.49) / 2.0          # 向上取到 0.5
        out.append({
            "ingredient_id": row["ingredient_id"], "name": row["name"],
            "unit": row["unit"], "category": row["category"],
            "balance": row["balance"], "daily": round(daily, 3),
            "days_left": (round(float(row["balance"]) / daily, 1)
                          if daily > 0 else 0),
            "suggest_qty": qty,
            "amount": round(qty * float(row["unit_price"]), 2),
            "reason": f"近 {days} 天日均 {daily:.2f}{row['unit']}，"
                      f"备 {horizon} 天需 {daily * horizon:.1f}{row['unit']}",
        })
    out.sort(key=lambda r: r["days_left"])
    return out


# ---------------------------------------------------------------- 结论
def insights(conn: sqlite3.Connection, days: int = 30) -> list[dict[str, str]]:
    """给仪表板的一句话结论：卖得最好的、亏本的、要补的、该下架的。"""
    start, end = _window(days)
    tips: list[dict[str, str]] = []

    rank = sales_rank(conn, start, end, 3)
    if rank:
        top = rank[0]
        tips.append({"level": "ok", "title": "畅销第一",
                     "text": f"「{top['name']}」近 {days} 天卖了 {int(top['portions'])} 份"
                             f"（日均 {top['per_day']:.0f} 份），备料请优先保证。"})

    all_rank = sales_rank(conn, start, end, 200)
    weak = [r for r in all_rank if r["margin"] < 45 and float(r["amount"]) > 500]
    if weak:
        names = "、".join(f"「{r['name']}」" for r in weak[:3])
        tips.append({"level": "warn", "title": "毛利偏低",
                     "text": f"{names}毛利率低于 45%，建议调价、换配料或减量出餐，"
                             f"共 {len(weak)} 道。"})

    slow = slow_movers(conn, days, min_portions=10, limit=3)
    if slow:
        names = "、".join(f"「{r['name']}」" for r in slow[:3])
        tips.append({"level": "warn", "title": "滞销提醒",
                     "text": f"{names}近 {days} 天几乎没卖动，排菜单时先别再排。"})

    advice = restock_advice(conn, 7, days)
    if advice:
        first = advice[0]
        tips.append({"level": "danger" if first["days_left"] <= 2 else "warn",
                     "title": "该补货了",
                     "text": f"「{first['name']}」只够 {first['days_left']:.1f} 天，"
                             f"建议进 {first['suggest_qty']:g}{first['unit']}；"
                             f"共 {len(advice)} 项待补。"})

    return tips


def summary(conn: sqlite3.Connection, days: int = 30) -> dict[str, Any]:
    """经营分析页的顶部指标：销量、销额、客单、成本率、动销率。"""
    from core.services import finance as finance_svc
    start, end = _window(days)
    stat = finance_svc.summary(conn, start, end)
    active = conn.execute(
        "SELECT COUNT(*) FROM dish WHERE is_active = 1").fetchone()[0]
    sold = conn.execute("""
        SELECT COUNT(DISTINCT dish_id) FROM sale_record
        WHERE sale_date BETWEEN ? AND ? AND dish_id IS NOT NULL
    """, (start, end)).fetchone()[0]
    return {
        "days": days, "start": start, "end": end,
        "income": stat["income"], "portions": stat["portions"],
        "avg_price": stat["avg_price"], "cost_rate": stat["cost_rate"],
        "profit": stat["profit"], "margin": stat["margin"],
        "active_dishes": int(active), "sold_dishes": int(sold),
        "move_rate": round(int(sold) / active * 100, 1) if active else 0.0,
    }
