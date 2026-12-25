"""食堂布局：售卖窗口与员工工位（纯 SQL）。"""
from __future__ import annotations

import sqlite3

# 窗口类型（与 db.py 的 CHECK 一致，改这里要同步改表定义）
LINE_TYPES = ("free", "combo", "noodle", "snack", "soup", "halal", "teacher", "takeout")


# ---------------------------------------------------------------- 窗口
def list_windows(conn: sqlite3.Connection, active_only: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM canteen_window"
    if active_only:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY sort, code"
    return conn.execute(sql).fetchall()


def get_window(conn: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM canteen_window WHERE code = ?", (code,)).fetchone()


def insert_window(conn: sqlite3.Connection, data: dict) -> int:
    cur = conn.execute("""
        INSERT INTO canteen_window(code, name, line_type, open_from, open_to,
                                   is_active, note, sort)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (data["code"], data["name"], data.get("line_type", "free"),
          data.get("open_from", ""), data.get("open_to", ""),
          int(data.get("is_active", 1)), data.get("note", ""),
          int(data.get("sort", 0))))
    return int(cur.lastrowid)


def update_window(conn: sqlite3.Connection, code: str, data: dict) -> None:
    cols = ("name", "line_type", "open_from", "open_to", "is_active", "note")
    conn.execute(
        f"UPDATE canteen_window SET {', '.join(f'{k} = ?' for k in cols)} "
        "WHERE code = ?", [data.get(k) for k in cols] + [code])


def window_count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM canteen_window").fetchone()[0])


# ---------------------------------------------------------------- 工位
def posts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """全部工位记录，带员工信息与健康证到期日。"""
    return conn.execute("""
        SELECT p.*, e.name AS employee_name, e.emp_no, e.position, e.dept,
               e.status AS emp_status,
               (SELECT MAX(c.expire_date) FROM health_cert c
                 WHERE c.employee_id = e.id) AS cert_expire
        FROM work_post p JOIN employee e ON e.id = p.employee_id
        ORDER BY p.post_code, e.emp_no
    """).fetchall()


def posts_of(conn: sqlite3.Connection, post_code: str) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT p.*, e.name AS employee_name, e.emp_no, e.position, e.status
        FROM work_post p JOIN employee e ON e.id = p.employee_id
        WHERE p.post_code = ? ORDER BY e.emp_no
    """, (post_code,)).fetchall()


def post_count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM work_post").fetchone()[0])


def assign(conn: sqlite3.Connection, employee_id: int, post_code: str,
           shift: str = "全部", note: str = "") -> None:
    """一人多岗要允许（厨师长也盯窗口），所以冲突键是「人 + 位置」。"""
    conn.execute("""
        INSERT INTO work_post(employee_id, post_code, shift, note)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(employee_id, post_code)
        DO UPDATE SET shift = excluded.shift, note = excluded.note
    """, (employee_id, post_code, shift, note))


def unassign(conn: sqlite3.Connection, employee_id: int, post_code: str) -> None:
    conn.execute("DELETE FROM work_post WHERE employee_id = ? AND post_code = ?",
                 (employee_id, post_code))


def clear_posts(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM work_post")


__all__ = ["LINE_TYPES", "assign", "clear_posts", "get_window", "insert_window",
           "list_windows", "post_count", "posts", "posts_of", "unassign",
           "update_window", "window_count"]
