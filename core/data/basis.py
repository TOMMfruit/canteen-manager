"""基础数据：字典、仓库/档口、单位换算、系统参数、餐次。"""
from __future__ import annotations

import sqlite3
from typing import Any

from core.data import generic

# 餐次枚举是菜单表的 CHECK 约束，代码与库必须一致；字典表只控制「启用哪些」
MEALS: tuple[tuple[str, str], ...] = (
    ("breakfast", "早餐"),
    ("lunch", "午餐"),
    ("dinner", "晚餐"),
    ("snack", "加餐"),
)
MEAL_LABEL = dict(MEALS)
MEAL_CODE = {label: code for code, label in MEALS}


def meal_label(code: str) -> str:
    return MEAL_LABEL.get(code, code)


def list_dict_types(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("""
        SELECT t.*, (SELECT COUNT(*) FROM dict_item i WHERE i.type_code = t.code)
               AS item_count
        FROM dict_type t ORDER BY t.is_system DESC, t.code
    """).fetchall()


def dict_items(conn: sqlite3.Connection, code: str,
               active_only: bool = True) -> list[sqlite3.Row]:
    sql = "SELECT * FROM dict_item WHERE type_code = ?"
    if active_only:
        sql += " AND is_active = 1"
    sql += " ORDER BY sort_order, label"
    return conn.execute(sql, (code,)).fetchall()


def dict_labels(conn: sqlite3.Connection, code: str,
                active_only: bool = True) -> list[str]:
    return [r["label"] for r in dict_items(conn, code, active_only)]


def insert_dict_type(conn: sqlite3.Connection, code: str, name: str,
                     note: str = "", is_system: int = 0) -> None:
    conn.execute("INSERT INTO dict_type(code, name, note, is_system) VALUES (?,?,?,?)",
                 (code, name, note, is_system))


def delete_dict_type(conn: sqlite3.Connection, code: str) -> None:
    row = conn.execute("SELECT is_system FROM dict_type WHERE code = ?", (code,)).fetchone()
    if row is None:
        return
    if row["is_system"]:
        raise ValueError("系统内置字典不能删除，只能停用其中的选项")
    conn.execute("DELETE FROM dict_type WHERE code = ?", (code,))


def enabled_meals(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """菜单可选餐次：字典里启用的项，按固定顺序返回。"""
    disabled = {r["label"] for r in conn.execute(
        "SELECT label FROM dict_item WHERE type_code = 'meal' AND is_active = 0")}
    return [(code, label) for code, label in MEALS if label not in disabled]


# ---------------------------------------------------------------- 仓库
def list_warehouses(conn: sqlite3.Connection,
                    active_only: bool = True) -> list[sqlite3.Row]:
    sql = "SELECT * FROM warehouse"
    if active_only:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY is_active DESC, kind, name"
    return conn.execute(sql, ()).fetchall()


def warehouse_names(conn: sqlite3.Connection) -> list[str]:
    return [r["name"] for r in list_warehouses(conn)]


def find_warehouse(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM warehouse WHERE name = ?", (name,)).fetchone()


def warehouse_name(conn: sqlite3.Connection, wid: Any) -> str:
    if not wid:
        return ""
    row = conn.execute("SELECT name FROM warehouse WHERE id = ?", (wid,)).fetchone()
    return row["name"] if row else ""


def default_warehouse_id(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT id FROM warehouse WHERE is_active = 1 ORDER BY id LIMIT 1").fetchone()
    return int(row["id"]) if row else 1


# ---------------------------------------------------------------- 单位
def list_units(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM unit ORDER BY name").fetchall()


def unit_names(conn: sqlite3.Connection) -> list[str]:
    return [r["name"] for r in list_units(conn)]


def find_unit(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM unit WHERE name = ?", (name,)).fetchone()


# ---------------------------------------------------------------- 参数
def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM setting WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("""
        INSERT INTO setting(key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
    """, (key, str(value)))


def all_settings(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["key"]: r["value"] for r in conn.execute("SELECT * FROM setting")}


# ---------------------------------------------------------------- 附件
def add_attachment(conn: sqlite3.Connection, owner_type: str, owner_id: int,
                   file_name: str, path: str, size_kb: float = 0,
                   uploaded_by: str = "") -> int:
    return generic.insert(conn, "attachment", {
        "owner_type": owner_type, "owner_id": owner_id, "file_name": file_name,
        "path": path, "size_kb": round(size_kb, 1), "uploaded_by": uploaded_by,
    })


def list_attachments(conn: sqlite3.Connection, owner_type: str,
                     owner_id: int) -> list[sqlite3.Row]:
    return generic.list_rows(conn, "attachment", where="owner_type = ? AND owner_id = ?",
                             params=(owner_type, owner_id), order="id DESC")


def count_attachments(conn: sqlite3.Connection, owner_type: str) -> int:
    return generic.count(conn, "attachment", "owner_type = ?", (owner_type,))
