"""数据访问层：只写 SQL，不含业务判断。

日后换 SQLAlchemy 时，本文件是唯一需要重写的部分，服务层与界面层不受影响。
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import Any, Sequence


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def one(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
    return conn.execute(sql, params).fetchone()


def all_(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
    return conn.execute(sql, params).fetchall()


# ---------------- 食材 ----------------
def list_ingredients(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """台账视图：结存 = 流水求和，批次余量另列，便于自检对照。

    另附累计购入（入库流水数量 × 入库单价，含期初建账）与最近一次入库价，
    用来回答「这种东西到现在一共买过多少钱」。
    """
    return all_(conn, """
        SELECT i.*,
               ROUND(COALESCE((SELECT SUM(t.quantity) FROM stock_transaction t
                               WHERE t.ingredient_id = i.id), 0), 3) AS balance,
               ROUND(COALESCE((SELECT SUM(b.remaining) FROM stock_batch b
                               WHERE b.ingredient_id = i.id), 0), 3) AS batch_sum,
               (SELECT MIN(b.expire_date) FROM stock_batch b
                WHERE b.ingredient_id = i.id AND b.remaining > 0
                  AND b.expire_date IS NOT NULL) AS nearest_expire,
               ROUND(COALESCE((SELECT SUM(t.quantity) FROM stock_transaction t
                               WHERE t.ingredient_id = i.id AND t.tx_type = 'in'), 0),
                     3) AS purchase_qty,
               ROUND(COALESCE((SELECT SUM(t.quantity * t.unit_price)
                               FROM stock_transaction t
                               WHERE t.ingredient_id = i.id AND t.tx_type = 'in'), 0),
                     2) AS purchase_amt,
               (SELECT t.unit_price FROM stock_transaction t
                WHERE t.ingredient_id = i.id AND t.tx_type = 'in'
                ORDER BY t.occurred_at DESC, t.id DESC LIMIT 1) AS last_in_price
        FROM ingredient i
        WHERE i.is_active = 1
        ORDER BY i.category, i.name
    """)


def get_ingredient(conn: sqlite3.Connection, ingredient_id: int) -> sqlite3.Row | None:
    return one(conn, "SELECT * FROM ingredient WHERE id = ?", (ingredient_id,))


def find_ingredient_by_name(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return one(conn, "SELECT * FROM ingredient WHERE name = ?", (name,))


def insert_ingredient(conn: sqlite3.Connection, **kw: Any) -> int:
    kw.setdefault("is_custom", 0)
    kw.setdefault("spec", "")
    kw.setdefault("allergen_tags", "")
    cur = conn.execute("""
        INSERT INTO ingredient(name, category, unit, safety_stock, current_price,
                               shelf_life_days, is_allergen, is_custom,
                               spec, allergen_tags)
        VALUES (:name, :category, :unit, :safety_stock, :current_price,
                :shelf_life_days, :is_allergen, :is_custom,
                :spec, :allergen_tags)
    """, kw)
    return int(cur.lastrowid)


def balance(conn: sqlite3.Connection, ingredient_id: int) -> float:
    row = one(conn, """
        SELECT ROUND(COALESCE(SUM(quantity), 0), 3) AS b
        FROM stock_transaction WHERE ingredient_id = ?
    """, (ingredient_id,))
    return float(row["b"])


# ---------------- 批次 ----------------
def insert_batch(conn: sqlite3.Connection, **kw: Any) -> int:
    kw.setdefault("warehouse_id", 1)
    kw.setdefault("supplier_id", None)
    cur = conn.execute("""
        INSERT INTO stock_batch(ingredient_id, batch_no, quantity_in, remaining,
                                production_date, expire_date, unit_price, supplier,
                                warehouse_id, supplier_id)
        VALUES (:ingredient_id, :batch_no, :quantity_in, :remaining,
                :production_date, :expire_date, :unit_price, :supplier,
                :warehouse_id, :supplier_id)
    """, kw)
    return int(cur.lastrowid)


def fefo_batches(conn, ingredient_id: int, allow_expired: bool = False) -> list[sqlite3.Row]:
    """先到期先出：不限期批次排最后；默认排除已过期。"""
    return all_(conn, """
        SELECT * FROM stock_batch
        WHERE ingredient_id = ? AND remaining > 0
          AND (? = 1 OR expire_date IS NULL OR date(expire_date) >= date('now','localtime'))
        ORDER BY CASE WHEN expire_date IS NULL THEN 1 ELSE 0 END, expire_date, id
    """, (ingredient_id, 1 if allow_expired else 0))


def list_batches(conn, ingredient_id: int) -> list[sqlite3.Row]:
    return all_(conn, """
        SELECT * FROM stock_batch WHERE ingredient_id = ?
        ORDER BY CASE WHEN expire_date IS NULL THEN 1 ELSE 0 END, expire_date, id
    """, (ingredient_id,))


def latest_batch(conn, ingredient_id: int) -> sqlite3.Row | None:
    return one(conn, """
        SELECT * FROM stock_batch WHERE ingredient_id = ? ORDER BY id DESC LIMIT 1
    """, (ingredient_id,))


def set_batch_remaining(conn, batch_id: int, remaining: float) -> None:
    conn.execute("UPDATE stock_batch SET remaining = ? WHERE id = ?",
                 (round(remaining, 3), batch_id))


def next_batch_no(conn, ingredient_id: int) -> str:
    today = date.today().strftime("%Y%m%d")
    row = one(conn, """
        SELECT COUNT(*) AS c FROM stock_batch
        WHERE ingredient_id = ? AND batch_no LIKE ?
    """, (ingredient_id, f"{today}-%"))
    return f"{today}-{int(row['c']) + 1:03d}"


def next_prefixed_batch_no(conn, ingredient_id: int, prefix: str) -> str:
    """生成带前缀的批次号（盘盈批次等），保证同一食材内唯一。"""
    today = date.today().strftime("%Y%m%d")
    row = one(conn, """
        SELECT COUNT(*) AS c FROM stock_batch
        WHERE ingredient_id = ? AND batch_no LIKE ?
    """, (ingredient_id, f"{prefix}-%"))
    return f"{prefix}-{today}-{int(row['c']) + 1:02d}"


# ---------------- 流水 ----------------
def insert_tx(conn, ingredient_id: int, batch_id: int | None, tx_type: str,
              quantity: float, unit_price: float = 0.0, operator: str = "admin",
              note: str = "", reversal_of: int | None = None,
              ref_type: str = "", ref_id: int | None = None) -> int:
    cur = conn.execute("""
        INSERT INTO stock_transaction(ingredient_id, batch_id, tx_type, quantity,
                                      unit_price, operator, occurred_at, note,
                                      reversal_of, ref_type, ref_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (ingredient_id, batch_id, tx_type, round(quantity, 3),
          unit_price, operator, now(), note, reversal_of, ref_type, ref_id))
    return int(cur.lastrowid)


def list_tx(conn, ingredient_id: int, limit: int | None = None) -> list[sqlite3.Row]:
    """正序返回；limit=None 表示取全部（明细窗口需要完整历史才能算对余额）。"""
    sql = """
        SELECT * FROM stock_transaction WHERE ingredient_id = ?
        ORDER BY occurred_at, id
    """
    if limit is None:
        return all_(conn, sql, (ingredient_id,))
    return all_(conn, sql + " LIMIT ?", (ingredient_id, limit))


def get_tx(conn, tx_id: int) -> sqlite3.Row | None:
    return one(conn, "SELECT * FROM stock_transaction WHERE id = ?", (tx_id,))


# ---------------- 菜品 / 菜单 ----------------
def list_dishes(conn) -> list[sqlite3.Row]:
    return all_(conn, "SELECT * FROM dish WHERE is_active = 1 ORDER BY category, name")


def insert_dish(conn, name: str, category: str = "荤菜", sale_price: float = 0.0) -> int:
    cur = conn.execute(
        "INSERT INTO dish(name, category, sale_price) VALUES (?, ?, ?)",
        (name, category, sale_price))
    return int(cur.lastrowid)


def list_menus(conn, meal_type: str | None = None, keyword: str = "") -> list[sqlite3.Row]:
    """菜单列表：可按餐次分类筛选，keyword 匹配日期/自定义名称/标题。"""
    sql = """
        SELECT m.*,
               (SELECT COUNT(*) FROM menu_item mi WHERE mi.menu_id = m.id) AS item_count,
               (SELECT COALESCE(SUM(mi.planned_portions), 0) FROM menu_item mi
                WHERE mi.menu_id = m.id) AS portions,
               (SELECT MAX(version_no) FROM menu_version v WHERE v.menu_id = m.id)
                   AS last_version
        FROM menu m WHERE 1 = 1
    """
    params: list[Any] = []
    if meal_type:
        sql += " AND m.meal_type = ?"
        params.append(meal_type)
    if keyword:
        sql += """ AND (COALESCE(m.menu_date, '') LIKE ?
                     OR m.meal_label LIKE ? OR m.title LIKE ?)"""
        like = f"%{keyword}%"
        params.extend([like, like, like])
    sql += """ ORDER BY (m.menu_date IS NULL), m.menu_date DESC,
                       CASE m.meal_type WHEN 'breakfast' THEN 1
                            WHEN 'lunch' THEN 2 ELSE 3 END"""
    return all_(conn, sql, params)


def get_menu(conn, menu_id: int) -> sqlite3.Row | None:
    return one(conn, "SELECT * FROM menu WHERE id = ?", (menu_id,))


def insert_menu(conn, meal_type: str, menu_date: str | None = None,
                meal_label: str = "", title: str = "",
                created_by: str = "admin") -> int:
    cur = conn.execute("""
        INSERT INTO menu(menu_date, meal_type, meal_label, title, created_by)
        VALUES (?, ?, ?, ?, ?)
    """, (menu_date, meal_type, meal_label, title, created_by))
    return int(cur.lastrowid)


def find_menu(conn, menu_date: str, meal_type: str) -> sqlite3.Row | None:
    return one(conn, "SELECT * FROM menu WHERE menu_date = ? AND meal_type = ?",
               (menu_date, meal_type))


def set_menu_schedule(conn, menu_id: int, menu_date: str | None,
                      meal_label: str, title: str) -> None:
    conn.execute("UPDATE menu SET menu_date = ?, meal_label = ?, title = ? WHERE id = ?",
                 (menu_date, meal_label, title, menu_id))


def menus_by_date(conn, menu_date: str) -> list[sqlite3.Row]:
    return all_(conn, """
        SELECT * FROM menu WHERE menu_date = ?
        ORDER BY CASE meal_type WHEN 'breakfast' THEN 1
                                WHEN 'lunch' THEN 2 ELSE 3 END
    """, (menu_date,))


def set_menu_status(conn, menu_id: int, status: str) -> None:
    conn.execute("UPDATE menu SET status = ? WHERE id = ?", (status, menu_id))


def delete_menu(conn, menu_id: int) -> None:
    conn.execute("DELETE FROM menu WHERE id = ?", (menu_id,))


def list_menu_items(conn, menu_id: int) -> list[sqlite3.Row]:
    return all_(conn, """
        SELECT mi.*, d.name AS dish_name, d.allergen_tags, d.sale_price,
               d.image_path, d.description
        FROM menu_item mi JOIN dish d ON d.id = mi.dish_id
        WHERE mi.menu_id = ? ORDER BY mi.sort_order
    """, (menu_id,))


def add_menu_item(conn, menu_id: int, dish_id: int, portions: int, remark: str = "") -> int:
    row = one(conn, "SELECT COALESCE(MAX(sort_order), 0) AS m FROM menu_item WHERE menu_id = ?",
              (menu_id,))
    cur = conn.execute("""
        INSERT INTO menu_item(menu_id, dish_id, sort_order, planned_portions, remark)
        VALUES (?, ?, ?, ?, ?)
    """, (menu_id, dish_id, int(row["m"]) + 1, portions, remark))
    return int(cur.lastrowid)


def delete_menu_item(conn, item_id: int) -> None:
    conn.execute("DELETE FROM menu_item WHERE id = ?", (item_id,))


def max_version_no(conn, menu_id: int) -> int:
    row = one(conn, "SELECT COALESCE(MAX(version_no), 0) AS m FROM menu_version WHERE menu_id = ?",
              (menu_id,))
    return int(row["m"])


def latest_version(conn, menu_id: int) -> sqlite3.Row | None:
    return one(conn, """
        SELECT * FROM menu_version WHERE menu_id = ?
        ORDER BY version_no DESC LIMIT 1
    """, (menu_id,))


def insert_version(conn, menu_id: int, version_no: int, snapshot: str, status: str,
                   published_at: str | None, published_by: str, change_note: str,
                   based_on: int | None = None) -> int:
    cur = conn.execute("""
        INSERT INTO menu_version(menu_id, version_no, snapshot, status, published_at,
                                 published_by, change_note, based_on)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (menu_id, version_no, snapshot, status, published_at, published_by,
          change_note, based_on))
    return int(cur.lastrowid)


def archive_published(conn, menu_id: int) -> None:
    conn.execute(
        "UPDATE menu_version SET status = 'archived' WHERE menu_id = ? AND status = 'published'",
        (menu_id,))


def list_versions(conn, menu_id: int) -> list[sqlite3.Row]:
    return all_(conn, """
        SELECT * FROM menu_version WHERE menu_id = ? ORDER BY version_no DESC
    """, (menu_id,))


# ---------------- 菜品细节 / 配料 ----------------
def get_dish(conn, dish_id: int) -> sqlite3.Row | None:
    return one(conn, "SELECT * FROM dish WHERE id = ?", (dish_id,))


def list_dishes_full(conn) -> list[sqlite3.Row]:
    """菜品库列表：带配料条数与单份成本。"""
    return all_(conn, """
        SELECT d.*,
               (SELECT COUNT(*) FROM recipe_item r WHERE r.dish_id = d.id) AS recipe_count,
               ROUND(COALESCE(d.cost_price, 0), 2) AS cost
        FROM dish d WHERE d.is_active = 1
        ORDER BY d.category, d.name
    """)


def update_dish(conn, dish_id: int, name: str, category: str, sale_price: float,
                allergen_tags: str, description: str) -> None:
    conn.execute("""
        UPDATE dish SET name = ?, category = ?, sale_price = ?,
                        allergen_tags = ?, description = ?
        WHERE id = ?
    """, (name, category, sale_price, allergen_tags, description, dish_id))


def set_dish_image(conn, dish_id: int, path: str) -> None:
    conn.execute("UPDATE dish SET image_path = ? WHERE id = ?", (path, dish_id))


def deactivate_dish(conn, dish_id: int) -> None:
    conn.execute("UPDATE dish SET is_active = 0 WHERE id = ?", (dish_id,))


def list_recipe(conn, dish_id: int) -> list[sqlite3.Row]:
    return all_(conn, """
        SELECT r.*, i.name AS ingredient_name, i.unit, i.current_price,
               ROUND(r.net_weight / CASE WHEN r.yield_rate <= 0 THEN 1
                                         ELSE r.yield_rate END * i.current_price, 2)
                   AS line_cost
        FROM recipe_item r JOIN ingredient i ON i.id = r.ingredient_id
        WHERE r.dish_id = ? ORDER BY i.name
    """, (dish_id,))


def upsert_recipe(conn, dish_id: int, ingredient_id: int,
                  net_weight: float, yield_rate: float) -> None:
    conn.execute("""
        INSERT INTO recipe_item(dish_id, ingredient_id, net_weight, yield_rate)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(dish_id, ingredient_id)
        DO UPDATE SET net_weight = excluded.net_weight, yield_rate = excluded.yield_rate
    """, (dish_id, ingredient_id, net_weight, yield_rate))


def delete_recipe(conn, recipe_id: int) -> None:
    conn.execute("DELETE FROM recipe_item WHERE id = ?", (recipe_id,))


def dish_cost(conn, dish_id: int) -> float:
    row = one(conn, """
        SELECT ROUND(COALESCE(SUM(r.net_weight /
               CASE WHEN r.yield_rate <= 0 THEN 1 ELSE r.yield_rate END
               * i.current_price), 0), 2) AS c
        FROM recipe_item r JOIN ingredient i ON i.id = r.ingredient_id
        WHERE r.dish_id = ?
    """, (dish_id,))
    return float(row["c"])


def apply_dish_cost(conn, dish_id: int) -> float:
    cost = dish_cost(conn, dish_id)
    conn.execute("UPDATE dish SET cost_price = ? WHERE id = ?", (cost, dish_id))
    return cost


def menu_demand(conn, menu_id: int) -> list[sqlite3.Row]:
    return all_(conn, """
        SELECT i.id AS ingredient_id, i.name, i.unit,
               ROUND(SUM(mi.planned_portions * r.net_weight /
                   CASE WHEN r.yield_rate <= 0 THEN 1 ELSE r.yield_rate END), 3) AS demand,
               ROUND(COALESCE((SELECT SUM(t.quantity) FROM stock_transaction t
                               WHERE t.ingredient_id = i.id), 0), 3) AS balance
        FROM menu_item mi
        JOIN recipe_item r ON r.dish_id = mi.dish_id
        JOIN ingredient i ON i.id = r.ingredient_id
        WHERE mi.menu_id = ?
        GROUP BY i.id
        ORDER BY demand DESC
    """, (menu_id,))


def dishes_without_recipe(conn, menu_id: int) -> list[sqlite3.Row]:
    """菜单里没有维护配料的菜品——需求换算会漏掉它们。"""
    return all_(conn, """
        SELECT DISTINCT d.id, d.name FROM menu_item mi
        JOIN dish d ON d.id = mi.dish_id
        WHERE mi.menu_id = ?
          AND NOT EXISTS (SELECT 1 FROM recipe_item r WHERE r.dish_id = d.id)
    """, (menu_id,))


# ---------------- 部门 ----------------
def list_departments(conn, active_only: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM department"
    if active_only:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY is_active DESC, name"
    return all_(conn, sql)


def department_names(conn) -> list[str]:
    return [r["name"] for r in list_departments(conn, active_only=True)]


def find_department(conn, name: str) -> sqlite3.Row | None:
    return one(conn, "SELECT * FROM department WHERE name = ?", (name,))


def insert_department(conn, name: str, note: str = "") -> int:
    cur = conn.execute("INSERT INTO department(name, note) VALUES (?, ?)",
                       (name, note))
    return int(cur.lastrowid)


def update_department(conn, dept_id: int, name: str, note: str) -> None:
    conn.execute("UPDATE department SET name = ?, note = ? WHERE id = ?",
                 (name, note, dept_id))


def set_department_active(conn, dept_id: int, active: bool) -> None:
    conn.execute("UPDATE department SET is_active = ? WHERE id = ?",
                 (1 if active else 0, dept_id))


def count_departments(conn) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM department").fetchone()[0])


# ---------------- 统计 ----------------
def counts(conn) -> dict[str, int]:
    def n(sql: str, params: Sequence[Any] = ()) -> int:
        return int(conn.execute(sql, params).fetchone()[0])
    return {
        "ingredients": n("SELECT COUNT(*) FROM ingredient WHERE is_active = 1"),
        "dishes": n("SELECT COUNT(*) FROM dish WHERE is_active = 1"),
        "menus": n("SELECT COUNT(*) FROM menu"),
        "tx": n("SELECT COUNT(*) FROM stock_transaction"),
        "versions": n("SELECT COUNT(*) FROM menu_version"),
    }
