"""食品安全：留样、消毒、废弃物、添加剂、陪餐、自查整改，以及成品追溯。"""
from __future__ import annotations

import sqlite3
from typing import Any, Sequence

FOOD_TABLES = {
    "sample": "food_sample",
    "disinfection": "food_disinfection",
    "waste": "food_waste",
    "additive": "food_additive",
    "companion": "food_companion",
    "selfcheck": "food_selfcheck",
}

KIND_LABEL = {
    "sample": "食品留样",
    "disinfection": "消毒记录",
    "waste": "废弃物处理",
    "additive": "添加剂使用",
    "companion": "陪餐记录",
    "selfcheck": "自查整改",
}

ORDER = {
    "sample": "sample_date DESC, id DESC",
    "disinfection": "start_time DESC, id DESC",
    "waste": "waste_date DESC, id DESC",
    "additive": "use_date DESC, id DESC",
    "companion": "meal_date DESC, id DESC",
    "selfcheck": "check_date DESC, id DESC",
}


def list_records(conn: sqlite3.Connection, kind: str, start: str = "",
                 end: str = "", keyword: str = "",
                 limit: int = 500) -> list[sqlite3.Row]:
    table = FOOD_TABLES[kind]
    date_col = {"sample": "sample_date", "disinfection": "date(start_time)",
                "waste": "waste_date", "additive": "use_date",
                "companion": "meal_date", "selfcheck": "check_date"}[kind]
    sql = f"SELECT * FROM {table} WHERE 1 = 1"
    params: list[Any] = []
    if start:
        sql += f" AND {date_col} >= date(?)"
        params.append(start)
    if end:
        sql += f" AND {date_col} <= date(?)"
        params.append(end)
    if keyword:
        like = f"%{keyword}%"
        if kind == "sample":
            sql += " AND (dish_name LIKE ? OR sampler LIKE ?)"
            params.extend([like, like])
        elif kind == "disinfection":
            sql += " AND (object_name LIKE ? OR operator LIKE ?)"
            params.extend([like, like])
        elif kind == "additive":
            sql += " AND (name LIKE ? OR dish_name LIKE ?)"
            params.extend([like, like])
        elif kind == "companion":
            sql += " AND (companion LIKE ? OR feedback LIKE ?)"
            params.extend([like, like])
        elif kind == "selfcheck":
            sql += " AND (issue LIKE ? OR scope LIKE ?)"
            params.extend([like, like])
        else:
            sql += " AND (handler LIKE ? OR receiver LIKE ?)"
            params.extend([like, like])
    sql += f" ORDER BY {ORDER[kind]} LIMIT ?"
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def get_record(conn: sqlite3.Connection, kind: str, row_id: int) -> sqlite3.Row | None:
    return conn.execute(f"SELECT * FROM {FOOD_TABLES[kind]} WHERE id = ?",
                        (row_id,)).fetchone()


def count_records(conn: sqlite3.Connection, kind: str, start: str = "",
                  end: str = "") -> int:
    table = FOOD_TABLES[kind]
    date_col = {"sample": "sample_date", "disinfection": "date(start_time)",
                "waste": "waste_date", "additive": "use_date",
                "companion": "meal_date", "selfcheck": "check_date"}[kind]
    sql = f"SELECT COUNT(*) FROM {table} WHERE 1 = 1"
    params: list[Any] = []
    if start:
        sql += f" AND {date_col} >= date(?)"
        params.append(start)
    if end:
        sql += f" AND {date_col} <= date(?)"
        params.append(end)
    return int(conn.execute(sql, params).fetchone()[0])


def stats(conn: sqlite3.Connection) -> dict[str, float | int]:
    month = conn.execute("SELECT strftime('%Y-%m', date('now','localtime'))").fetchone()[0]
    def n(sql: str, params: Sequence[Any] = ()) -> float:
        return float(conn.execute(sql, params).fetchone()[0] or 0)
    return {
        "samples_month": int(n(
            "SELECT COUNT(*) FROM food_sample WHERE strftime('%Y-%m', sample_date) = ?",
            (month,))),
        "undestroyed": int(n(
            "SELECT COUNT(*) FROM food_sample WHERE destroy_at = '' AND "
            "julianday('now','localtime') - julianday(sample_date || ' ' || "
            "CASE WHEN sample_time <> '' THEN sample_time ELSE '00:00' END) "
            "> keep_hours / 24.0")),
        "disinfection_today": int(n(
            "SELECT COUNT(*) FROM food_disinfection "
            "WHERE date(start_time) = date('now','localtime')")),
        "waste_month": n(
            "SELECT COALESCE(SUM(weight), 0) FROM food_waste "
            "WHERE strftime('%Y-%m', waste_date) = ?", (month,)),
        "additive_month": int(n(
            "SELECT COUNT(*) FROM food_additive "
            "WHERE strftime('%Y-%m', use_date) = ?", (month,))),
        "pending_fix": int(n(
            "SELECT COUNT(*) FROM food_selfcheck WHERE result = '待整改'")),
    }


# ---------------------------------------------------------------- 追溯
def trace_menu(conn: sqlite3.Connection, menu_id: int) -> dict:
    """成品菜 → 菜谱 → 当日出库批次 → 供应商 → 进货票据。

    出库是按「领用部门」登记的，没有逐菜扣料，所以批次归属取
    「菜单供餐当日该食材的出库批次」——这正是食堂留样追溯的实际口径。
    """
    menu = conn.execute("SELECT * FROM menu WHERE id = ?", (menu_id,)).fetchone()
    if menu is None:
        return {"menu": None, "dishes": [], "missing": []}
    day = menu["menu_date"] or ""

    items = conn.execute("""
        SELECT mi.*, d.name AS dish_name, d.allergen_tags, d.cost_price
        FROM menu_item mi JOIN dish d ON d.id = mi.dish_id
        WHERE mi.menu_id = ? ORDER BY mi.sort_order
    """, (menu_id,)).fetchall()

    dishes, missing = [], []
    for item in items:
        recipe = conn.execute("""
            SELECT r.*, g.name, g.unit FROM recipe_item r
            JOIN ingredient g ON g.id = r.ingredient_id
            WHERE r.dish_id = ? ORDER BY g.name
        """, (int(item["dish_id"]),)).fetchall()
        if not recipe:
            missing.append(item["dish_name"])
            continue
        portions = int(item["planned_portions"] or 0)
        lines = []
        for r in recipe:
            need = round(portions * float(r["net_weight"])
                         / (float(r["yield_rate"]) or 1), 3)
            lines.append({
                "ingredient_id": int(r["ingredient_id"]),
                "name": r["name"],
                "unit": r["unit"],
                "need": need,
                "batches": _batches_of_day(conn, int(r["ingredient_id"]), day),
            })
        dishes.append({"dish_name": item["dish_name"], "portions": portions,
                       "allergen": item["allergen_tags"], "lines": lines})
    return {"menu": menu, "dishes": dishes, "missing": missing}


def _batches_of_day(conn: sqlite3.Connection, ingredient_id: int,
                    day: str) -> list[dict]:
    """当日有出库/报损记录的批次，附带供应商与进货票据。"""
    if not day:
        return []
    rows = conn.execute("""
        SELECT b.batch_no, b.expire_date, b.production_date, b.unit_price,
               COALESCE(NULLIF(b.supplier, ''), s.name, '—') AS supplier,
               ROUND(SUM(-t.quantity), 3) AS used,
               (SELECT r.receive_no FROM receiving_item ri
                JOIN receiving r ON r.id = ri.receiving_id
                WHERE ri.batch_id = b.id ORDER BY r.id DESC LIMIT 1) AS receive_no,
               (SELECT r.bill_no FROM receiving_item ri
                JOIN receiving r ON r.id = ri.receiving_id
                WHERE ri.batch_id = b.id ORDER BY r.id DESC LIMIT 1) AS bill_no,
               (SELECT r.receive_date FROM receiving_item ri
                JOIN receiving r ON r.id = ri.receiving_id
                WHERE ri.batch_id = b.id ORDER BY r.id DESC LIMIT 1) AS receive_date,
               (SELECT r.inspector FROM receiving_item ri
                JOIN receiving r ON r.id = ri.receiving_id
                WHERE ri.batch_id = b.id ORDER BY r.id DESC LIMIT 1) AS inspector
        FROM stock_transaction t
        JOIN stock_batch b ON b.id = t.batch_id
        LEFT JOIN supplier s ON s.id = b.supplier_id
        WHERE t.ingredient_id = ? AND date(t.occurred_at) = date(?)
          AND t.tx_type IN ('out','waste') AND t.quantity < 0
        GROUP BY b.id
        ORDER BY b.expire_date
    """, (ingredient_id, day)).fetchall()
    return [dict(r) for r in rows]


def trace_dish(conn: sqlite3.Connection, dish_id: int, day: str = "") -> dict:
    """单道菜追溯（不依赖菜单）：配料 + 指定日期所用批次。"""
    dish = conn.execute("SELECT * FROM dish WHERE id = ?", (dish_id,)).fetchone()
    if dish is None:
        return {"dish": None, "lines": []}
    rows = conn.execute("""
        SELECT r.*, g.name, g.unit FROM recipe_item r
        JOIN ingredient g ON g.id = r.ingredient_id WHERE r.dish_id = ?
        ORDER BY g.name
    """, (dish_id,)).fetchall()
    lines = [{
        "name": r["name"], "unit": r["unit"],
        "net": float(r["net_weight"]), "yield_rate": float(r["yield_rate"]),
        "batches": _batches_of_day(conn, int(r["ingredient_id"]), day),
    } for r in rows]
    return {"dish": dish, "lines": lines}
