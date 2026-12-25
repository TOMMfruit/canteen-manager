"""供应商与采购：资质、报价、评价；申请 → 审批 → 订单 → 收货 → 查验 → 退货。"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any, Sequence

from core.data import generic

REQUEST_STATUS = ("草稿", "待审批", "已批准", "已驳回", "已下单", "已关闭")
ORDER_STATUS = ("待收货", "部分收货", "已完成", "已取消")

# 食材分类 → 供应商供货类别。老账里的批次只写了「期初盘点 / 早市」这种来源，
# 认不出是哪家送的，就按「这类货一般从谁家进」落到对应供应商名下；
# 用户在供应商档案里改了类别，这里的对应关系会自动跟着走。
CATEGORY_TO_SUPPLY = {
    "蔬菜": "蔬菜", "水果": "水果", "肉类": "肉类", "水产": "水产",
    "米面粮油": "米面粮油", "调料": "调料", "干货": "干货",
    "豆制品": "豆制品", "蛋奶": "蛋奶", "其他": "综合",
}
# 对口的供应商还没建档时，按这个顺序退而求其次，总比「没有供货来源」强
CATEGORY_FALLBACK = ("综合", "米面粮油", "蔬菜")


# ---------------------------------------------------------------- 供应商
def list_suppliers(conn: sqlite3.Connection, keyword: str = "",
                   active_only: bool = False) -> list[sqlite3.Row]:
    sql = """
        SELECT s.*,
               (SELECT COUNT(*) FROM supplier_cert c WHERE c.supplier_id = s.id)
                   AS cert_count,
               (SELECT MIN(c.expire_date) FROM supplier_cert c
                WHERE c.supplier_id = s.id AND c.expire_date >= date('now','localtime'))
                   AS nearest_cert,
               (SELECT COUNT(*) FROM purchase_order o WHERE o.supplier_id = s.id)
                   AS order_count,
               (SELECT COUNT(DISTINCT p.ingredient_id) FROM supplier_price p
                WHERE p.supplier_id = s.id) AS ingredient_count,
               (SELECT ROUND(COALESCE(SUM(r.total_amount), 0), 2)
                FROM receiving r JOIN purchase_order o ON o.id = r.order_id
                WHERE o.supplier_id = s.id) AS purchase_amount
        FROM supplier s WHERE 1 = 1
    """
    params: list[Any] = []
    if active_only:
        sql += " AND s.is_active = 1"
    if keyword:
        sql += " AND (s.name LIKE ? OR s.contact LIKE ? OR s.category LIKE ?)"
        like = f"%{keyword}%"
        params.extend([like, like, like])
    sql += " ORDER BY s.is_active DESC, s.name"
    return conn.execute(sql, params).fetchall()


def get_supplier(conn: sqlite3.Connection, supplier_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM supplier WHERE id = ?", (supplier_id,)).fetchone()


def find_supplier(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM supplier WHERE name = ?", (name,)).fetchone()


def supplier_options(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    return [(int(r["id"]), r["name"]) for r in conn.execute(
        "SELECT id, name FROM supplier WHERE is_active = 1 ORDER BY name")]


def insert_supplier(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cols = ("name", "category", "contact", "phone", "address", "credit_code",
            "contract_no", "contract_start", "contract_end", "rating", "note")
    payload = {k: data.get(k, "") for k in cols}
    cur = conn.execute(
        f"INSERT INTO supplier({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
        [payload[k] for k in cols])
    return int(cur.lastrowid)


def update_supplier(conn: sqlite3.Connection, supplier_id: int,
                    data: dict[str, Any]) -> None:
    cols = ("name", "category", "contact", "phone", "address", "credit_code",
            "contract_no", "contract_start", "contract_end", "rating", "note")
    conn.execute(f"UPDATE supplier SET {', '.join(f'{k} = ?' for k in cols)} "
                 "WHERE id = ?",
                 [data.get(k, "") for k in cols] + [supplier_id])


def set_supplier_active(conn: sqlite3.Connection, supplier_id: int, active: bool) -> None:
    conn.execute("UPDATE supplier SET is_active = ? WHERE id = ?",
                 (1 if active else 0, supplier_id))


def supplier_certs(conn: sqlite3.Connection, supplier_id: int) -> list[sqlite3.Row]:
    return generic.list_rows(conn, "supplier_cert", fk="supplier_id",
                             parent_id=supplier_id, order="expire_date")


def supplier_prices(conn: sqlite3.Connection, supplier_id: int) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT p.*, i.name AS ingredient_name, i.unit
        FROM supplier_price p JOIN ingredient i ON i.id = p.ingredient_id
        WHERE p.supplier_id = ? ORDER BY p.quote_date DESC, i.name
    """, (supplier_id,)).fetchall()


def supplier_reviews(conn: sqlite3.Connection, supplier_id: int) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT *, ROUND((quality + delivery + service) / 3.0, 2) AS avg_score
        FROM supplier_review WHERE supplier_id = ?
        ORDER BY review_date DESC, id DESC
    """, (supplier_id,)).fetchall()


def certs_expiring(conn: sqlite3.Connection, days: int = 30) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT c.*, s.name AS supplier_name,
               CAST(julianday(c.expire_date) - julianday(date('now','localtime'))
                    AS INTEGER) AS days_left
        FROM supplier_cert c JOIN supplier s ON s.id = c.supplier_id
        WHERE s.is_active = 1
          AND julianday(c.expire_date) - julianday(date('now','localtime')) <= ?
        ORDER BY c.expire_date
    """, (days,)).fetchall()


def contracts_expiring(conn: sqlite3.Connection, days: int = 30) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT *, CAST(julianday(contract_end) - julianday(date('now','localtime'))
                       AS INTEGER) AS days_left
        FROM supplier
        WHERE is_active = 1 AND contract_end IS NOT NULL AND contract_end <> ''
          AND julianday(contract_end) - julianday(date('now','localtime')) <= ?
        ORDER BY contract_end
    """, (days,)).fetchall()


def price_history(conn: sqlite3.Connection, ingredient_id: int,
                  limit: int = 30) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT p.*, s.name AS supplier_name, i.unit
        FROM supplier_price p
        JOIN supplier s ON s.id = p.supplier_id
        JOIN ingredient i ON i.id = p.ingredient_id
        WHERE p.ingredient_id = ? ORDER BY p.quote_date DESC LIMIT ?
    """, (ingredient_id, limit)).fetchall()


# ---------------------------------------------------------------- 供货清单
def record_quote(conn: sqlite3.Connection, supplier_id: int, ingredient_id: int,
                 price: float, quote_date: str, note: str = "") -> int | None:
    """写一条报价。同一天同一种食材只留一条，价格变了就改当天那条。"""
    if price is None or float(price) <= 0:
        return None
    row = conn.execute("""
        SELECT id, price FROM supplier_price
        WHERE supplier_id = ? AND ingredient_id = ? AND quote_date = ?
    """, (supplier_id, ingredient_id, quote_date)).fetchone()
    if row is not None:
        if abs(float(row["price"]) - float(price)) < 0.005:
            return int(row["id"])
        conn.execute("UPDATE supplier_price SET price = ?, note = ? WHERE id = ?",
                     (round(float(price), 4), note, int(row["id"])))
        return int(row["id"])
    cur = conn.execute("""
        INSERT INTO supplier_price(supplier_id, ingredient_id, price, quote_date, note)
        VALUES (?, ?, ?, ?, ?)
    """, (supplier_id, ingredient_id, round(float(price), 4), quote_date, note))
    return int(cur.lastrowid)


def _purchase_history(conn: sqlite3.Connection, supplier_id: int) -> dict[int, dict]:
    """这家供应商的真实进货：按食材汇总数量、金额、最后一次进价与日期。"""
    rows = conn.execute("""
        SELECT t.ingredient_id AS gid,
               ROUND(SUM(t.quantity), 3) AS qty,
               ROUND(SUM(t.quantity * t.unit_price), 2) AS amount,
               MAX(t.occurred_at) AS last_at
        FROM stock_transaction t
        JOIN stock_batch b ON b.id = t.batch_id
        WHERE b.supplier_id = ? AND t.tx_type = 'in'
        GROUP BY t.ingredient_id
    """, (supplier_id,)).fetchall()
    history: dict[int, dict] = {}
    for row in rows:
        gid = int(row["gid"])
        last = conn.execute("""
            SELECT t.unit_price, t.occurred_at FROM stock_transaction t
            JOIN stock_batch b ON b.id = t.batch_id
            WHERE b.supplier_id = ? AND t.ingredient_id = ? AND t.tx_type = 'in'
            ORDER BY t.occurred_at DESC, t.id DESC LIMIT 1
        """, (supplier_id, gid)).fetchone()
        history[gid] = {"qty": float(row["qty"] or 0),
                        "amount": float(row["amount"] or 0),
                        "last_at": row["last_at"] or "",
                        "last_price": float(last["unit_price"]) if last else 0.0}
    return history


def supplier_ingredients(conn: sqlite3.Connection,
                         supplier_id: int) -> list[dict]:
    """这家供应商供哪些食材：报价表与实际进货合并成一张清单。

    只看报价会漏掉「进过货但没录报价」的老账；
    只看进货又看不到「报了价还没下单」的新品。两边并起来才完整。
    """
    history = _purchase_history(conn, supplier_id)
    quotes = {
        int(r["ingredient_id"]): r for r in conn.execute("""
            SELECT p.ingredient_id, p.price, p.quote_date FROM supplier_price p
            WHERE p.supplier_id = ?
              AND p.id = (SELECT MAX(x.id) FROM supplier_price x
                          WHERE x.supplier_id = p.supplier_id
                            AND x.ingredient_id = p.ingredient_id
                          ORDER BY x.quote_date DESC, x.id DESC)
        """, (supplier_id,)).fetchall()}
    gids = set(history) | set(quotes)
    if not gids:
        return []
    marks = ",".join("?" for _ in gids)
    items = conn.execute(f"""
        SELECT id, name, category, unit, current_price FROM ingredient
        WHERE id IN ({marks})""", tuple(gids)).fetchall()
    out = []
    for row in items:
        gid = int(row["id"])
        hist = history.get(gid, {})
        quote = quotes.get(gid)
        out.append({
            "ingredient_id": gid, "name": str(row["name"]),
            "category": str(row["category"]), "unit": str(row["unit"]),
            "current_price": float(row["current_price"] or 0),
            "quote_price": float(quote["price"]) if quote else 0.0,
            "quote_date": str(quote["quote_date"]) if quote else "",
            "qty": float(hist.get("qty", 0.0)),
            "amount": float(hist.get("amount", 0.0)),
            "last_price": float(hist.get("last_price", 0.0)),
            "last_at": str(hist.get("last_at", ""))[:10],
        })
    out.sort(key=lambda r: (-r["amount"], -r["qty"], r["name"]))
    return out


def supplier_map(conn: sqlite3.Connection) -> dict[str, int]:
    """供货类别 → 供应商 id（同类只取第一个在用的，避免同类别重复建档时抢单）。"""
    out: dict[str, int] = {}
    for row in conn.execute("""
            SELECT id, category FROM supplier
            WHERE is_active = 1 ORDER BY id"""):
        out.setdefault(str(row["category"] or "综合"), int(row["id"]))
    return out


def resolve_supplier_id(conn: sqlite3.Connection, name: str = "",
                        supplier_id: int | None = None,
                        ingredient_id: int | None = None) -> int | None:
    """认供应商：先看外键，再按名字对上档案，最后按食材类别兜底。"""
    if supplier_id:
        row = conn.execute("SELECT id FROM supplier WHERE id = ?",
                           (int(supplier_id),)).fetchone()
        if row is not None:
            return int(row["id"])
    text = (name or "").strip()
    if text:
        row = conn.execute("SELECT id FROM supplier WHERE name = ?",
                           (text,)).fetchone()
        if row is not None:
            return int(row["id"])
    if ingredient_id:
        row = conn.execute("SELECT category FROM ingredient WHERE id = ?",
                           (int(ingredient_id),)).fetchone()
        if row is not None:
            return supplier_for_category(conn, str(row["category"]))
    return None


def supplier_for_category(conn: sqlite3.Connection,
                          category: str) -> int | None:
    """按食材分类找主供应商：先找对口类别，再退到综合 / 粮油 / 蔬菜。

    分类越细，越容易「这类的供应商还没建档」；一刀切返回 None 会让
    入库记价、供货表全部空着，所以留了退路。
    """
    mapping = supplier_map(conn)
    key = CATEGORY_TO_SUPPLY.get(str(category or ""), "综合")
    if key in mapping:
        return mapping[key]
    for fallback in CATEGORY_FALLBACK:
        if fallback in mapping:
            return mapping[fallback]
    return next(iter(mapping.values()), None)


def record_intake_quote(conn: sqlite3.Connection, ingredient_id: int, price: float,
                        supplier: str = "", supplier_id: int | None = None,
                        when: str = "", note: str = "进货自动记价") -> int | None:
    """入库即写报价：进价不再靠人另外录一遍。认不出供应商就不写，不臆造。"""
    sid = resolve_supplier_id(conn, supplier, supplier_id, None)
    if sid is None:
        return None
    day = (when or "")[:10]
    if not day:
        row = conn.execute("SELECT date('now','localtime') AS d").fetchone()
        day = str(row["d"])
    return record_quote(conn, sid, int(ingredient_id), float(price or 0), day, note)


def ingredient_suppliers(conn: sqlite3.Connection, ingredient_id: int) -> list[dict]:
    """一种食材的供货来源：报价（谁供过） + 实际进货（谁真送过）。

    只认档案里的供应商。批次上那些「期初盘点 / 早市 / 开学首批」是历史备注，
    不是供货商，混进来会让比价表多出几行假公司，所以按 supplier_id 落库过滤。
    """
    quotes = {int(r["supplier_id"]): r for r in conn.execute("""
        SELECT p.supplier_id, p.price, p.quote_date FROM supplier_price p
        WHERE p.ingredient_id = ?
          AND p.id = (SELECT MAX(x.id) FROM supplier_price x
                      WHERE x.ingredient_id = p.ingredient_id
                        AND x.supplier_id = p.supplier_id
                      ORDER BY x.quote_date DESC, x.id DESC)
    """, (ingredient_id,)).fetchall()}
    hist_rows = conn.execute("""
        SELECT b.supplier_id AS sid, ROUND(SUM(t.quantity), 3) AS qty,
               ROUND(SUM(t.quantity * t.unit_price), 2) AS amount,
               MAX(t.occurred_at) AS last_at
        FROM stock_transaction t
        JOIN stock_batch b ON b.id = t.batch_id
        WHERE t.ingredient_id = ? AND t.tx_type = 'in'
          AND b.supplier_id IS NOT NULL
        GROUP BY b.supplier_id
    """, (ingredient_id,)).fetchall()
    history = {int(r["sid"]): r for r in hist_rows}

    ids = set(quotes) | set(history)
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    names = {int(r["id"]): (str(r["name"]), bool(r["is_active"]), str(r["category"]))
             for r in conn.execute(
                 f"SELECT id, name, is_active, category FROM supplier "
                 f"WHERE id IN ({marks})", tuple(ids))}
    best = max((float(r["amount"] or 0) for r in history.values()), default=0.0)
    out = []
    for sid in ids:
        name, active, category = names.get(sid, ("—", True, ""))
        hist = history.get(sid)
        quote = quotes.get(sid)
        amount = float(hist["amount"] or 0) if hist else 0.0
        out.append({
            "supplier_id": sid, "name": name, "category": category,
            "active": active,
            "qty": float(hist["qty"] or 0) if hist else 0.0,
            "amount": amount,
            "last_at": str(hist["last_at"] or "")[:10] if hist else "",
            "quote_price": float(quote["price"]) if quote else 0.0,
            "quote_date": str(quote["quote_date"]) if quote else "",
            # 供货状态：真送过货的标「已供货」，只有报价的标「仅报价」
            "state": "已供货" if hist else "仅报价",
            "primary": bool(hist) and abs(amount - best) < 0.005,
        })
    out.sort(key=lambda r: (0 if r["qty"] else 1, -r["amount"], r["name"]))
    return out


# ---------------------------------------------------------------- 单据号
def _next_no(conn: sqlite3.Connection, table: str, column: str, prefix: str) -> str:
    today = date.today().strftime("%Y%m%d")
    row = conn.execute(
        f"SELECT COUNT(*) AS c FROM {table} WHERE {column} LIKE ?",
        (f"{prefix}{today}%",)).fetchone()
    return f"{prefix}{today}{int(row['c']) + 1:03d}"


def next_req_no(conn: sqlite3.Connection) -> str:
    return _next_no(conn, "purchase_request", "req_no", "PR")


def next_po_no(conn: sqlite3.Connection) -> str:
    return _next_no(conn, "purchase_order", "po_no", "PO")


def next_receive_no(conn: sqlite3.Connection) -> str:
    return _next_no(conn, "receiving", "receive_no", "RC")


def next_return_no(conn: sqlite3.Connection) -> str:
    return _next_no(conn, "purchase_return", "return_no", "RT")


# ---------------------------------------------------------------- 采购申请
def list_requests(conn: sqlite3.Connection, status: str = "",
                  keyword: str = "") -> list[sqlite3.Row]:
    sql = """
        SELECT r.*,
               (SELECT COUNT(*) FROM purchase_request_item i WHERE i.request_id = r.id)
                   AS item_count,
               (SELECT COUNT(*) FROM purchase_order o WHERE o.request_id = r.id)
                   AS order_count
        FROM purchase_request r WHERE 1 = 1
    """
    params: list[Any] = []
    if status:
        sql += " AND r.status = ?"
        params.append(status)
    if keyword:
        sql += " AND (r.req_no LIKE ? OR r.dept LIKE ? OR r.requester LIKE ?)"
        like = f"%{keyword}%"
        params.extend([like, like, like])
    sql += " ORDER BY r.req_date DESC, r.id DESC"
    return conn.execute(sql, params).fetchall()


def get_request(conn: sqlite3.Connection, request_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM purchase_request WHERE id = ?",
                        (request_id,)).fetchone()


def request_items(conn: sqlite3.Connection, request_id: int) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT i.*, g.name AS ingredient_name, g.unit,
               ROUND(i.qty * i.unit_price, 2) AS amount
        FROM purchase_request_item i JOIN ingredient g ON g.id = i.ingredient_id
        WHERE i.request_id = ? ORDER BY g.name
    """, (request_id,)).fetchall()


def insert_request(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cols = ("req_no", "req_date", "dept", "requester", "need_date", "status",
            "reason", "total_amount")
    cur = conn.execute(
        f"INSERT INTO purchase_request({', '.join(cols)}) "
        f"VALUES ({', '.join('?' for _ in cols)})",
        [data.get(k, "") for k in cols])
    return int(cur.lastrowid)


def insert_request_item(conn: sqlite3.Connection, request_id: int, ingredient_id: int,
                        qty: float, unit_price: float = 0, note: str = "") -> int:
    cur = conn.execute("""
        INSERT INTO purchase_request_item(request_id, ingredient_id, qty, unit_price, note)
        VALUES (?, ?, ?, ?, ?)
    """, (request_id, ingredient_id, qty, unit_price, note))
    return int(cur.lastrowid)


def update_request_status(conn: sqlite3.Connection, request_id: int, status: str,
                          approver: str = "", approved_at: str = "",
                          approve_note: str = "") -> None:
    conn.execute("""
        UPDATE purchase_request SET status = ?, approver = ?, approved_at = ?,
                                    approve_note = ?
        WHERE id = ?
    """, (status, approver, approved_at, approve_note, request_id))


def update_request_total(conn: sqlite3.Connection, request_id: int) -> float:
    row = conn.execute("""
        SELECT ROUND(COALESCE(SUM(qty * unit_price), 0), 2) AS s
        FROM purchase_request_item WHERE request_id = ?
    """, (request_id,)).fetchone()
    conn.execute("UPDATE purchase_request SET total_amount = ? WHERE id = ?",
                 (row["s"], request_id))
    return float(row["s"])


# ---------------------------------------------------------------- 采购订单
def list_orders(conn: sqlite3.Connection, status: str = "",
                keyword: str = "") -> list[sqlite3.Row]:
    sql = """
        SELECT o.*, s.name AS supplier_name,
               (SELECT COUNT(*) FROM purchase_order_item i WHERE i.order_id = o.id)
                   AS item_count,
               (SELECT ROUND(COALESCE(SUM(i.qty), 0), 3) FROM purchase_order_item i
                WHERE i.order_id = o.id) AS total_qty,
               (SELECT ROUND(COALESCE(SUM(i.received_qty), 0), 3)
                FROM purchase_order_item i WHERE i.order_id = o.id) AS received_qty
        FROM purchase_order o JOIN supplier s ON s.id = o.supplier_id
        WHERE 1 = 1
    """
    params: list[Any] = []
    if status:
        sql += " AND o.status = ?"
        params.append(status)
    if keyword:
        sql += " AND (o.po_no LIKE ? OR s.name LIKE ?)"
        like = f"%{keyword}%"
        params.extend([like, like])
    sql += " ORDER BY o.order_date DESC, o.id DESC"
    return conn.execute(sql, params).fetchall()


def get_order(conn: sqlite3.Connection, order_id: int) -> sqlite3.Row | None:
    return conn.execute("""
        SELECT o.*, s.name AS supplier_name FROM purchase_order o
        JOIN supplier s ON s.id = o.supplier_id WHERE o.id = ?
    """, (order_id,)).fetchone()


def order_items(conn: sqlite3.Connection, order_id: int) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT i.*, g.name AS ingredient_name, g.unit,
               ROUND(i.qty - i.received_qty, 3) AS pending,
               ROUND(i.qty * i.unit_price, 2) AS amount
        FROM purchase_order_item i JOIN ingredient g ON g.id = i.ingredient_id
        WHERE i.order_id = ? ORDER BY g.name
    """, (order_id,)).fetchall()


def insert_order(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cols = ("po_no", "supplier_id", "request_id", "order_date", "expect_date",
            "status", "total_amount", "buyer", "note")
    cur = conn.execute(
        f"INSERT INTO purchase_order({', '.join(cols)}) "
        f"VALUES ({', '.join('?' for _ in cols)})",
        [data.get(k) for k in cols])
    return int(cur.lastrowid)


def insert_order_item(conn: sqlite3.Connection, order_id: int, ingredient_id: int,
                      qty: float, unit_price: float = 0, note: str = "") -> int:
    cur = conn.execute("""
        INSERT INTO purchase_order_item(order_id, ingredient_id, qty, unit_price, note)
        VALUES (?, ?, ?, ?, ?)
    """, (order_id, ingredient_id, qty, unit_price, note))
    return int(cur.lastrowid)


def add_received_qty(conn: sqlite3.Connection, order_item_id: int, qty: float) -> None:
    conn.execute("""
        UPDATE purchase_order_item SET received_qty = ROUND(received_qty + ?, 3)
        WHERE id = ?
    """, (qty, order_item_id))


def update_order_status(conn: sqlite3.Connection, order_id: int, status: str) -> None:
    conn.execute("UPDATE purchase_order SET status = ? WHERE id = ?", (status, order_id))


def update_order_total(conn: sqlite3.Connection, order_id: int) -> float:
    row = conn.execute("""
        SELECT ROUND(COALESCE(SUM(qty * unit_price), 0), 2) AS s
        FROM purchase_order_item WHERE order_id = ?
    """, (order_id,)).fetchone()
    conn.execute("UPDATE purchase_order SET total_amount = ? WHERE id = ?",
                 (row["s"], order_id))
    return float(row["s"])


# ---------------------------------------------------------------- 收货 / 查验
def insert_receiving(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cols = ("receive_no", "order_id", "receive_date", "warehouse_id", "receiver",
            "inspector", "status", "total_amount", "cert_ok", "bill_no", "note")
    cur = conn.execute(
        f"INSERT INTO receiving({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
        [data.get(k) for k in cols])
    return int(cur.lastrowid)


def insert_receiving_item(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cols = ("receiving_id", "order_item_id", "ingredient_id", "qty", "unit_price",
            "batch_id", "production_date", "expire_date", "ok", "note")
    cur = conn.execute(
        f"INSERT INTO receiving_item({', '.join(cols)}) "
        f"VALUES ({', '.join('?' for _ in cols)})",
        [data.get(k) for k in cols])
    return int(cur.lastrowid)


def list_receivings(conn: sqlite3.Connection, keyword: str = "",
                    limit: int = 200) -> list[sqlite3.Row]:
    sql = """
        SELECT r.*, s.name AS supplier_name, o.po_no, w.name AS warehouse_name,
               (SELECT COUNT(*) FROM receiving_item i WHERE i.receiving_id = r.id)
                   AS item_count
        FROM receiving r
        LEFT JOIN purchase_order o ON o.id = r.order_id
        LEFT JOIN supplier s ON s.id = o.supplier_id
        LEFT JOIN warehouse w ON w.id = r.warehouse_id
        WHERE 1 = 1
    """
    params: list[Any] = []
    if keyword:
        sql += " AND (r.receive_no LIKE ? OR r.bill_no LIKE ? OR s.name LIKE ?)"
        like = f"%{keyword}%"
        params.extend([like, like, like])
    sql += " ORDER BY r.receive_date DESC, r.id DESC LIMIT ?"
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def receiving_items(conn: sqlite3.Connection, receiving_id: int) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT i.*, g.name AS ingredient_name, g.unit, b.batch_no
        FROM receiving_item i
        JOIN ingredient g ON g.id = i.ingredient_id
        LEFT JOIN stock_batch b ON b.id = i.batch_id
        WHERE i.receiving_id = ? ORDER BY g.name
    """, (receiving_id,)).fetchall()


def get_receiving(conn: sqlite3.Connection, receiving_id: int) -> sqlite3.Row | None:
    return conn.execute("""
        SELECT r.*, s.name AS supplier_name, s.id AS supplier_id, o.po_no,
               w.name AS warehouse_name
        FROM receiving r
        LEFT JOIN purchase_order o ON o.id = r.order_id
        LEFT JOIN supplier s ON s.id = o.supplier_id
        LEFT JOIN warehouse w ON w.id = r.warehouse_id
        WHERE r.id = ?
    """, (receiving_id,)).fetchone()


# ---------------------------------------------------------------- 退货
def insert_return(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cols = ("return_no", "receiving_id", "supplier_id", "return_date",
            "ingredient_id", "batch_id", "qty", "amount", "reason", "handler")
    cur = conn.execute(
        f"INSERT INTO purchase_return({', '.join(cols)}) "
        f"VALUES ({', '.join('?' for _ in cols)})",
        [data.get(k) for k in cols])
    return int(cur.lastrowid)


def list_returns(conn: sqlite3.Connection, limit: int = 100) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT r.*, g.name AS ingredient_name, g.unit, s.name AS supplier_name,
               b.batch_no
        FROM purchase_return r
        JOIN ingredient g ON g.id = r.ingredient_id
        LEFT JOIN supplier s ON s.id = r.supplier_id
        LEFT JOIN stock_batch b ON b.id = r.batch_id
        ORDER BY r.return_date DESC, r.id DESC LIMIT ?
    """, (limit,)).fetchall()


# ---------------------------------------------------------------- 统计
def purchase_by_supplier(conn: sqlite3.Connection, start: str, end: str) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT s.name AS supplier, COUNT(DISTINCT r.id) AS bills,
               ROUND(SUM(r.total_amount), 2) AS amount
        FROM receiving r
        JOIN purchase_order o ON o.id = r.order_id
        JOIN supplier s ON s.id = o.supplier_id
        WHERE r.receive_date BETWEEN ? AND ?
        GROUP BY s.id ORDER BY amount DESC
    """, (start, end)).fetchall()


def purchase_detail(conn: sqlite3.Connection, start: str, end: str) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT r.receive_date, r.receive_no, s.name AS supplier, o.po_no,
               g.name AS ingredient, g.unit, i.qty, i.unit_price,
               ROUND(i.qty * i.unit_price, 2) AS amount, r.receiver, r.inspector,
               b.batch_no, i.expire_date
        FROM receiving_item i
        JOIN receiving r ON r.id = i.receiving_id
        JOIN ingredient g ON g.id = i.ingredient_id
        LEFT JOIN purchase_order o ON o.id = r.order_id
        LEFT JOIN supplier s ON s.id = o.supplier_id
        LEFT JOIN stock_batch b ON b.id = i.batch_id
        WHERE r.receive_date BETWEEN ? AND ?
        ORDER BY r.receive_date, r.id, g.name
    """, (start, end)).fetchall()


def overdue_orders(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT o.*, s.name AS supplier_name, o.expect_date
        FROM purchase_order o JOIN supplier s ON s.id = o.supplier_id
        WHERE o.status IN ('待收货','部分收货')
          AND o.expect_date IS NOT NULL AND o.expect_date <> ''
          AND date(o.expect_date) < date('now','localtime')
        ORDER BY o.expect_date
    """).fetchall()


def stats(conn: sqlite3.Connection) -> dict[str, float | int]:
    def n(sql: str, params: Sequence[Any] = ()) -> float:
        return float(conn.execute(sql, params).fetchone()[0] or 0)
    month = conn.execute("SELECT strftime('%Y-%m', date('now','localtime'))").fetchone()[0]
    return {
        "suppliers": int(n("SELECT COUNT(*) FROM supplier WHERE is_active = 1")),
        "pending_requests": int(n(
            "SELECT COUNT(*) FROM purchase_request WHERE status = '待审批'")),
        "open_orders": int(n(
            "SELECT COUNT(*) FROM purchase_order WHERE status IN ('待收货','部分收货')")),
        "month_amount": n("""
            SELECT COALESCE(SUM(r.total_amount), 0) FROM receiving r
            WHERE strftime('%Y-%m', r.receive_date) = ?
        """, (month,)),
    }
