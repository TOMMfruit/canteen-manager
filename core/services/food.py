"""食品安全服务：台账记录、留样批量生成、追溯、打印数据。"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from core import repo
from core.data import basis, food, sysm
from core.errors import ServiceError
from core.services import records, validate as v


def save(conn: sqlite3.Connection, kind: str, values: dict[str, Any],
         operator: str = "admin", row_id: int | None = None) -> int:
    if kind not in food.FOOD_TABLES:
        raise ServiceError(f"未知的食安记录类型：{kind}")
    return records.save(conn, kind, values, operator, row_id=row_id)


def delete(conn: sqlite3.Connection, kind: str, row_id: int,
           operator: str = "admin") -> None:
    records.delete(conn, kind, row_id, operator)


def stats(conn: sqlite3.Connection) -> dict[str, float | int]:
    return food.stats(conn)


# ---------------------------------------------------------------- 留样
def create_samples_for_menu(conn: sqlite3.Connection, menu_id: int,
                            operator: str = "admin",
                            sampler: str = "") -> dict:
    """按菜单一次性生成留样记录：每道菜一条，留样 125g、保存 48 小时。"""
    menu = repo.get_menu(conn, menu_id)
    if menu is None:
        raise ServiceError("菜单不存在")
    if not menu["menu_date"]:
        raise ServiceError("菜单还没有确定供餐日期，发布后再留样")
    items = repo.list_menu_items(conn, menu_id)
    if not items:
        raise ServiceError("该菜单还没有菜品")
    day = str(menu["menu_date"])
    existing = {r["dish_name"] for r in conn.execute(
        "SELECT dish_name FROM food_sample WHERE sample_date = ?", (day,))}
    created = skipped = 0
    with conn:
        for item in items:
            if item["dish_name"] in existing:
                skipped += 1
                continue
            records.save(conn, "sample", {
                "sample_date": day,
                "meal_type": menu["meal_type"],
                "dish_name": item["dish_name"],
                "sample_time": basis.get_setting(conn, "sample_time",
                                                 f"{day} 12:00"),
                "qty": 125, "unit": "g", "sampler": sampler or operator,
                "keep_hours": 48,
                "note": f"自动生成（菜单 {menu['id']}）",
            }, operator)
            created += 1
        sysm.audit(conn, operator, "食品安全", "批量生成留样",
                   f"菜单 {menu['id']} {day}", f"新增 {created} 条，跳过 {skipped} 条")
    return {"created": created, "skipped": skipped, "date": day}


def undestroyed_samples(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """已过保存期但还没登记销毁的留样 —— 检查时最常被挑的毛病。"""
    return conn.execute("""
        SELECT * FROM food_sample
        WHERE destroy_at = ''
          AND julianday(date('now','localtime')) - julianday(sample_date)
              >= keep_hours / 24.0
        ORDER BY sample_date
    """).fetchall()


def destroy_sample(conn: sqlite3.Connection, sample_id: int, destroyer: str,
                   operator: str = "admin") -> None:
    row = food.get_record(conn, "sample", sample_id)
    if row is None:
        raise ServiceError("留样记录不存在")
    if row["destroy_at"]:
        raise ServiceError("该留样已登记销毁")
    name = v.text(destroyer, "销毁人", required=True, maxlen=30)
    now = date.today().isoformat() + " 09:00"
    records.save(conn, "sample", {"destroy_at": now, "destroyer": name},
                 operator, row_id=sample_id)


# ---------------------------------------------------------------- 追溯
def trace_menu(conn: sqlite3.Connection, menu_id: int) -> dict:
    return food.trace_menu(conn, menu_id)


def trace_dish(conn: sqlite3.Connection, dish_id: int, day: str = "") -> dict:
    return food.trace_dish(conn, dish_id, day)


def trace_chain(conn: sqlite3.Connection, menu_id: int) -> list[dict]:
    """把追溯结果压成「一行一条 菜—配料—批次」的平表，便于打印与导出。"""
    data = food.trace_menu(conn, menu_id)
    out: list[dict] = []
    meal = ""
    if data["menu"] is not None:
        meal = f"{data['menu']['menu_date'] or '未定日期'} " \
               f"{basis.meal_label(data['menu']['meal_type'])}"
    for dish in data["dishes"]:
        for line in dish["lines"]:
            if not line["batches"]:
                out.append({
                    "meal": meal, "dish": dish["dish_name"],
                    "portions": dish["portions"], "ingredient": line["name"],
                    "need": line["need"], "unit": line["unit"],
                    "batch_no": "当日无出库", "used": "", "supplier": "",
                    "receive_no": "", "bill_no": "", "expire": "",
                })
                continue
            for b in line["batches"]:
                out.append({
                    "meal": meal, "dish": dish["dish_name"],
                    "portions": dish["portions"], "ingredient": line["name"],
                    "need": line["need"], "unit": line["unit"],
                    "batch_no": b["batch_no"], "used": b["used"],
                    "supplier": b["supplier"], "receive_no": b["receive_no"] or "—",
                    "bill_no": b["bill_no"] or "—", "expire": b["expire_date"] or "—",
                })
    return out
