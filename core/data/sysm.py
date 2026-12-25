"""系统管理：角色权限、用户、审计与登录日志、通知、预警池、定时任务、打印模板。"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Sequence


ALERT_KINDS = ("健康证", "供应商资质", "保质期", "低库存", "采购逾期", "整改超期")
ALERT_LEVEL = {"健康证": "严重", "供应商资质": "严重", "保质期": "警告",
               "低库存": "警告", "采购逾期": "提示", "整改超期": "警告"}


# ---------------------------------------------------------------- 角色
def list_roles(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT r.*, (SELECT COUNT(*) FROM app_user u WHERE u.role_id = r.id) AS user_count
        FROM role r ORDER BY r.is_system DESC, r.id
    """).fetchall()


def get_role(conn: sqlite3.Connection, role_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM role WHERE id = ?", (role_id,)).fetchone()


def role_perms(conn: sqlite3.Connection, role_id: int | None) -> list[str]:
    if not role_id:
        return []
    row = conn.execute("SELECT perms FROM role WHERE id = ?", (role_id,)).fetchone()
    if row is None:
        return []
    try:
        data = json.loads(row["perms"] or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    return [str(x) for x in data] if isinstance(data, list) else []


def insert_role(conn: sqlite3.Connection, code: str, name: str, perms: Sequence[str],
                note: str = "", is_system: int = 0) -> int:
    cur = conn.execute(
        "INSERT INTO role(code, name, perms, note, is_system) VALUES (?,?,?,?,?)",
        (code, name, json.dumps(list(perms), ensure_ascii=False), note, is_system))
    return int(cur.lastrowid)


def update_role(conn: sqlite3.Connection, role_id: int, name: str, perms: Sequence[str],
                note: str = "") -> None:
    conn.execute("UPDATE role SET name = ?, perms = ?, note = ? WHERE id = ?",
                 (name, json.dumps(list(perms), ensure_ascii=False), note, role_id))


def delete_role(conn: sqlite3.Connection, role_id: int) -> None:
    row = get_role(conn, role_id)
    if row is not None and row["is_system"]:
        raise ValueError("系统内置角色不能删除")
    used = int(conn.execute("SELECT COUNT(*) FROM app_user WHERE role_id = ?",
                            (role_id,)).fetchone()[0])
    if used:
        raise ValueError(f"还有 {used} 个账号在用该角色，先改绑再删除")
    conn.execute("DELETE FROM role WHERE id = ?", (role_id,))


# ---------------------------------------------------------------- 用户
def list_users(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT u.*, r.name AS role_name, r.code AS role_code, e.name AS employee_name
        FROM app_user u
        LEFT JOIN role r ON r.id = u.role_id
        LEFT JOIN employee e ON e.id = u.employee_id
        ORDER BY u.is_active DESC, u.username
    """).fetchall()


def get_user(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    return conn.execute("""
        SELECT u.*, r.name AS role_name, r.code AS role_code
        FROM app_user u LEFT JOIN role r ON r.id = u.role_id WHERE u.id = ?
    """, (user_id,)).fetchone()


def find_user(conn: sqlite3.Connection, username: str) -> sqlite3.Row | None:
    return conn.execute("""
        SELECT u.*, r.name AS role_name, r.code AS role_code
        FROM app_user u LEFT JOIN role r ON r.id = u.role_id WHERE u.username = ?
    """, (username,)).fetchone()


def insert_user(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    cols = ("username", "display_name", "password_hash", "salt", "role_id",
            "employee_id", "is_active")
    cur = conn.execute(
        f"INSERT INTO app_user({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
        [data.get(k) for k in cols])
    return int(cur.lastrowid)


def update_user(conn: sqlite3.Connection, user_id: int, data: dict[str, Any]) -> None:
    cols = ("display_name", "role_id", "employee_id", "is_active")
    conn.execute(f"UPDATE app_user SET {', '.join(f'{k} = ?' for k in cols)} "
                 "WHERE id = ?", [data.get(k) for k in cols] + [user_id])


def set_password(conn: sqlite3.Connection, user_id: int, password_hash: str,
                 salt: str) -> None:
    conn.execute("UPDATE app_user SET password_hash = ?, salt = ? WHERE id = ?",
                 (password_hash, salt, user_id))


def set_user_active(conn: sqlite3.Connection, user_id: int, active: bool) -> None:
    conn.execute("UPDATE app_user SET is_active = ? WHERE id = ?",
                 (1 if active else 0, user_id))


def touch_login(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("UPDATE app_user SET last_login_at = datetime('now','localtime') "
                 "WHERE id = ?", (user_id,))


# ---------------------------------------------------------------- 日志
def audit(conn: sqlite3.Connection, operator: str, module: str, action: str,
          target: str = "", detail: str = "") -> None:
    conn.execute("""
        INSERT INTO audit_log(operator, module, action, target, detail)
        VALUES (?, ?, ?, ?, ?)
    """, (operator or "system", module, action, str(target)[:120], str(detail)[:500]))


def list_audits(conn: sqlite3.Connection, module: str = "", keyword: str = "",
                limit: int = 300) -> list[sqlite3.Row]:
    sql = "SELECT * FROM audit_log WHERE 1 = 1"
    params: list[Any] = []
    if module:
        sql += " AND module = ?"
        params.append(module)
    if keyword:
        like = f"%{keyword}%"
        sql += " AND (operator LIKE ? OR action LIKE ? OR target LIKE ? OR detail LIKE ?)"
        params.extend([like, like, like, like])
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def audit_modules(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT module FROM audit_log ORDER BY module")]


def log_login(conn: sqlite3.Connection, username: str, result: str,
              note: str = "") -> None:
    conn.execute("INSERT INTO login_log(username, result, note) VALUES (?,?,?)",
                 (username, result, note))


def list_logins(conn: sqlite3.Connection, limit: int = 200) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM login_log ORDER BY id DESC LIMIT ?",
                        (limit,)).fetchall()


# ---------------------------------------------------------------- 通知
def list_notices(conn: sqlite3.Connection, active_only: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM notice"
    if active_only:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY is_active DESC, id DESC"
    return conn.execute(sql, ()).fetchall()


# ---------------------------------------------------------------- 预警
def upsert_alert(conn: sqlite3.Connection, kind: str, subject: str, message: str,
                 ref_type: str = "", ref_id: int = 0, due_date: str = "") -> None:
    """同一对象同一类预警只保留一条；已处理过的会自动复活为待处理。"""
    level = ALERT_LEVEL.get(kind, "警告")
    conn.execute("""
        INSERT INTO alert(kind, level, subject, message, due_date, ref_type, ref_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(kind, ref_type, ref_id) DO UPDATE SET
            subject = excluded.subject,
            message = excluded.message,
            due_date = excluded.due_date,
            level   = excluded.level,
            status  = '待处理',
            handled_at = '',
            handler = ''
    """, (kind, level, subject, message, due_date or None, ref_type, int(ref_id)))


def list_alerts(conn: sqlite3.Connection, kind: str = "", status: str = "",
                limit: int = 500) -> list[sqlite3.Row]:
    sql = "SELECT * FROM alert WHERE 1 = 1"
    params: list[Any] = []
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += """ ORDER BY CASE status WHEN '待处理' THEN 1 ELSE 2 END,
                        CASE level WHEN '严重' THEN 1 WHEN '警告' THEN 2 ELSE 3 END,
                        due_date, id DESC LIMIT ?"""
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def handle_alert(conn: sqlite3.Connection, alert_id: int, handler: str) -> None:
    conn.execute("""
        UPDATE alert SET status = '已处理', handled_at = datetime('now','localtime'),
                         handler = ?
        WHERE id = ?
    """, (handler, alert_id))


def open_alerts(conn: sqlite3.Connection) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) FROM alert WHERE status = '待处理'").fetchone()[0])


def alert_summary(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT kind, level, COUNT(*) AS total
        FROM alert WHERE status = '待处理' GROUP BY kind, level ORDER BY total DESC
    """).fetchall()


def purge_stale_alerts(conn: sqlite3.Connection, alive: set[tuple[str, str, int]]) -> int:
    """清掉本轮不再成立的待处理预警（比如库存补上了）。返回清理条数。"""
    removed = 0
    for row in conn.execute(
            "SELECT id, kind, ref_type, ref_id FROM alert WHERE status = '待处理'"):
        key = (row["kind"], row["ref_type"], int(row["ref_id"]))
        if key not in alive:
            conn.execute("DELETE FROM alert WHERE id = ?", (row["id"],))
            removed += 1
    return removed


# ---------------------------------------------------------------- 定时任务
def list_tasks(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM scheduled_task ORDER BY id").fetchall()


def get_task(conn: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM scheduled_task WHERE code = ?", (code,)).fetchone()


def touch_task(conn: sqlite3.Connection, code: str, result: str) -> None:
    conn.execute("""
        UPDATE scheduled_task SET last_run_at = datetime('now','localtime'),
                                  last_result = ?
        WHERE code = ?
    """, (result[:200], code))


def set_task_active(conn: sqlite3.Connection, task_id: int, active: bool) -> None:
    conn.execute("UPDATE scheduled_task SET is_active = ? WHERE id = ?",
                 (1 if active else 0, task_id))


# ---------------------------------------------------------------- 打印模板
def list_templates(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM print_template ORDER BY id").fetchall()


def get_template(conn: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM print_template WHERE code = ?", (code,)).fetchone()


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    def n(sql: str) -> int:
        return int(conn.execute(sql).fetchone()[0])
    return {
        "users": n("SELECT COUNT(*) FROM app_user"),
        "roles": n("SELECT COUNT(*) FROM role"),
        "audit": n("SELECT COUNT(*) FROM audit_log"),
        "login": n("SELECT COUNT(*) FROM login_log"),
        "alerts": n("SELECT COUNT(*) FROM alert WHERE status = '待处理'"),
        "attachments": n("SELECT COUNT(*) FROM attachment"),
    }
