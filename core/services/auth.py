"""登录、口令、角色权限。

口令用 PBKDF2-HMAC-SHA256（12 万轮）+ 每账号独立盐，库里只存散列；
权限按「模块」授权，另加 :approve 这类动作后缀做细粒度控制。
"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
from typing import Any, Iterable

from core.data import sysm
from core.errors import ServiceError
from core.services import validate as v

ITERATIONS = 120_000

# 导航页与权限码一一对应，界面只认这张表
MODULES: tuple[tuple[str, str], ...] = (
    ("dashboard", "仪表板"),
    ("inventory", "食材台账"),
    ("dishes", "菜品库"),
    ("menus", "菜单与版本"),
    ("purchase", "采购与供应商"),
    ("finance", "收支与工资"),
    ("hr", "员工与健康证"),
    ("food", "食品安全与追溯"),
    ("reports", "报表与预警"),
    ("basis", "基础数据"),
    ("departments", "部门管理"),
    ("system", "系统管理"),
    ("health", "数据自检"),
)
MODULE_CODES = [code for code, _ in MODULES]
ALL_PERMS = MODULE_CODES + ["purchase:approve", "system:admin"]


def new_salt() -> str:
    return secrets.token_hex(16)


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                               salt.encode("utf-8"), ITERATIONS).hex()


def verify(password: str, salt: str, expected: str) -> bool:
    if not expected or not salt:
        return False
    return secrets.compare_digest(hash_password(password, salt), expected)


def perms_of(conn: sqlite3.Connection, user) -> list[str]:
    if user is None:
        return []
    return sysm.role_perms(conn, user["role_id"])


def can(perms: Iterable[str], code: str) -> bool:
    """all / 模块码 / 模块码:动作 三种写法都认。"""
    items = set(perms or [])
    if "all" in items or "system:admin" in items:
        return True
    return code in items or code.split(":")[0] in items


def create_user(conn: sqlite3.Connection, values: dict[str, Any],
                operator: str = "admin", user_id: int | None = None) -> int:
    username = v.text(values.get("username"), "登录名", required=True, maxlen=30)
    display = v.text(values.get("display_name"), "姓名", maxlen=30, default=username)
    role_id = v.integer(values.get("role_id"), "角色", minimum=1)
    employee_id = values.get("employee_id") or None
    password = str(values.get("password") or "")

    exists = sysm.find_user(conn, username)
    if exists is not None and (user_id is None or int(exists["id"]) != user_id):
        raise ServiceError(f"登录名「{username}」已被占用")
    if user_id is None and len(password) < 6:
        raise ServiceError("初始密码至少 6 位")

    with conn:
        if user_id is None:
            salt = new_salt()
            new_id = sysm.insert_user(conn, {
                "username": username, "display_name": display,
                "password_hash": hash_password(password, salt), "salt": salt,
                "role_id": role_id,
                "employee_id": int(employee_id) if employee_id else None,
                "is_active": 1,
            })
            sysm.audit(conn, operator, "系统", "新增账号", username,
                       f"角色 {role_id}")
        else:
            sysm.update_user(conn, int(user_id), {
                "display_name": display, "role_id": role_id,
                "employee_id": int(employee_id) if employee_id else None,
                "is_active": int(values.get("is_active", 1) or 0),
            })
            if password:
                reset_password(conn, int(user_id), password, operator, audit=False)
            new_id = int(user_id)
            sysm.audit(conn, operator, "系统", "修改账号", username, "")
    return new_id


def reset_password(conn: sqlite3.Connection, user_id: int, password: str,
                   operator: str = "admin", audit: bool = True) -> None:
    if len(str(password)) < 6:
        raise ServiceError("新密码至少 6 位")
    user = sysm.get_user(conn, user_id)
    if user is None:
        raise ServiceError("账号不存在")
    salt = new_salt()
    with conn:
        sysm.set_password(conn, user_id, hash_password(password, salt), salt)
        if audit:
            sysm.audit(conn, operator, "系统", "重置密码", user["username"], "")


def authenticate(conn: sqlite3.Connection, username: str, password: str):
    """成功返回用户行（带 role_name / role_code），失败抛 ServiceError 并记登录日志。"""
    username = v.text(username, "登录名", required=True, maxlen=30)
    user = sysm.find_user(conn, username)
    if user is None:
        sysm.log_login(conn, username, "失败", "账号不存在")
        conn.commit()
        raise ServiceError("账号或密码不正确")
    if not user["is_active"]:
        sysm.log_login(conn, username, "失败", "账号已停用")
        conn.commit()
        raise ServiceError("该账号已停用，请联系管理员")
    if not verify(password, user["salt"], user["password_hash"]):
        sysm.log_login(conn, username, "失败", "密码错误")
        conn.commit()
        raise ServiceError("账号或密码不正确")
    with conn:
        sysm.touch_login(conn, int(user["id"]))
        sysm.log_login(conn, username, "成功", user["role_name"] or "")
        sysm.audit(conn, username, "系统", "登录", username, "")
    return user


def set_active(conn: sqlite3.Connection, user_id: int, active: bool,
               operator: str = "admin") -> None:
    user = sysm.get_user(conn, user_id)
    if user is None:
        raise ServiceError("账号不存在")
    if not active and user["username"] == "admin":
        raise ServiceError("内置管理员账号不能停用")
    with conn:
        sysm.set_user_active(conn, user_id, active)
        sysm.audit(conn, operator, "系统", "启用账号" if active else "停用账号",
                   user["username"], "")


def save_role(conn: sqlite3.Connection, name: str, perms: Iterable[str],
              note: str = "", role_id: int | None = None, code: str = "",
              operator: str = "admin") -> int:
    name = v.text(name, "角色名称", required=True, maxlen=30)
    perms = [p for p in perms if p in ALL_PERMS]
    if not perms:
        raise ServiceError("至少要给角色一个模块权限")
    with conn:
        if role_id is None:
            code = v.text(code, "角色编码", maxlen=20) or f"role{secrets.randbelow(9000) + 1000}"
            if conn.execute("SELECT 1 FROM role WHERE code = ?", (code,)).fetchone():
                raise ServiceError(f"角色编码「{code}」已存在")
            role_id = sysm.insert_role(conn, code, name, perms, note)
            sysm.audit(conn, operator, "系统", "新增角色", name,
                       "、".join(perms))
        else:
            sysm.update_role(conn, int(role_id), name, perms, note)
            sysm.audit(conn, operator, "系统", "修改角色", name,
                       "、".join(perms))
    return int(role_id)
