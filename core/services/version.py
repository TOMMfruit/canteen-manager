"""菜单版本服务：发布生成不可变快照，修订复制为新草稿。

发布时确定供餐日期与餐次名称 —— 草稿阶段不限时间。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date

from core import repo
from core.errors import ServiceError

MEAL_NAMES = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}


def _check_date(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise ServiceError("请选择供餐日期")
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ServiceError("供餐日期格式应为 YYYY-MM-DD")
    return text


def _snapshot(conn, menu_id: int) -> dict:
    """自包含快照：菜名、图片、描述、过敏原、售价、份数、排序全部固化。"""
    menu = repo.get_menu(conn, menu_id)
    items = repo.list_menu_items(conn, menu_id)
    return {
        "menu_date": menu["menu_date"],
        "meal_type": menu["meal_type"],
        "meal_label": menu["meal_label"] or MEAL_NAMES.get(menu["meal_type"], ""),
        "title": menu["title"],
        "items": [
            {
                "dish_id": it["dish_id"],
                "name": it["dish_name"],
                "image": it["image_path"] or "",
                "description": it["description"] or "",
                "allergens": it["allergen_tags"] or "",
                "price": float(it["sale_price"]),
                "cost": float(repo.dish_cost(conn, int(it["dish_id"]))),
                "portions": int(it["planned_portions"]),
                "sort": int(it["sort_order"]),
                "remark": it["remark"],
            }
            for it in items
        ],
    }


def publish(conn, menu_id: int, change_note: str, serve_date: str | None = None,
            meal_label: str | None = None, title: str | None = None,
            operator: str = "admin") -> dict:
    if not change_note.strip():
        raise ServiceError("发布必须填写变更说明")
    menu = repo.get_menu(conn, menu_id)
    if menu is None:
        raise ServiceError("菜单不存在")
    items = repo.list_menu_items(conn, menu_id)
    if not items:
        raise ServiceError("菜单没有任何菜品，不能发布")

    serve_date = _check_date(serve_date if serve_date is not None else menu["menu_date"])
    label = (meal_label if meal_label is not None else menu["meal_label"]).strip()
    label = label or MEAL_NAMES.get(menu["meal_type"], "")
    menu_title = (title if title is not None else menu["title"]).strip()

    dup = repo.one(conn, """
        SELECT id FROM menu WHERE menu_date = ? AND meal_type = ? AND id <> ?
    """, (serve_date, menu["meal_type"], menu_id))
    if dup:
        raise ServiceError(
            f"{serve_date} 的{MEAL_NAMES.get(menu['meal_type'], '')}已存在另一张菜单，"
            "请先在列表里处理它")

    version_no = repo.max_version_no(conn, menu_id) + 1
    try:
        with conn:
            conn.execute("""
                UPDATE menu SET menu_date = ?, meal_label = ?, title = ?,
                                status = 'published'
                WHERE id = ?
            """, (serve_date, label, menu_title, menu_id))
            repo.archive_published(conn, menu_id)
            snap = _snapshot(conn, menu_id)
            repo.insert_version(conn, menu_id, version_no,
                                json.dumps(snap, ensure_ascii=False),
                                "published", repo.now(), operator, change_note.strip())
    except sqlite3.IntegrityError:
        raise ServiceError(f"{serve_date} 该餐次已存在菜单，无法重复发布")

    return {"version_no": version_no, "snapshot": snap,
            "menu_date": serve_date, "meal_label": label}


def revise(conn, menu_id: int, reason: str, operator: str = "admin") -> dict:
    if not reason.strip():
        raise ServiceError("修订必须填写原因")
    base = repo.latest_version(conn, menu_id)
    if base is None:
        raise ServiceError("该菜单从未发布，请直接发布草稿")
    version_no = repo.max_version_no(conn, menu_id) + 1
    with conn:
        repo.insert_version(conn, menu_id, version_no, base["snapshot"], "draft",
                            None, operator, reason.strip(), based_on=int(base["version_no"]))
        repo.set_menu_status(conn, menu_id, "draft")
    return {"version_no": version_no, "based_on": int(base["version_no"])}


def history(conn, menu_id: int) -> list[dict]:
    return [
        {
            "version_no": int(v["version_no"]),
            "status": v["status"],
            "published_at": v["published_at"] or "-",
            "published_by": v["published_by"] or "-",
            "change_note": v["change_note"],
            "based_on": v["based_on"],
            "snapshot": v["snapshot"],
        }
        for v in repo.list_versions(conn, menu_id)
    ]


def current(conn, menu_id: int) -> dict | None:
    row = repo.one(conn, """
        SELECT * FROM menu_version WHERE menu_id = ? AND status = 'published'
        ORDER BY version_no DESC LIMIT 1
    """, (menu_id,))
    return json.loads(row["snapshot"]) if row else None
