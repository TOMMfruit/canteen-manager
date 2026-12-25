"""员工与健康证：档案、证照、培训、排班、考勤、晨检、异动。"""
from __future__ import annotations

import sqlite3
from typing import Any, Sequence

from core.data import generic

STATUSES = ("在职", "离岗", "调岗", "离职")
CERT_TYPES = ("健康证", "培训合格证", "特种作业证")
# 薪资口径：基本工资 + 岗位津贴为应发基数，社保为个人承担部分（从实发里扣）
SALARY_COLS = ("base_salary", "post_allow", "insurance")


def list_employees(conn: sqlite3.Connection, keyword: str = "", dept: str = "",
                   status: str = "") -> list[sqlite3.Row]:
    """档案列表：带最近一张健康证的有效期与各类记录条数。"""
    sql = """
        SELECT e.*,
               (SELECT c.cert_no FROM health_cert c WHERE c.employee_id = e.id
                ORDER BY c.expire_date DESC, c.id DESC LIMIT 1) AS cert_no,
               (SELECT c.expire_date FROM health_cert c WHERE c.employee_id = e.id
                ORDER BY c.expire_date DESC, c.id DESC LIMIT 1) AS cert_expire,
               (SELECT COUNT(*) FROM training_record t WHERE t.employee_id = e.id)
                   AS training_count,
               (SELECT COUNT(*) FROM morning_check m WHERE m.employee_id = e.id)
                   AS check_count
        FROM employee e WHERE 1 = 1
    """
    params: list[Any] = []
    if keyword:
        sql += " AND (e.name LIKE ? OR e.emp_no LIKE ? OR e.position LIKE ?)"
        like = f"%{keyword}%"
        params.extend([like, like, like])
    if dept:
        sql += " AND e.dept = ?"
        params.append(dept)
    if status:
        sql += " AND e.status = ?"
        params.append(status)
    sql += """ ORDER BY CASE e.status WHEN '在职' THEN 1 WHEN '调岗' THEN 2
                                WHEN '离岗' THEN 3 ELSE 4 END, e.emp_no"""
    return conn.execute(sql, params).fetchall()


def get_employee(conn: sqlite3.Connection, employee_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM employee WHERE id = ?", (employee_id,)).fetchone()


def find_employee_by_no(conn: sqlite3.Connection, emp_no: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM employee WHERE emp_no = ?", (emp_no,)).fetchone()


def next_emp_no(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM employee WHERE emp_no LIKE 'EMP%'").fetchone()
    return f"EMP{int(row['c']) + 1:04d}"


def insert_employee(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cols = ("emp_no", "name", "gender", "phone", "dept", "position", "hire_date",
            "leave_date", "status", "note") + SALARY_COLS
    payload = {k: data.get(k, "") for k in cols}
    payload["status"] = payload["status"] or "在职"
    payload["gender"] = payload["gender"] or "男"
    for key in SALARY_COLS:
        payload[key] = float(data.get(key) or 0)
    cur = conn.execute(f"""
        INSERT INTO employee({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})
    """, [payload[k] for k in cols])
    return int(cur.lastrowid)


def update_employee(conn: sqlite3.Connection, employee_id: int,
                    data: dict[str, Any]) -> None:
    cols = ("name", "gender", "phone", "dept", "position", "hire_date",
            "leave_date", "status", "note") + SALARY_COLS
    payload = {k: data.get(k, "") for k in cols}
    payload["status"] = payload["status"] or "在职"
    payload["gender"] = payload["gender"] or "男"
    for key in SALARY_COLS:
        payload[key] = float(data.get(key) or 0)
    conn.execute(f"UPDATE employee SET {', '.join(f'{k} = ?' for k in cols)} "
                 "WHERE id = ?", [payload[k] for k in cols] + [employee_id])


def delete_employee(conn: sqlite3.Connection, employee_id: int) -> None:
    conn.execute("DELETE FROM employee WHERE id = ?", (employee_id,))


def employee_names(conn: sqlite3.Connection) -> list[str]:
    return [r["name"] for r in conn.execute(
        "SELECT name FROM employee WHERE status <> '离职' ORDER BY name")]


def employee_options(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    return [(int(r["id"]), f"{r['emp_no']} {r['name']}")
            for r in conn.execute(
                "SELECT id, emp_no, name FROM employee WHERE status <> '离职' "
                "ORDER BY emp_no")]


def departments(conn: sqlite3.Connection) -> list[str]:
    """员工部门沿用部门管理的启用项，两处不各维护一套。"""
    return [r["name"] for r in conn.execute(
        "SELECT name FROM department WHERE is_active = 1 ORDER BY name")]


# ---------------------------------------------------------------- 健康证
def latest_cert(conn: sqlite3.Connection, employee_id: int) -> sqlite3.Row | None:
    return conn.execute("""
        SELECT * FROM health_cert WHERE employee_id = ?
        ORDER BY expire_date DESC, id DESC LIMIT 1
    """, (employee_id,)).fetchone()


def certs_expiring(conn: sqlite3.Connection, days: int = 30) -> list[sqlite3.Row]:
    """到期与已过期都要报：距今天数 <= days（含负数=已过期）。"""
    return conn.execute("""
        SELECT c.*, e.name AS employee_name, e.emp_no, e.dept, e.status,
               CAST(julianday(c.expire_date) - julianday(date('now','localtime'))
                    AS INTEGER) AS days_left
        FROM health_cert c JOIN employee e ON e.id = c.employee_id
        WHERE e.status IN ('在职','调岗','离岗')
          AND julianday(c.expire_date) - julianday(date('now','localtime')) <= ?
        ORDER BY c.expire_date
    """, (days,)).fetchall()


def cert_coverage(conn: sqlite3.Connection) -> dict[str, int]:
    """持证概览：在职人数、有证、已过期、30 天内到期。"""
    total = int(conn.execute(
        "SELECT COUNT(*) FROM employee WHERE status IN ('在职','调岗')").fetchone()[0])
    rows = conn.execute("""
        SELECT e.id, MAX(c.expire_date) AS expire FROM employee e
        LEFT JOIN health_cert c ON c.employee_id = e.id
        WHERE e.status IN ('在职','调岗') GROUP BY e.id
    """).fetchall()
    today = conn.execute("SELECT date('now','localtime')").fetchone()[0]
    soon = conn.execute(
        "SELECT date('now','localtime','+30 day')").fetchone()[0]
    valid = expired = 0
    for r in rows:
        if not r["expire"]:
            continue
        if r["expire"] < today:
            expired += 1
        elif r["expire"] <= soon:
            valid += 1
        else:
            valid += 1
    return {"total": total, "valid": valid, "expired": expired,
            "missing": total - valid - expired,
            "soon": len(certs_expiring(conn, 30))}


# ---------------------------------------------------------------- 子记录
CHILD_TABLES = {
    "cert": "health_cert",
    "training": "training_record",
    "shift": "shift_record",
    "attendance": "attendance_record",
    "check": "morning_check",
    "change": "employee_change",
}


def list_child(conn: sqlite3.Connection, kind: str, employee_id: int) -> list[sqlite3.Row]:
    table = CHILD_TABLES[kind]
    order = {
        "cert": "expire_date DESC, id DESC",
        "training": "train_date DESC, id DESC",
        "shift": "work_date DESC, id DESC",
        "attendance": "work_date DESC, id DESC",
        "check": "check_date DESC, id DESC",
        "change": "change_date DESC, id DESC",
    }[kind]
    return generic.list_rows(conn, table, fk="employee_id", parent_id=employee_id,
                             order=order)


def morning_checks(conn: sqlite3.Connection, day: str = "") -> list[sqlite3.Row]:
    """晨检明细（含员工姓名），day 为空取最近 30 天。"""
    if day:
        return conn.execute("""
            SELECT m.*, e.name AS employee_name, e.emp_no, e.dept, e.position
            FROM morning_check m JOIN employee e ON e.id = m.employee_id
            WHERE m.check_date = ? ORDER BY e.emp_no
        """, (day,)).fetchall()
    return conn.execute("""
        SELECT m.*, e.name AS employee_name, e.emp_no, e.dept, e.position
        FROM morning_check m JOIN employee e ON e.id = m.employee_id
        WHERE m.check_date >= date('now','localtime','-30 day')
        ORDER BY m.check_date DESC, e.emp_no
    """).fetchall()


def shift_roster(conn: sqlite3.Connection, day: str) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT s.*, e.name AS employee_name, e.emp_no, e.position
        FROM shift_record s JOIN employee e ON e.id = s.employee_id
        WHERE s.work_date = ? ORDER BY s.shift, e.emp_no
    """, (day,)).fetchall()


def stats(conn: sqlite3.Connection) -> dict[str, int]:
    def n(sql: str, params: Sequence[Any] = ()) -> int:
        return int(conn.execute(sql, params).fetchone()[0])
    return {
        "total": n("SELECT COUNT(*) FROM employee"),
        "active": n("SELECT COUNT(*) FROM employee WHERE status IN ('在职','调岗')"),
        "left": n("SELECT COUNT(*) FROM employee WHERE status = '离职'"),
        "certs": n("SELECT COUNT(*) FROM health_cert"),
        "checks_today": n(
            "SELECT COUNT(*) FROM morning_check "
            "WHERE check_date = date('now','localtime')"),
    }
