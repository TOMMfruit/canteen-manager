"""收支与工资：营业流水、支出流水、工资单，以及它们的汇总口径。

三张表各司其职：
    sale_record     营业收入，一行 = 某天某餐次某渠道的一笔（可精确到菜品）
    expense_record  支出，采购收货与工资发放都会自动回写一条，手工登记的记为「手工」
    payroll_record  工资单，同一个月同一人只有一份，重复生成只更新未发放的那份

口径统一在这里写死，页面、报表、仪表板都调同一批函数，不会各算各的。
"""
from __future__ import annotations

import sqlite3
from typing import Any, Sequence

SALE_CHANNELS = ("刷卡", "现金", "补贴", "包餐")
EXPENSE_CATEGORIES = ("食材采购", "水电燃气", "人工工资", "低值易耗",
                      "设备维修", "运输配送", "清洁消杀", "其他")
PAY_METHODS = ("转账", "现金", "微信", "支付宝")
EXPENSE_SOURCES = ("手工", "采购自动", "工资发放")
PAYROLL_STATUS = ("待发", "已发")
MEAL_LABELS = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐", "snack": "加餐"}


# ---------------------------------------------------------------- 收入
def insert_sale(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cur = conn.execute("""
        INSERT INTO sale_record(sale_date, meal_type, dish_id, dish_name, category,
                                portions, unit_price, amount, channel, operator, note)
        VALUES (:sale_date, :meal_type, :dish_id, :dish_name, :category,
                :portions, :unit_price, :amount, :channel, :operator, :note)
    """, data)
    return int(cur.lastrowid)


def get_sale(conn: sqlite3.Connection, sale_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sale_record WHERE id = ?", (sale_id,)).fetchone()


def delete_sale(conn: sqlite3.Connection, sale_id: int) -> None:
    conn.execute("DELETE FROM sale_record WHERE id = ?", (sale_id,))


def list_sales(conn: sqlite3.Connection, start: str = "", end: str = "",
               meal_type: str = "", channel: str = "", keyword: str = "",
               limit: int = 500) -> list[sqlite3.Row]:
    sql = "SELECT * FROM sale_record WHERE 1 = 1"
    params: list[Any] = []
    if start:
        sql += " AND sale_date >= ?"
        params.append(start)
    if end:
        sql += " AND sale_date <= ?"
        params.append(end)
    if meal_type:
        sql += " AND meal_type = ?"
        params.append(meal_type)
    if channel:
        sql += " AND channel = ?"
        params.append(channel)
    if keyword.strip():
        sql += " AND (dish_name LIKE ? OR note LIKE ? OR operator LIKE ?)"
        like = f"%{keyword.strip()}%"
        params.extend([like, like, like])
    sql += " ORDER BY sale_date DESC, id DESC LIMIT ?"
    params.append(int(limit))
    return conn.execute(sql, params).fetchall()


def sale_totals(conn: sqlite3.Connection, start: str, end: str) -> dict[str, float]:
    row = conn.execute("""
        SELECT COALESCE(SUM(amount), 0) AS amount,
               COALESCE(SUM(portions), 0) AS portions,
               COUNT(*) AS cnt
        FROM sale_record WHERE sale_date BETWEEN ? AND ?
    """, (start, end)).fetchone()
    portions = float(row["portions"] or 0)
    amount = float(row["amount"] or 0)
    return {"amount": round(amount, 2), "portions": int(portions),
            "count": int(row["cnt"] or 0),
            "avg_price": round(amount / portions, 2) if portions else 0.0}


def sales_by_meal(conn: sqlite3.Connection, start: str, end: str) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT meal_type, COALESCE(SUM(amount), 0) AS amount,
               COALESCE(SUM(portions), 0) AS portions
        FROM sale_record WHERE sale_date BETWEEN ? AND ?
        GROUP BY meal_type ORDER BY amount DESC
    """, (start, end)).fetchall()


def sales_by_channel(conn: sqlite3.Connection, start: str, end: str) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT channel, COALESCE(SUM(amount), 0) AS amount,
               COALESCE(SUM(portions), 0) AS portions
        FROM sale_record WHERE sale_date BETWEEN ? AND ?
        GROUP BY channel ORDER BY amount DESC
    """, (start, end)).fetchall()


# ---------------------------------------------------------------- 支出
def insert_expense(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cur = conn.execute("""
        INSERT INTO expense_record(expense_date, category, amount, payee, method,
                                   note, source, ref_type, ref_id, operator)
        VALUES (:expense_date, :category, :amount, :payee, :method,
                :note, :source, :ref_type, :ref_id, :operator)
    """, data)
    return int(cur.lastrowid)


def get_expense(conn: sqlite3.Connection, expense_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM expense_record WHERE id = ?",
                        (expense_id,)).fetchone()


def delete_expense(conn: sqlite3.Connection, expense_id: int) -> None:
    conn.execute("DELETE FROM expense_record WHERE id = ?", (expense_id,))


def find_expense_by_ref(conn: sqlite3.Connection, ref_type: str,
                        ref_id: int) -> sqlite3.Row | None:
    """防止同一张单据重复回写支出。"""
    return conn.execute("""
        SELECT * FROM expense_record WHERE ref_type = ? AND ref_id = ?
    """, (ref_type, ref_id)).fetchone()


def list_expenses(conn: sqlite3.Connection, start: str = "", end: str = "",
                  category: str = "", source: str = "", keyword: str = "",
                  limit: int = 500) -> list[sqlite3.Row]:
    sql = "SELECT * FROM expense_record WHERE 1 = 1"
    params: list[Any] = []
    if start:
        sql += " AND expense_date >= ?"
        params.append(start)
    if end:
        sql += " AND expense_date <= ?"
        params.append(end)
    if category:
        sql += " AND category = ?"
        params.append(category)
    if source:
        sql += " AND source = ?"
        params.append(source)
    if keyword.strip():
        sql += " AND (payee LIKE ? OR note LIKE ? OR category LIKE ?)"
        like = f"%{keyword.strip()}%"
        params.extend([like, like, like])
    sql += " ORDER BY expense_date DESC, id DESC LIMIT ?"
    params.append(int(limit))
    return conn.execute(sql, params).fetchall()


def expense_total(conn: sqlite3.Connection, start: str, end: str,
                  exclude: Sequence[str] = ()) -> float:
    sql = """SELECT COALESCE(SUM(amount), 0) AS a FROM expense_record
             WHERE expense_date BETWEEN ? AND ?"""
    params: list[Any] = [start, end]
    if exclude:
        marks = ",".join("?" * len(exclude))
        sql += f" AND category NOT IN ({marks})"
        params.extend(exclude)
    return round(float(conn.execute(sql, params).fetchone()["a"] or 0), 2)


def expenses_by_category(conn: sqlite3.Connection, start: str,
                         end: str) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT category, ROUND(SUM(amount), 2) AS amount, COUNT(*) AS cnt
        FROM expense_record WHERE expense_date BETWEEN ? AND ?
        GROUP BY category ORDER BY amount DESC
    """, (start, end)).fetchall()


# ---------------------------------------------------------------- 工资单
def list_payroll(conn: sqlite3.Connection, month: str = "",
                 status: str = "", keyword: str = "") -> list[sqlite3.Row]:
    sql = "SELECT * FROM payroll_record WHERE 1 = 1"
    params: list[Any] = []
    if month:
        sql += " AND month = ?"
        params.append(month)
    if status:
        sql += " AND status = ?"
        params.append(status)
    if keyword.strip():
        sql += " AND (emp_name LIKE ? OR dept LIKE ?)"
        like = f"%{keyword.strip()}%"
        params.extend([like, like])
    sql += " ORDER BY month DESC, dept, emp_name"
    return conn.execute(sql, params).fetchall()


def get_payroll(conn: sqlite3.Connection, month: str,
                employee_id: int) -> sqlite3.Row | None:
    return conn.execute("""
        SELECT * FROM payroll_record WHERE month = ? AND employee_id = ?
    """, (month, employee_id)).fetchone()


def get_payroll_by_id(conn: sqlite3.Connection, payroll_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM payroll_record WHERE id = ?",
                        (payroll_id,)).fetchone()


def upsert_payroll(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    """同月同人只留一份：已发的拒绝覆盖（服务层先挡），未发的按新值重算。"""
    conn.execute("""
        INSERT INTO payroll_record(month, employee_id, emp_name, dept, base_salary,
            post_allow, overtime_pay, bonus, attendance_deduct, insurance,
            other_deduct, gross, net, work_days, leave_days, absent_days,
            status, paid_at, operator, note)
        VALUES (:month, :employee_id, :emp_name, :dept, :base_salary,
            :post_allow, :overtime_pay, :bonus, :attendance_deduct, :insurance,
            :other_deduct, :gross, :net, :work_days, :leave_days, :absent_days,
            :status, :paid_at, :operator, :note)
        ON CONFLICT(month, employee_id) DO UPDATE SET
            emp_name = excluded.emp_name, dept = excluded.dept,
            base_salary = excluded.base_salary, post_allow = excluded.post_allow,
            overtime_pay = excluded.overtime_pay, bonus = excluded.bonus,
            attendance_deduct = excluded.attendance_deduct,
            insurance = excluded.insurance, other_deduct = excluded.other_deduct,
            gross = excluded.gross, net = excluded.net,
            work_days = excluded.work_days, leave_days = excluded.leave_days,
            absent_days = excluded.absent_days, operator = excluded.operator,
            note = excluded.note
    """, data)
    row = get_payroll(conn, data["month"], data["employee_id"])
    return int(row["id"])


def set_payroll_status(conn: sqlite3.Connection, payroll_id: int, status: str,
                       paid_at: str, operator: str) -> None:
    conn.execute("""
        UPDATE payroll_record SET status = ?, paid_at = ?, operator = ?
        WHERE id = ?
    """, (status, paid_at, operator, payroll_id))


def delete_payroll(conn: sqlite3.Connection, payroll_id: int) -> None:
    conn.execute("DELETE FROM payroll_record WHERE id = ?", (payroll_id,))


def payroll_months(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("""
        SELECT DISTINCT month FROM payroll_record ORDER BY month DESC
    """).fetchall()
    return [r["month"] for r in rows]


# ---------------------------------------------------------------- 汇总
def daily_summary(conn: sqlite3.Connection, start: str,
                  end: str) -> list[sqlite3.Row]:
    """按天合并收支：收入、食材成本、其他支出、工资、利润一次算清。

    用 UNION 先摊平成 (日期, 类型, 金额) 再透视，缺数据的那天也会出现。
    """
    return conn.execute("""
        WITH d AS (
            SELECT sale_date AS day FROM sale_record
             WHERE sale_date BETWEEN ? AND ?
            UNION
            SELECT expense_date FROM expense_record
             WHERE expense_date BETWEEN ? AND ?
        ),
        inc AS (SELECT sale_date AS day, SUM(amount) AS v FROM sale_record
                 WHERE sale_date BETWEEN ? AND ? GROUP BY sale_date),
        food AS (SELECT expense_date AS day, SUM(amount) AS v FROM expense_record
                 WHERE expense_date BETWEEN ? AND ?
                   AND category = '食材采购' GROUP BY expense_date),
        pay AS (SELECT expense_date AS day, SUM(amount) AS v FROM expense_record
                 WHERE expense_date BETWEEN ? AND ?
                   AND category = '人工工资' GROUP BY expense_date),
        oth AS (SELECT expense_date AS day, SUM(amount) AS v FROM expense_record
                 WHERE expense_date BETWEEN ? AND ?
                   AND category NOT IN ('食材采购','人工工资')
                 GROUP BY expense_date)
        SELECT d.day,
               ROUND(COALESCE(inc.v, 0), 2)  AS income,
               ROUND(COALESCE(food.v, 0), 2) AS food_cost,
               ROUND(COALESCE(pay.v, 0), 2)  AS payroll,
               ROUND(COALESCE(oth.v, 0), 2)  AS other_cost,
               ROUND(COALESCE(food.v, 0) + COALESCE(pay.v, 0)
                     + COALESCE(oth.v, 0), 2) AS expense,
               ROUND(COALESCE(inc.v, 0) - COALESCE(food.v, 0)
                     - COALESCE(pay.v, 0) - COALESCE(oth.v, 0), 2) AS profit
        FROM d
        LEFT JOIN inc  ON inc.day  = d.day
        LEFT JOIN food ON food.day = d.day
        LEFT JOIN pay  ON pay.day  = d.day
        LEFT JOIN oth  ON oth.day  = d.day
        ORDER BY d.day DESC
    """, (start, end) * 6).fetchall()


def monthly_summary(conn: sqlite3.Connection, months: int = 12) -> list[sqlite3.Row]:
    """按月汇总最近 N 个月：利润、毛利率、人均消费都算好，页面直接用。"""
    return conn.execute("""
        WITH d AS (
            SELECT substr(sale_date, 1, 7) AS ym FROM sale_record
            UNION
            SELECT substr(expense_date, 1, 7) FROM expense_record
        ),
        inc AS (SELECT substr(sale_date, 1, 7) AS ym, SUM(amount) AS v,
                       SUM(portions) AS p FROM sale_record GROUP BY ym),
        food AS (SELECT substr(expense_date, 1, 7) AS ym, SUM(amount) AS v
                 FROM expense_record WHERE category = '食材采购' GROUP BY ym),
        pay AS (SELECT substr(expense_date, 1, 7) AS ym, SUM(amount) AS v
                FROM expense_record WHERE category = '人工工资' GROUP BY ym),
        oth AS (SELECT substr(expense_date, 1, 7) AS ym, SUM(amount) AS v
                FROM expense_record WHERE category NOT IN ('食材采购','人工工资')
                GROUP BY ym)
        SELECT d.ym,
               ROUND(COALESCE(inc.v, 0), 2)  AS income,
               ROUND(COALESCE(food.v, 0), 2) AS food_cost,
               ROUND(COALESCE(pay.v, 0), 2)  AS payroll,
               ROUND(COALESCE(oth.v, 0), 2)  AS other_cost,
               ROUND(COALESCE(food.v, 0) + COALESCE(pay.v, 0)
                     + COALESCE(oth.v, 0), 2) AS expense,
               ROUND(COALESCE(inc.v, 0) - COALESCE(food.v, 0)
                     - COALESCE(pay.v, 0) - COALESCE(oth.v, 0), 2) AS profit,
               COALESCE(inc.p, 0) AS portions
        FROM d
        LEFT JOIN inc  ON inc.ym  = d.ym
        LEFT JOIN food ON food.ym = d.ym
        LEFT JOIN pay  ON pay.ym  = d.ym
        LEFT JOIN oth  ON oth.ym  = d.ym
        ORDER BY d.ym DESC LIMIT ?
    """, (int(months),)).fetchall()


def dish_sales_rank(conn: sqlite3.Connection, start: str, end: str,
                    limit: int = 60) -> list[sqlite3.Row]:
    """菜品销量排行：带单份成本、毛利、毛利率，直接能判断该多做什么。"""
    return conn.execute("""
        SELECT COALESCE(NULLIF(s.dish_name, ''), d.name, '（未指定菜品）') AS name,
               s.dish_id,
               s.category,
               COALESCE(d.sale_price, 0) AS sale_price,
               COALESCE(d.cost_price, 0) AS cost_price,
               SUM(s.portions) AS portions,
               ROUND(SUM(s.amount), 2) AS amount,
               ROUND(SUM(s.portions) * COALESCE(d.cost_price, 0), 2) AS cost,
               ROUND(SUM(s.amount) - SUM(s.portions) * COALESCE(d.cost_price, 0),
                     2) AS gross,
               COUNT(*) AS times
        FROM sale_record s
        LEFT JOIN dish d ON d.id = s.dish_id
        WHERE s.sale_date BETWEEN ? AND ?
        GROUP BY COALESCE(s.dish_id, 0), name
        ORDER BY portions DESC, amount DESC LIMIT ?
    """, (start, end, int(limit))).fetchall()


def dish_popularity(conn: sqlite3.Connection, days: int = 30) -> dict[int, dict[str, float]]:
    """近 N 天每个菜品的销量与出现天数 —— 智能配餐打分用。"""
    rows = conn.execute("""
        SELECT dish_id, SUM(portions) AS portions, COUNT(DISTINCT sale_date) AS days,
               ROUND(SUM(amount), 2) AS amount
        FROM sale_record
        WHERE dish_id IS NOT NULL
          AND sale_date >= date('now', 'localtime', ?)
        GROUP BY dish_id
    """, (f"-{int(days)} day",)).fetchall()
    return {int(r["dish_id"]): {"portions": float(r["portions"] or 0),
                                "days": float(r["days"] or 0),
                                "amount": float(r["amount"] or 0)}
            for r in rows}


def ingredient_usage_from_sales(conn: sqlite3.Connection, days: int = 30
                                ) -> dict[int, float]:
    """按销量反推配料耗用：卖了多少份 × 每份净用量 ÷ 出成率。

    出库可能记在部门或整批上，销量反推是另一条独立口径，
    两条口径互相印证，采购建议才敢加量。
    """
    rows = conn.execute("""
        SELECT r.ingredient_id,
               SUM(s.portions * r.net_weight
                   / CASE WHEN r.yield_rate <= 0 THEN 1 ELSE r.yield_rate END) AS used
        FROM sale_record s
        JOIN recipe_item r ON r.dish_id = s.dish_id
        WHERE s.dish_id IS NOT NULL
          AND s.sale_date >= date('now', 'localtime', ?)
        GROUP BY r.ingredient_id
    """, (f"-{int(days)} day",)).fetchall()
    return {int(r["ingredient_id"]): round(float(r["used"] or 0), 3) for r in rows}


def ingredient_purchase_stats(conn: sqlite3.Connection, start: str, end: str
                              ) -> list[sqlite3.Row]:
    """买过多少：入库批次按食材汇总数量、金额、次数、最近一次进价。"""
    return conn.execute("""
        SELECT i.id AS ingredient_id, i.name, i.unit, i.category,
               ROUND(SUM(b.quantity_in), 3) AS qty,
               ROUND(SUM(b.quantity_in * b.unit_price), 2) AS amount,
               COUNT(*) AS batches,
               ROUND(MAX(b.unit_price), 4) AS last_price,
               MAX(date(b.production_date)) AS last_date
        FROM stock_batch b JOIN ingredient i ON i.id = b.ingredient_id
        WHERE date(b.created_at) BETWEEN ? AND ?
        GROUP BY i.id ORDER BY amount DESC
    """, (start, end)).fetchall()


def sale_days(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(DISTINCT sale_date) AS c FROM sale_record").fetchone()
    return int(row["c"] or 0)
