"""子记录的统一写入通道：按「字段规格」校验后落库，并记一条审计。

健康证、培训、排班、考勤、晨检、异动、供应商资质/报价/评价、留样/消毒/
废弃物/添加剂/陪餐/自查 —— 字段不同、校验规则不同，但流程完全一样：
    取规格 → 逐字段校验 → 跨字段校验 → 增或改 → 审计
所以规格写在 SPECS 里，服务逻辑只写一遍。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from core.data import generic, sysm
from core.errors import ServiceError
from core.services import validate as v

# (字段名, 类型, 中文名, 选项)
Field = tuple[str, str, str, dict]

SPECS: dict[str, dict[str, Any]] = {
    # ------------------------------------------------------------ 员工
    "cert": {
        "table": "health_cert", "fk": "employee_id", "label": "健康证", "module": "员工",
        "fields": [
            ("cert_no", "text", "证书编号", {"required": True, "maxlen": 40}),
            ("issue_date", "date", "发证日期", {}),
            ("expire_date", "date", "有效期至", {"required": True}),
            ("issuer", "text", "发证机构", {"maxlen": 60}),
            ("attachment", "text", "附件路径", {"maxlen": 260}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "training": {
        "table": "training_record", "fk": "employee_id", "label": "培训记录", "module": "员工",
        "fields": [
            ("title", "text", "培训主题", {"required": True, "maxlen": 80}),
            ("train_date", "date", "培训日期", {"required": True}),
            ("hours", "number", "学时", {"minimum": 0, "maximum": 100, "digits": 1}),
            ("trainer", "text", "主讲人", {"maxlen": 40}),
            ("result", "choice", "考核结果", {"allowed": ["合格", "优秀", "不合格", "待考"]}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "shift": {
        "table": "shift_record", "fk": "employee_id", "label": "排班", "module": "员工",
        "fields": [
            ("work_date", "date", "班次日期", {"required": True}),
            ("shift", "choice", "班次", {"allowed": ["早班", "中班", "晚班", "休息"]}),
            ("start_time", "text", "开始时间", {"maxlen": 10}),
            ("end_time", "text", "结束时间", {"maxlen": 10}),
            ("post", "text", "岗位", {"maxlen": 40}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "attendance": {
        "table": "attendance_record", "fk": "employee_id", "label": "考勤", "module": "员工",
        "fields": [
            ("work_date", "date", "考勤日期", {"required": True}),
            ("status", "choice", "考勤状态",
             {"allowed": ["正常", "迟到", "早退", "缺勤", "请假"]}),
            ("check_in", "text", "签到", {"maxlen": 10}),
            ("check_out", "text", "签退", {"maxlen": 10}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "check": {
        "table": "morning_check", "fk": "employee_id", "label": "晨检", "module": "员工",
        "fields": [
            ("check_date", "date", "晨检日期", {"required": True}),
            ("temperature", "number", "体温(℃)",
             {"minimum": 34, "maximum": 42, "digits": 1}),
            ("hand_wound", "flag", "手部伤口", {}),
            ("health_status", "choice", "健康状况",
             {"allowed": ["正常", "感冒", "腹泻", "皮肤化脓", "其他"]}),
            ("symptom", "text", "症状描述", {"maxlen": 120}),
            ("handled", "text", "异常处理", {"maxlen": 120}),
            ("handler", "text", "检查人", {"maxlen": 40}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "change": {
        "table": "employee_change", "fk": "employee_id", "label": "异动", "module": "员工",
        "fields": [
            ("change_type", "choice", "异动类型",
             {"allowed": ["入职", "调岗", "离岗", "复岗", "离职"]}),
            ("change_date", "date", "异动日期", {"required": True}),
            ("from_post", "text", "原岗位", {"maxlen": 40}),
            ("to_post", "text", "新岗位", {"maxlen": 40}),
            ("reason", "text", "原因", {"maxlen": 200}),
            ("operator", "text", "经办人", {"maxlen": 40}),
        ],
    },
    # ------------------------------------------------------------ 供应商
    "supplier_cert": {
        "table": "supplier_cert", "fk": "supplier_id", "label": "供应商资质",
        "module": "供应商",
        "fields": [
            ("cert_type", "choice", "证照类型",
             {"allowed": ["营业执照", "食品经营许可证", "食品生产许可证",
                          "检验报告", "检疫证明", "其他"]}),
            ("cert_no", "text", "证号", {"maxlen": 60}),
            ("issue_date", "date", "发证日期", {}),
            ("expire_date", "date", "有效期至", {"required": True}),
            ("attachment", "text", "附件路径", {"maxlen": 260}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "supplier_price": {
        "table": "supplier_price", "fk": "supplier_id", "label": "报价", "module": "供应商",
        "fields": [
            ("ingredient_id", "int", "食材", {"required": True, "minimum": 1}),
            ("price", "number", "报价(元)", {"required": True, "minimum": 0,
                                            "maximum": 100000, "digits": 2}),
            ("quote_date", "date", "报价日期", {"required": True}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "supplier_review": {
        "table": "supplier_review", "fk": "supplier_id", "label": "评价", "module": "供应商",
        "fields": [
            ("review_date", "date", "评价日期", {"required": True}),
            ("quality", "int", "质量(1-5)", {"required": True, "minimum": 1, "maximum": 5}),
            ("delivery", "int", "交付(1-5)", {"required": True, "minimum": 1, "maximum": 5}),
            ("service", "int", "服务(1-5)", {"required": True, "minimum": 1, "maximum": 5}),
            ("conclusion", "choice", "结论",
             {"allowed": ["继续合作", "限期整改", "暂停合作", "淘汰"]}),
            ("reviewer", "text", "评价人", {"maxlen": 40}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    # ------------------------------------------------------------ 食安
    "sample": {
        "table": "food_sample", "fk": None, "label": "留样", "module": "食品安全",
        "fields": [
            ("sample_date", "date", "留样日期", {"required": True}),
            ("meal_type", "choice", "餐次",
             {"allowed": ["breakfast", "lunch", "dinner", "snack"]}),
            ("dish_name", "text", "菜品", {"required": True, "maxlen": 60}),
            ("sample_time", "text", "留样时间", {"maxlen": 20}),
            ("qty", "number", "留样量", {"minimum": 0, "maximum": 5000, "digits": 1}),
            ("unit", "text", "单位", {"maxlen": 8}),
            ("sampler", "text", "留样人", {"maxlen": 40}),
            ("keep_hours", "int", "保存(小时)", {"minimum": 24, "maximum": 240}),
            ("destroy_at", "text", "销毁时间", {"maxlen": 20}),
            ("destroyer", "text", "销毁人", {"maxlen": 40}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "disinfection": {
        "table": "food_disinfection", "fk": None, "label": "消毒", "module": "食品安全",
        "fields": [
            ("kind", "choice", "类别", {"allowed": ["餐具", "场所", "工器具"]}),
            ("object_name", "text", "对象", {"required": True, "maxlen": 60}),
            ("method", "text", "方式", {"maxlen": 40}),
            ("start_time", "datetime", "开始时间", {"required": True}),
            ("duration_min", "int", "时长(分钟)", {"minimum": 1, "maximum": 600}),
            ("temperature", "number", "温度(℃)", {"minimum": 0, "maximum": 200,
                                                 "digits": 1}),
            ("operator", "text", "操作人", {"maxlen": 40}),
            ("result", "choice", "结果", {"allowed": ["合格", "不合格", "复消"]}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "waste": {
        "table": "food_waste", "fk": None, "label": "废弃物", "module": "食品安全",
        "fields": [
            ("waste_date", "date", "日期", {"required": True}),
            ("category", "choice", "类别", {"allowed": ["餐厨垃圾", "废弃油脂", "其他"]}),
            ("weight", "number", "重量(kg)", {"required": True, "minimum": 0,
                                             "maximum": 10000, "digits": 2}),
            ("handler", "text", "处理人", {"maxlen": 40}),
            ("receiver", "text", "接收单位", {"maxlen": 60}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "additive": {
        "table": "food_additive", "fk": None, "label": "添加剂", "module": "食品安全",
        "fields": [
            ("use_date", "date", "使用日期", {"required": True}),
            ("name", "text", "添加剂名称", {"required": True, "maxlen": 60}),
            ("dish_name", "text", "用于菜品", {"maxlen": 60}),
            ("qty", "number", "用量", {"required": True, "minimum": 0,
                                       "maximum": 100000, "digits": 2}),
            ("unit", "text", "单位", {"maxlen": 8}),
            ("limit_std", "text", "限量标准", {"required": True, "maxlen": 120}),
            ("operator", "text", "使用人", {"maxlen": 40}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "companion": {
        "table": "food_companion", "fk": None, "label": "陪餐", "module": "食品安全",
        "fields": [
            ("meal_date", "date", "就餐日期", {"required": True}),
            ("meal_type", "choice", "餐次",
             {"allowed": ["breakfast", "lunch", "dinner", "snack"]}),
            ("companion", "text", "陪餐人", {"required": True, "maxlen": 40}),
            ("dept", "text", "所属部门", {"maxlen": 40}),
            ("feedback", "text", "意见反馈", {"maxlen": 200}),
            ("score", "int", "评分(1-5)", {"minimum": 1, "maximum": 5}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
    "selfcheck": {
        "table": "food_selfcheck", "fk": None, "label": "自查整改", "module": "食品安全",
        "fields": [
            ("check_date", "date", "检查日期", {"required": True}),
            ("scope", "text", "检查范围", {"maxlen": 60}),
            ("issue", "text", "发现问题", {"required": True, "maxlen": 200}),
            ("level", "choice", "级别", {"allowed": ["一般", "较重", "严重"]}),
            ("deadline", "date", "整改期限", {}),
            ("rectified_at", "text", "整改完成时间", {"maxlen": 20}),
            ("rectifier", "text", "整改人", {"maxlen": 40}),
            ("result", "choice", "状态", {"allowed": ["待整改", "已整改", "已闭环"]}),
            ("note", "text", "备注", {"maxlen": 200}),
        ],
    },
}


def spec(key: str) -> dict[str, Any]:
    if key not in SPECS:
        raise ServiceError(f"未知的记录类型：{key}")
    return SPECS[key]


def fields(key: str) -> list[Field]:
    return spec(key)["fields"]


def defaults(key: str, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """给表单的初始值：枚举取第一个，日期取今天。"""
    from datetime import date as _date
    out: dict[str, Any] = {}
    for name, kind, _label, opt in fields(key):
        if kind == "choice":
            out[name] = opt["allowed"][0]
        elif kind == "date":
            out[name] = _date.today().isoformat()
        elif kind == "datetime":
            out[name] = _date.today().isoformat() + " 08:00"
        elif kind == "flag":
            out[name] = 0
        elif kind == "int":
            out[name] = opt.get("minimum", 0)
        elif kind == "number":
            out[name] = opt.get("minimum", 0)
        else:
            out[name] = ""
    if conn is not None:
        if key == "sample":
            out["keep_hours"] = 48
            out["qty"] = 125
            out["unit"] = "g"
        if key == "disinfection":
            out["method"] = "热力消毒"
            out["duration_min"] = 30
            out["temperature"] = 100
            out["result"] = "合格"
        if key == "waste":
            out["weight"] = 0
        if key == "selfcheck":
            out["deadline"] = out["check_date"]
    return out


def coerce(key: str, values: dict[str, Any]) -> dict[str, Any]:
    """只收规格里声明过的字段，逐项校验并归一。"""
    data: dict[str, Any] = {}
    for name, kind, label, opt in fields(key):
        if name not in values:
            continue
        raw = values[name]
        if kind == "text":
            data[name] = v.text(raw, label, required=opt.get("required", False),
                                maxlen=opt.get("maxlen", 120))
        elif kind == "date":
            data[name] = v.date_str(raw, label, required=opt.get("required", False))
        elif kind == "datetime":
            data[name] = v.datetime_str(raw, label,
                                        required=opt.get("required", False))
        elif kind == "number":
            data[name] = v.number(raw, label, required=opt.get("required", False),
                                  minimum=opt.get("minimum", 0),
                                  maximum=opt.get("maximum"),
                                  digits=opt.get("digits", 2))
        elif kind == "int":
            data[name] = v.integer(raw, label, required=opt.get("required", False),
                                   minimum=opt.get("minimum", 0),
                                   maximum=opt.get("maximum"))
        elif kind == "choice":
            data[name] = v.choice(raw, label, opt["allowed"])
        elif kind == "flag":
            data[name] = v.flag(raw)
    return data


def _cross_check(key: str, data: dict[str, Any], row: dict[str, Any]) -> None:
    """跨字段规则：单字段校验管不到的地方。"""
    if key in ("cert", "supplier_cert"):
        issue, expire = data.get("issue_date", ""), data.get("expire_date", "")
        if issue and expire and expire < issue:
            raise ServiceError(f"有效期 {expire} 早于发证日期 {issue}，请核对")

    if key == "check":
        temp = float(data.get("temperature", 36.5) or 36.5)
        abnormal = (temp >= 37.3 or bool(data.get("hand_wound"))
                    or data.get("health_status", "正常") != "正常")
        if abnormal and not (data.get("handled") or "").strip():
            raise ServiceError(
                f"体温 {temp}℃ / 健康状况 {data.get('health_status', '正常')} 属异常，"
                "必须填写「异常处理」")

    if key == "shift":
        start, end = data.get("start_time", ""), data.get("end_time", "")
        if start and end and start >= end:
            raise ServiceError("结束时间必须晚于开始时间")

    if key == "sample":
        if int(data.get("keep_hours", 48) or 0) < 48:
            raise ServiceError("留样保存不得少于 48 小时（餐饮服务食品安全操作规范）")
        if data.get("destroy_at") and not (data.get("destroyer") or "").strip():
            raise ServiceError("已填销毁时间，请同时填写销毁人")

    if key == "selfcheck":
        if data.get("result") in ("已整改", "已闭环") and not (
                data.get("rectified_at") or "").strip():
            raise ServiceError("标记为已整改/已闭环时，必须填写整改完成时间")
        deadline = data.get("deadline") or ""
        rectified = (data.get("rectified_at") or "").strip()
        if deadline and rectified and rectified[:10] > deadline:
            raise ServiceError(f"整改时间 {rectified} 已超过期限 {deadline}，请说明原因")


def save(conn: sqlite3.Connection, key: str, values: dict[str, Any],
         operator: str = "admin", parent_id: int | None = None,
         row_id: int | None = None) -> int:
    """新增或修改一条子记录。row_id 为空表示新增。"""
    conf = spec(key)
    data = coerce(key, values)
    existing = {}
    if row_id is not None:
        row = generic.get(conn, conf["table"], int(row_id))
        if row is None:
            raise ServiceError("记录不存在，可能已被删除")
        existing = dict(row)
    merged = {**existing, **data}
    _cross_check(key, data, merged)

    with conn:
        if row_id is None:
            if conf["fk"]:
                if not parent_id:
                    raise ServiceError("缺少归属对象")
                data[conf["fk"]] = int(parent_id)
            new_id = generic.insert(conn, conf["table"], data)
            sysm.audit(conn, operator, conf["module"], f"新增{conf['label']}",
                       _subject(key, merged), _detail(key, merged))
        else:
            generic.update(conn, conf["table"], int(row_id), data)
            new_id = int(row_id)
            sysm.audit(conn, operator, conf["module"], f"修改{conf['label']}",
                       _subject(key, merged), _detail(key, merged))
        _post_save(conn, key, merged, new_id)
    return new_id


def delete(conn: sqlite3.Connection, key: str, row_id: int,
           operator: str = "admin") -> None:
    conf = spec(key)
    row = generic.get(conn, conf["table"], int(row_id))
    if row is None:
        return
    with conn:
        generic.delete(conn, conf["table"], int(row_id))
        sysm.audit(conn, operator, conf["module"], f"删除{conf['label']}",
                   _subject(key, dict(row)), "")


def _subject(key: str, data: dict[str, Any]) -> str:
    for field in ("cert_no", "title", "work_date", "check_date", "dish_name",
                  "object_name", "name", "companion", "issue", "change_type",
                  "cert_type", "review_date", "quote_date", "waste_date", "use_date"):
        if data.get(field):
            return f"{spec(key)['label']}·{data[field]}"
    return spec(key)["label"]


def _detail(key: str, data: dict[str, Any]) -> str:
    bits = []
    for name, _kind, label, _opt in fields(key)[:4]:
        value = data.get(name)
        if value not in (None, ""):
            bits.append(f"{label} {value}")
    return "；".join(bits)


def _post_save(conn: sqlite3.Connection, key: str, data: dict[str, Any],
               row_id: int) -> None:
    """落库后的连带动作。"""
    if key == "supplier_price":
        # 最新报价回写食材参考单价，菜品成本随之更新
        ingredient_id = int(data.get("ingredient_id") or 0)
        if ingredient_id:
            newest = conn.execute("""
                SELECT price FROM supplier_price WHERE ingredient_id = ?
                ORDER BY quote_date DESC, id DESC LIMIT 1
            """, (ingredient_id,)).fetchone()
            if newest is not None:
                conn.execute("UPDATE ingredient SET current_price = ? WHERE id = ?",
                             (float(newest["price"]), ingredient_id))
                from core import repo
                for dish in conn.execute(
                        "SELECT DISTINCT dish_id FROM recipe_item WHERE ingredient_id = ?",
                        (ingredient_id,)).fetchall():
                    repo.apply_dish_cost(conn, int(dish["dish_id"]))
