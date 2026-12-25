"""结构相近的子表共用一套增删改查。

健康证、培训、排班、考勤、晨检、异动、资质、报价、评价、留样、消毒、
废弃物、添加剂、陪餐、自查、附件、字典项、通知 —— 全是「挂在某个父对象
下的一堆字段」，逐表写五遍 SQL 除了容易写错没有别的好处。

安全边界：表名必须在 ALLOWED 里，字段必须真实存在于表中，值一律走参数绑定。
"""
from __future__ import annotations

import sqlite3
from typing import Any, Sequence

ALLOWED: set[str] = {
    "health_cert", "training_record", "shift_record", "attendance_record",
    "morning_check", "employee_change",
    "supplier_cert", "supplier_price", "supplier_review",
    "food_sample", "food_disinfection", "food_waste", "food_additive",
    "food_companion", "food_selfcheck",
    "dict_item", "unit", "warehouse", "attachment", "notice", "print_template",
    "department",
}

_cache: dict[tuple[int, str], set[str]] = {}


def _guard(table: str) -> None:
    if table not in ALLOWED:
        raise ValueError(f"不允许直接操作的子表：{table}")


def columns(conn: sqlite3.Connection, table: str) -> list[str]:
    _guard(table)
    key = (id(conn), table)
    if key not in _cache:
        _cache[key] = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    return sorted(_cache[key])


def _clean(conn: sqlite3.Connection, table: str, data: dict[str, Any]) -> dict[str, Any]:
    """丢掉表里没有的键与主键，避免上游多塞一个字段就整句 SQL 报错。"""
    valid = set(columns(conn, table))
    return {k: v for k, v in data.items() if k in valid and k != "id"}


def list_rows(conn: sqlite3.Connection, table: str, *, fk: str | None = None,
              parent_id: int | None = None, where: str = "",
              params: Sequence[Any] = (), order: str = "id",
              limit: int | None = None) -> list[sqlite3.Row]:
    _guard(table)
    sql = f"SELECT * FROM {table}"
    conds: list[str] = []
    args: list[Any] = []
    if fk is not None:
        conds.append(f"{fk} = ?")
        args.append(parent_id)
    if where:
        conds.append(where)
        args.extend(params)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += f" ORDER BY {order}"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return conn.execute(sql, args).fetchall()


def get(conn: sqlite3.Connection, table: str, row_id: int) -> sqlite3.Row | None:
    _guard(table)
    return conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()


def insert(conn: sqlite3.Connection, table: str, data: dict[str, Any]) -> int:
    _guard(table)
    payload = _clean(conn, table, data)
    if not payload:
        raise ValueError("没有可写入的字段")
    keys = ", ".join(payload)
    marks = ", ".join("?" for _ in payload)
    cur = conn.execute(f"INSERT INTO {table}({keys}) VALUES ({marks})",
                       list(payload.values()))
    return int(cur.lastrowid)


def update(conn: sqlite3.Connection, table: str, row_id: int,
           data: dict[str, Any]) -> None:
    _guard(table)
    payload = _clean(conn, table, data)
    if not payload:
        return
    sets = ", ".join(f"{k} = ?" for k in payload)
    conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?",
                 list(payload.values()) + [row_id])


def delete(conn: sqlite3.Connection, table: str, row_id: int) -> None:
    _guard(table)
    conn.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))


def count(conn: sqlite3.Connection, table: str, where: str = "",
          params: Sequence[Any] = ()) -> int:
    _guard(table)
    sql = f"SELECT COUNT(*) FROM {table}"
    if where:
        sql += f" WHERE {where}"
    return int(conn.execute(sql, params).fetchone()[0])
