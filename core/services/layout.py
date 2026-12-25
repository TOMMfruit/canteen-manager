"""食堂布局服务：窗口档案、员工工位、按岗位推算的在岗情况。

口径说明：
  * 「在岗」= 员工状态为在职/调岗，且有工位记录；
  * 「空缺」= 启用中的窗口没有任何人负责 —— 这是要点出来的管理问题；
  * 一人可多岗（厨师长既在灶台也盯套餐窗口），统计算「人次数」而不是人数。
"""
from __future__ import annotations

import re
import sqlite3
from typing import Any

from core.data import layout as data
from core.data import sysm
from core.errors import ServiceError
from core.services import validate as v
from core.services.layout_plan import LINE_TYPES as PLAN_LINE_TYPES
from core.services.layout_plan import WINDOWS, ZONE_POSTS

# 默认开餐时段：窗口是分时段的，早餐只有部分窗口开
# 一天两段：午市 10:30 起、晚市到 19:00 收；面档与汤粥早市就开
DEFAULT_HOURS = {
    "free": ("10:30", "19:00"),
    "combo": ("10:30", "19:00"),
    "noodle": ("06:30", "19:00"),
    "snack": ("06:30", "10:00"),
    "soup": ("06:30", "19:00"),
    "halal": ("10:30", "19:00"),
    "teacher": ("11:00", "12:30"),
    "takeout": ("10:30", "19:30"),
}

# 岗位 → 默认工位。老库换了人也不影响：按岗位配，配不上就落到烹饪区
POST_BY_POSITION = {
    "厨师长": ["K3", "W06"],
    "厨师": ["K3", "W04"],
    "切配": ["K2", "W05"],
    "面点": ["K4", "W08", "W07"],
    "打荷": ["K5", "W01", "W02"],
    "洗消": ["K6", "W09"],
    "库管": ["K8", "W12"],
    "采购": ["K8"],
    "食品安全员": ["K10", "W11"],
    "服务员": ["W02", "W03"],
    "清洁": ["D1"],
    "保洁": ["D1"],
}
FALLBACK_POST = "K3"


def post_options(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """所有可安排人的位置：(code, 显示名)。窗口以后台维护的名称为准。"""
    options: list[tuple[str, str]] = []
    for row in data.list_windows(conn, active_only=True):
        options.append((str(row["code"]), f"{row['name']}（窗口）"))
    for code, name in ZONE_POSTS:
        options.append((code, name if code[0] != "D" else f"{name}（就餐区）"))
    return options


def post_label(conn: sqlite3.Connection, code: str) -> str:
    return dict(post_options(conn)).get(code, code)


def ensure_defaults(conn: sqlite3.Connection, operator: str = "admin") -> dict[str, int]:
    """幂等：铺 12 个窗口 + 按岗位给每位在职员工配工位。只补空缺。"""
    created = links = 0
    with conn:
        for index, (code, name, line_type, _x, _y, _w, note, _am) in enumerate(WINDOWS, start=1):
            if data.get_window(conn, code) is not None:
                continue
            open_from, open_to = DEFAULT_HOURS.get(line_type, ("10:30", "13:00"))
            data.insert_window(conn, {
                "code": code, "name": name, "line_type": line_type,
                "open_from": open_from, "open_to": open_to,
                "is_active": 1, "note": note, "sort": index,
            })
            created += 1

    # 工位只在「一条都没有」时铺：已有安排说明是人工调过的，不要覆盖
    if data.post_count(conn) > 0:
        return {"created": created, "links": 0}

    people = conn.execute(
        "SELECT id, name, position FROM employee "
        "WHERE status IN ('在职','调岗') ORDER BY emp_no").fetchall()
    with conn:
        for person in people:
            position = str(person["position"] or "")
            codes = POST_BY_POSITION.get(position)
            if codes is None:
                # 岗位名对不上（自定义岗位，如「清洁工」）：先试包含关系，再落烹饪区
                codes = next((v for k, v in POST_BY_POSITION.items() if k and k in position),
                             None) or [FALLBACK_POST]
            for code in codes:
                if not code.startswith("W") and code not in dict(ZONE_POSTS):
                    continue
                data.assign(conn, int(person["id"]), code, "全部", "按岗位默认安排")
                links += 1
        sysm.audit(conn, operator, "布局", "铺默认工位",
                   f"{len(people)} 名员工", f"窗口 {created} 个 / 工位 {links} 条")
    return {"created": created, "links": links}


def assign(conn: sqlite3.Connection, employee_id: int, post_code: str,
           shift: str = "全部", operator: str = "admin") -> None:
    employee = conn.execute("SELECT * FROM employee WHERE id = ?",
                            (employee_id,)).fetchone()
    if employee is None:
        raise ServiceError("员工不存在")
    if str(employee["status"]) == "离职":
        raise ServiceError(f"「{employee['name']}」已离职，不能安排工位")
    if post_code not in dict(post_options(conn)):
        raise ServiceError(f"未知位置：{post_code}")
    shift = v.choice(shift, "班次", ["全部", "早班", "中班", "晚班"], default="全部")
    with conn:
        data.assign(conn, employee_id, post_code, shift)
        sysm.audit(conn, operator, "布局", "安排工位",
                   f"{employee['name']} → {post_label(conn, post_code)}", shift)


def unassign(conn: sqlite3.Connection, employee_id: int, post_code: str,
             operator: str = "admin") -> None:
    employee = conn.execute("SELECT * FROM employee WHERE id = ?",
                            (employee_id,)).fetchone()
    if employee is None:
        raise ServiceError("员工不存在")
    with conn:
        data.unassign(conn, employee_id, post_code)
        sysm.audit(conn, operator, "布局", "撤下工位",
                   f"{employee['name']} ← {post_label(conn, post_code)}")


def _clock(value: Any, label: str) -> str:
    """开餐时间：允许空，填了就必须是 HH:MM。"""
    text = str(value or "").strip()
    if not text:
        return ""
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
        raise ServiceError(f"{label}要写成 HH:MM，例如 10:30")
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def save_window(conn: sqlite3.Connection, code: str, values: dict[str, Any],
                operator: str = "admin") -> None:
    """改窗口档案：名称、餐线类型、开餐时段、启停、备注。"""
    row = data.get_window(conn, code)
    if row is None:
        raise ServiceError(f"窗口 {code} 不存在")
    name = v.text(values.get("name"), "窗口名称", required=True, maxlen=24)
    line_type = v.choice(values.get("line_type"), "餐线类型",
                         list(PLAN_LINE_TYPES), default=str(row["line_type"]))
    open_from = _clock(values.get("open_from"), "开餐时间")
    open_to = _clock(values.get("open_to"), "收餐时间")
    if open_from and open_to and open_to <= open_from:
        raise ServiceError("收餐时间要晚于开餐时间")
    note = v.text(values.get("note"), "说明", maxlen=60)
    active = 0 if str(values.get("is_active")) in ("0", "停用", "False") else 1
    with conn:
        data.update_window(conn, code, {
            "name": name, "line_type": line_type, "open_from": open_from,
            "open_to": open_to, "is_active": active, "note": note,
        })
        sysm.audit(conn, operator, "布局", "修改窗口",
                   f"{code} {name}", f"{line_type} {open_from}-{open_to}")


def overview(conn: sqlite3.Connection) -> dict[str, Any]:
    """布局页要的全部数据：窗口（含负责人）、工位分布、统计。"""
    windows = [dict(r) for r in data.list_windows(conn)]
    posts = [dict(r) for r in data.posts(conn)]

    by_post: dict[str, list[dict]] = {}
    for post in posts:
        if str(post["emp_status"]) == "离职":
            continue
        by_post.setdefault(str(post["post_code"]), []).append(post)

    for window in windows:
        window["staff"] = by_post.get(str(window["code"]), [])

    active = [w for w in windows if int(w["is_active"])]
    empty = [w for w in active if not w["staff"]]
    types: dict[str, int] = {}
    for window in active:
        types[str(window["line_type"])] = types.get(str(window["line_type"]), 0) + 1

    # 在岗人数（去重）：一个员工挂两个位置也只算一个人
    on_duty = {int(p["employee_id"]) for p in posts
               if str(p["emp_status"]) != "离职"}
    active_staff = int(conn.execute(
        "SELECT COUNT(*) FROM employee WHERE status IN ('在职','调岗')").fetchone()[0])

    return {
        "windows": windows,
        "active_windows": active,
        "by_post": by_post,
        "types": types,
        "empty": empty,
        "on_duty": len(on_duty),
        "active_staff": active_staff,
        "posts": posts,
    }


def summary_line(stats: dict[str, Any]) -> str:
    types = stats["types"]
    parts = [f"{len(stats['active_windows'])} 个窗口"]
    for key, label in (("free", "自由选餐"), ("combo", "套餐"), ("noodle", "面档"),
                       ("snack", "小吃"), ("soup", "汤粥主食"),
                       ("halal", "清真"), ("teacher", "教师"), ("takeout", "打包")):
        if types.get(key):
            parts.append(f"{label} {types[key]}")
    parts.append(f"在岗 {stats['on_duty']}/{stats['active_staff']} 人")
    if stats["empty"]:
        parts.append(f"空缺 {len(stats['empty'])} 个窗口")
    return "　·　".join(parts)
