"""报表中心：统一取数口径 + XLSX 导出 + 台账打印页。

三件事在这里收口：
    1) REPORTS 注册表：一张报表 = 标题 + 列定义 + 取数函数，界面只认这张表
    2) write_xlsx：纯标准库写 XLSX（zip + OOXML），不依赖 openpyxl，
       装不上第三方包的老机器也能导出
    3) render_html：台账打印页，浏览器打开即可打印，A4 横向、表头重复

取数一律「只读」，不做业务写入，报表可以随便点。
"""
from __future__ import annotations

import html as html_lib
import re
import sqlite3
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

# 列类型：决定单元格样式与合计方式
TEXT, NUM, MONEY, INT, DATE = "text", "num", "money", "int", "date"

Column = tuple[str, str, int, str]          # 键, 标题, 列宽, 类型

REPORTS: dict[str, dict[str, Any]] = {}

FILTER_START, FILTER_END, FILTER_KEYWORD = "start", "end", "keyword"


# ================================================================ 注册
def register(code: str, name: str, group: str, columns: Sequence[Column],
             filters: Sequence[str] = (FILTER_START, FILTER_END,
                                       FILTER_KEYWORD),
             note: str = "") -> Callable:
    def deco(fn: Callable) -> Callable:
        REPORTS[code] = {"code": code, "name": name, "group": group,
                         "columns": list(columns), "filters": list(filters),
                         "note": note, "provider": fn}
        return fn
    return deco


def meta(code: str) -> dict[str, Any]:
    return REPORTS[code]


def groups() -> list[str]:
    seen: list[str] = []
    for conf in REPORTS.values():
        if conf["group"] not in seen:
            seen.append(conf["group"])
    return seen


def codes_in(group: str) -> list[str]:
    return [c for c, conf in REPORTS.items() if conf["group"] == group]


def default_filters() -> dict[str, str]:
    today = date.today()
    return {FILTER_START: today.replace(day=1).isoformat(),
            FILTER_END: today.isoformat(), FILTER_KEYWORD: ""}


# ================================================================ 工具
def _rows(conn: sqlite3.Connection, sql: str,
          params: Sequence[Any] = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, tuple(params))]


def _like(keyword: str) -> str:
    return f"%{keyword.strip()}%"


def _stock_status(balance: float, safety: float) -> str:
    if balance <= 0:
        return "缺货"
    if balance < safety:
        return "偏低"
    return "正常"


TX_LABEL = {"in": "入库", "out": "出库", "waste": "报损",
            "adjust": "盘盈亏", "reversal": "冲正"}

MEAL_LABEL = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐",
              "snack": "加餐"}


# ================================================================ 库存
@register("ingredient_stock", "食材库存台账", "库存与成本",
          [("category", "分类", 80, TEXT), ("name", "食材", 120, TEXT),
           ("unit", "单位", 52, TEXT), ("balance", "结存", 80, NUM),
           ("safety_stock", "安全库存", 84, NUM), ("status", "库存状态", 80, TEXT),
           ("current_price", "参考单价", 88, MONEY), ("amount", "库存金额", 100, MONEY),
           ("purchase_amt", "累计购入", 100, MONEY),
           ("nearest_expire", "最近到期", 96, DATE), ("allergen", "过敏原", 70, TEXT)],
          filters=(FILTER_KEYWORD,),
          note="按流水汇总的实时结存，等于批次余量之和；累计购入 = 历次入库数量 × 入库单价")
def _ingredient_stock(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    keyword = opt.get(FILTER_KEYWORD, "")
    sql = """
        SELECT i.category, i.name, i.unit, i.safety_stock, i.current_price,
               ROUND(COALESCE(SUM(t.quantity), 0), 3) AS balance,
               ROUND(COALESCE(SUM(t.quantity), 0) * i.current_price, 2) AS amount,
               (SELECT ROUND(COALESCE(SUM(t2.quantity * t2.unit_price), 0), 2)
                FROM stock_transaction t2
                WHERE t2.ingredient_id = i.id AND t2.tx_type = 'in') AS purchase_amt,
               (SELECT MIN(b.expire_date) FROM stock_batch b
                WHERE b.ingredient_id = i.id AND b.remaining > 0) AS nearest_expire,
               CASE i.is_allergen WHEN 1 THEN '是' ELSE '' END AS allergen
        FROM ingredient i
        LEFT JOIN stock_transaction t ON t.ingredient_id = i.id
        WHERE i.is_active = 1
    """
    params: list[Any] = []
    if keyword.strip():
        sql += " AND (i.name LIKE ? OR i.category LIKE ?)"
        params += [_like(keyword), _like(keyword)]
    sql += " GROUP BY i.id ORDER BY i.category, i.name"
    out = []
    for row in _rows(conn, sql, params):
        row["status"] = _stock_status(float(row["balance"]),
                                      float(row["safety_stock"]))
        out.append(row)
    return out


@register("stock_flow", "出入库流水账", "库存与成本",
          [("occurred_at", "发生时间", 148, TEXT), ("name", "食材", 110, TEXT),
           ("tx_label", "类型", 66, TEXT), ("quantity", "数量", 80, NUM),
           ("unit", "单位", 50, TEXT), ("unit_price", "单价", 80, MONEY),
           ("amount", "金额", 92, MONEY), ("batch_no", "批次", 120, TEXT),
           ("operator", "经办人", 80, TEXT), ("note", "摘要", 220, TEXT)],
          note="含入库、出库、报损、盘盈亏与冲正；流水不可改，只能冲正")
def _stock_flow(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT t.occurred_at, i.name, t.tx_type, t.quantity, i.unit,
               t.unit_price, ROUND(t.quantity * t.unit_price, 2) AS amount,
               COALESCE(b.batch_no, '') AS batch_no, t.operator, t.note
        FROM stock_transaction t
        JOIN ingredient i ON i.id = t.ingredient_id
        LEFT JOIN stock_batch b ON b.id = t.batch_id
        WHERE date(t.occurred_at) BETWEEN ? AND ?
    """
    params: list[Any] = [opt.get(FILTER_START), opt.get(FILTER_END)]
    keyword = opt.get(FILTER_KEYWORD, "")
    if keyword.strip():
        sql += " AND (i.name LIKE ? OR t.note LIKE ? OR t.operator LIKE ?)"
        params += [_like(keyword)] * 3
    sql += " ORDER BY t.occurred_at DESC, t.id DESC"
    out = []
    for row in _rows(conn, sql, params):
        row["tx_label"] = TX_LABEL.get(str(row["tx_type"]), row["tx_type"])
        row["amount"] = abs(float(row["amount"]))
        out.append(row)
    return out


@register("waste_ledger", "报损台账", "库存与成本",
          [("occurred_at", "发生时间", 148, TEXT), ("name", "食材", 110, TEXT),
           ("quantity", "报损数量", 92, NUM), ("unit", "单位", 50, TEXT),
           ("amount", "损失金额", 100, MONEY), ("batch_no", "批次", 120, TEXT),
           ("operator", "经办人", 80, TEXT), ("reason", "原因", 240, TEXT)],
          note="报损金额按批次成本价计算，用于月度损耗分析")
def _waste_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT t.occurred_at, i.name, ABS(t.quantity) AS quantity, i.unit,
               ROUND(ABS(t.quantity) * t.unit_price, 2) AS amount,
               COALESCE(b.batch_no, '') AS batch_no, t.operator, t.note AS reason
        FROM stock_transaction t
        JOIN ingredient i ON i.id = t.ingredient_id
        LEFT JOIN stock_batch b ON b.id = t.batch_id
        WHERE t.tx_type = 'waste' AND date(t.occurred_at) BETWEEN ? AND ?
        ORDER BY t.occurred_at DESC
    """
    return _rows(conn, sql, [opt.get(FILTER_START), opt.get(FILTER_END)])


@register("stocktake_ledger", "盘点盈亏表", "库存与成本",
          [("occurred_at", "盘点时间", 148, TEXT), ("name", "食材", 110, TEXT),
           ("quantity", "盈亏数量", 92, NUM), ("unit", "单位", 50, TEXT),
           ("amount", "盈亏金额", 100, MONEY), ("operator", "盘点人", 80, TEXT),
           ("note", "说明", 260, TEXT)])
def _stocktake_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT t.occurred_at, i.name, t.quantity, i.unit,
               ROUND(t.quantity * i.current_price, 2) AS amount,
               t.operator, t.note
        FROM stock_transaction t JOIN ingredient i ON i.id = t.ingredient_id
        WHERE t.tx_type = 'adjust' AND date(t.occurred_at) BETWEEN ? AND ?
        ORDER BY t.occurred_at DESC
    """
    return _rows(conn, sql, [opt.get(FILTER_START), opt.get(FILTER_END)])


# ================================================================ 采购
@register("purchase_summary", "采购汇总（按供应商）", "采购与供应商",
          [("supplier", "供应商", 160, TEXT), ("orders", "订单数", 72, INT),
           ("amount", "下单金额", 110, MONEY), ("received", "已收金额", 110, MONEY),
           ("qty", "订购量", 90, NUM), ("received_qty", "实收量", 90, NUM),
           ("rate", "到货率", 80, TEXT)])
def _purchase_summary(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT s.name AS supplier,
               COUNT(DISTINCT o.id) AS orders,
               ROUND(SUM(oi.qty * oi.unit_price), 2) AS amount,
               ROUND(SUM(oi.received_qty * oi.unit_price), 2) AS received,
               ROUND(SUM(oi.qty), 3) AS qty,
               ROUND(SUM(oi.received_qty), 3) AS received_qty
        FROM purchase_order o
        JOIN supplier s ON s.id = o.supplier_id
        JOIN purchase_order_item oi ON oi.order_id = o.id
        WHERE o.status <> '已取消' AND o.order_date BETWEEN ? AND ?
        GROUP BY s.id ORDER BY amount DESC
    """
    out = _rows(conn, sql, [opt.get(FILTER_START), opt.get(FILTER_END)])
    for row in out:
        qty = float(row["qty"] or 0)
        row["rate"] = f"{float(row['received_qty'] or 0) / qty * 100:.1f}%" if qty else "—"
    return out


@register("purchase_detail", "采购明细账", "采购与供应商",
          [("order_date", "下单日期", 96, DATE), ("po_no", "订单号", 130, TEXT),
           ("supplier", "供应商", 150, TEXT), ("name", "食材", 110, TEXT),
           ("qty", "订购量", 82, NUM), ("received_qty", "实收量", 82, NUM),
           ("unit", "单位", 50, TEXT), ("unit_price", "单价", 84, MONEY),
           ("amount", "金额", 96, MONEY), ("status", "状态", 80, TEXT),
           ("expect_date", "预计到货", 96, DATE)])
def _purchase_detail(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT o.order_date, o.po_no, s.name AS supplier, i.name,
               oi.qty, oi.received_qty, i.unit, oi.unit_price,
               ROUND(oi.qty * oi.unit_price, 2) AS amount, o.status, o.expect_date
        FROM purchase_order o
        JOIN supplier s ON s.id = o.supplier_id
        JOIN purchase_order_item oi ON oi.order_id = o.id
        JOIN ingredient i ON i.id = oi.ingredient_id
        WHERE o.order_date BETWEEN ? AND ?
    """
    params: list[Any] = [opt.get(FILTER_START), opt.get(FILTER_END)]
    keyword = opt.get(FILTER_KEYWORD, "")
    if keyword.strip():
        sql += " AND (s.name LIKE ? OR o.po_no LIKE ? OR i.name LIKE ?)"
        params += [_like(keyword)] * 3
    sql += " ORDER BY o.order_date DESC, o.po_no, i.name"
    return _rows(conn, sql, params)


@register("supplier_ledger", "供应商台账", "采购与供应商",
          [("name", "供应商", 160, TEXT), ("category", "供货类别", 96, TEXT),
           ("contact", "联系人", 80, TEXT), ("phone", "电话", 110, TEXT),
           ("rating", "评级", 64, TEXT), ("contract_end", "合同到期", 96, DATE),
           ("certs", "资质份数", 80, INT), ("expiring", "临期资质", 80, INT),
           ("amount_ytd", "本年采购额", 110, MONEY)],
          filters=(FILTER_KEYWORD,),
          note="临期资质指 30 天内到期或已过期，需要及时换证")
def _supplier_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT s.name, s.category, s.contact, s.phone, s.rating, s.contract_end,
               (SELECT COUNT(*) FROM supplier_cert c WHERE c.supplier_id = s.id)
                   AS certs,
               (SELECT COUNT(*) FROM supplier_cert c WHERE c.supplier_id = s.id
                AND julianday(c.expire_date) - julianday(date('now','localtime'))
                    <= 30) AS expiring,
               ROUND(COALESCE((SELECT SUM(oi.qty * oi.unit_price)
                    FROM purchase_order o
                    JOIN purchase_order_item oi ON oi.order_id = o.id
                    WHERE o.supplier_id = s.id AND o.status <> '已取消'
                      AND strftime('%Y', o.order_date) = strftime('%Y','now','localtime')), 0), 2)
                   AS amount_ytd
        FROM supplier s WHERE s.is_active = 1
    """
    params: list[Any] = []
    keyword = opt.get(FILTER_KEYWORD, "")
    if keyword.strip():
        sql += " AND (s.name LIKE ? OR s.category LIKE ?)"
        params += [_like(keyword)] * 2
    sql += " ORDER BY amount_ytd DESC, s.name"
    return _rows(conn, sql, params)


# ================================================================ 成本
@register("dish_cost", "菜品成本卡", "库存与成本",
          [("name", "菜品", 130, TEXT), ("category", "分类", 80, TEXT),
           ("cost_price", "单份成本", 100, MONEY), ("sale_price", "售价", 88, MONEY),
           ("gross", "单份毛利", 96, MONEY), ("margin", "毛利率", 80, TEXT),
           ("items", "配料数", 72, INT), ("allergen_tags", "过敏原", 90, TEXT)],
          filters=(FILTER_KEYWORD,),
          note="成本 = Σ(净用量 ÷ 出成率 × 食材参考单价)，随最新报价自动重算")
def _dish_cost(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT d.name, d.category, d.cost_price, d.sale_price,
               ROUND(d.sale_price - d.cost_price, 2) AS gross,
               (SELECT COUNT(*) FROM recipe_item r WHERE r.dish_id = d.id) AS items,
               d.allergen_tags
        FROM dish d WHERE d.is_active = 1
    """
    params: list[Any] = []
    keyword = opt.get(FILTER_KEYWORD, "")
    if keyword.strip():
        sql += " AND (d.name LIKE ? OR d.category LIKE ?)"
        params += [_like(keyword)] * 2
    sql += " ORDER BY d.category, d.name"
    out = _rows(conn, sql, params)
    for row in out:
        price = float(row["sale_price"] or 0)
        row["margin"] = (f"{(price - float(row['cost_price'])) / price * 100:.1f}%"
                         if price else "—")
    return out


@register("menu_cost", "菜单成本与预计毛利", "库存与成本",
          [("menu_date", "供餐日期", 96, DATE), ("meal", "餐次", 64, TEXT),
           ("title", "菜单", 150, TEXT), ("status", "状态", 76, TEXT),
           ("dishes", "菜品数", 72, INT), ("portions", "份数", 80, INT),
           ("cost", "预计成本", 104, MONEY), ("revenue", "预计收入", 104, MONEY),
           ("gross", "预计毛利", 104, MONEY), ("margin", "毛利率", 80, TEXT)],
          note="按菜单计划份数 × 单份成本估算，用于定价与成本控制")
def _menu_cost(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT m.menu_date, m.meal_type, m.title, m.status,
               COUNT(mi.id) AS dishes,
               COALESCE(SUM(mi.planned_portions), 0) AS portions,
               ROUND(COALESCE(SUM(mi.planned_portions * d.cost_price), 0), 2) AS cost,
               ROUND(COALESCE(SUM(mi.planned_portions * d.sale_price), 0), 2) AS revenue
        FROM menu m LEFT JOIN menu_item mi ON mi.menu_id = m.id
        LEFT JOIN dish d ON d.id = mi.dish_id
        WHERE (m.menu_date IS NULL OR m.menu_date BETWEEN ? AND ?)
        GROUP BY m.id ORDER BY m.menu_date DESC, m.meal_type
    """
    out = _rows(conn, sql, [opt.get(FILTER_START), opt.get(FILTER_END)])
    for row in out:
        row["meal"] = MEAL_LABEL.get(str(row["meal_type"]), row["meal_type"])
        revenue = float(row["revenue"] or 0)
        row["gross"] = round(revenue - float(row["cost"] or 0), 2)
        row["margin"] = (f"{row['gross'] / revenue * 100:.1f}%"
                         if revenue else "—")
    return out


# ================================================================ 人事
@register("staff_roster", "员工花名册", "员工与食安",
          [("emp_no", "工号", 80, TEXT), ("name", "姓名", 90, TEXT),
           ("gender", "性别", 56, TEXT), ("dept", "部门", 100, TEXT),
           ("position", "岗位", 100, TEXT), ("phone", "电话", 110, TEXT),
           ("hire_date", "入职日期", 96, DATE), ("status", "状态", 72, TEXT),
           ("cert_state", "健康证", 120, TEXT)],
          filters=(FILTER_KEYWORD,),
          note="健康证状态以最近一张证件为准，30 天内到期标黄")
def _staff_roster(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    from core.services import hr as hr_service
    sql = """
        SELECT e.emp_no, e.name, e.gender, e.dept, e.position, e.phone,
               e.hire_date, e.status,
               (SELECT c.expire_date FROM health_cert c
                WHERE c.employee_id = e.id ORDER BY c.expire_date DESC LIMIT 1)
                   AS cert_expire
        FROM employee e WHERE 1 = 1
    """
    params: list[Any] = []
    keyword = opt.get(FILTER_KEYWORD, "")
    if keyword.strip():
        sql += " AND (e.name LIKE ? OR e.emp_no LIKE ? OR e.dept LIKE ?)"
        params += [_like(keyword)] * 3
    sql += " ORDER BY (e.status = '离职'), e.emp_no"
    out = _rows(conn, sql, params)
    for row in out:
        row["cert_state"] = hr_service.cert_badge(row.pop("cert_expire"))[0]
    return out


@register("cert_ledger", "健康证台账", "员工与食安",
          [("emp_no", "工号", 80, TEXT), ("name", "姓名", 90, TEXT),
           ("dept", "部门", 100, TEXT), ("position", "岗位", 100, TEXT),
           ("cert_no", "证号", 140, TEXT), ("issue_date", "发证日期", 96, DATE),
           ("expire_date", "有效期至", 96, DATE), ("left_days", "剩余天数", 84, INT),
           ("state", "状态", 90, TEXT), ("issuer", "发证机构", 140, TEXT)],
          filters=(FILTER_KEYWORD,),
          note="未办证人员在检查时属重大不符合项")
def _cert_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT e.emp_no, e.name, e.dept, e.position, c.cert_no, c.issue_date,
               c.expire_date, c.issuer,
               CAST(julianday(c.expire_date)
                    - julianday(date('now','localtime')) AS INTEGER) AS left_days
        FROM employee e
        LEFT JOIN health_cert c ON c.id = (
            SELECT id FROM health_cert WHERE employee_id = e.id
            ORDER BY expire_date DESC LIMIT 1)
        WHERE e.status <> '离职'
    """
    params: list[Any] = []
    keyword = opt.get(FILTER_KEYWORD, "")
    if keyword.strip():
        sql += " AND (e.name LIKE ? OR e.emp_no LIKE ? OR e.dept LIKE ?)"
        params += [_like(keyword)] * 3
    sql += " ORDER BY COALESCE(c.expire_date, '0000-00-00'), e.emp_no"
    out = _rows(conn, sql, params)
    for row in out:
        if row["expire_date"] is None:
            row["left_days"] = ""
            row["state"] = "未办证"
            continue
        left = int(row["left_days"] or 0)
        row["left_days"] = left
        row["state"] = ("已过期" if left < 0
                        else "临期" if left <= 30 else "有效")
    return out


@register("morning_check", "晨检记录表", "员工与食安",
          [("check_date", "日期", 96, DATE), ("emp_no", "工号", 80, TEXT),
           ("name", "姓名", 90, TEXT), ("dept", "部门", 100, TEXT),
           ("temperature", "体温(℃)", 80, NUM), ("hand_wound", "手部伤口", 80, TEXT),
           ("health_status", "健康状况", 90, TEXT), ("handled", "异常处理", 180, TEXT),
           ("handler", "检查人", 80, TEXT)],
          note="体温 ≥37.3℃、手部有伤口或健康状况异常，必须填写处理措施")
def _morning_check(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT m.check_date, e.emp_no, e.name, e.dept, m.temperature,
               CASE m.hand_wound WHEN 1 THEN '有' ELSE '无' END AS hand_wound,
               m.health_status, m.handled, m.handler
        FROM morning_check m JOIN employee e ON e.id = m.employee_id
        WHERE m.check_date BETWEEN ? AND ?
        ORDER BY m.check_date DESC, e.emp_no
    """
    return _rows(conn, sql, [opt.get(FILTER_START), opt.get(FILTER_END)])


# ================================================================ 食安
@register("sample_ledger", "留样台账", "员工与食安",
          [("sample_date", "留样日期", 96, DATE), ("meal", "餐次", 64, TEXT),
           ("dish_name", "留样菜品", 140, TEXT), ("sample_time", "留样时间", 130, TEXT),
           ("qty", "留样量", 76, NUM), ("unit", "单位", 50, TEXT),
           ("sampler", "留样人", 80, TEXT), ("keep_hours", "保存(小时)", 84, INT),
           ("destroy_at", "销毁时间", 130, TEXT), ("destroyer", "销毁人", 80, TEXT),
           ("state", "状态", 84, TEXT)],
          note="每餐每道菜留样不少于 125g、冷藏保存 48 小时")
def _sample_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT sample_date, meal_type, dish_name, sample_time, qty, unit,
               sampler, keep_hours, destroy_at, destroyer
        FROM food_sample WHERE sample_date BETWEEN ? AND ?
        ORDER BY sample_date DESC, sample_time
    """
    out = _rows(conn, sql, [opt.get(FILTER_START), opt.get(FILTER_END)])
    today = date.today()
    for row in out:
        row["meal"] = MEAL_LABEL.get(str(row["meal_type"]), row["meal_type"])
        if row["destroy_at"]:
            row["state"] = "已销毁"
            continue
        try:
            days = (today - date.fromisoformat(str(row["sample_date"]))).days
        except ValueError:
            days = 0
        row["state"] = "待销毁" if days * 24 >= int(row["keep_hours"] or 48) \
            else "保存中"
    return out


@register("disinfection_ledger", "消毒记录表", "员工与食安",
          [("start_time", "开始时间", 130, TEXT), ("kind", "类别", 76, TEXT),
           ("object_name", "消毒对象", 140, TEXT), ("method", "方式", 100, TEXT),
           ("duration_min", "时长(分)", 80, INT), ("temperature", "温度(℃)", 80, NUM),
           ("operator", "操作人", 80, TEXT), ("result", "结果", 76, TEXT),
           ("note", "备注", 160, TEXT)],
          note="餐具热力消毒需 100℃ 保持 10 分钟以上，或消毒柜按说明执行")
def _disinfection_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT start_time, kind, object_name, method, duration_min, temperature,
               operator, result, note
        FROM food_disinfection WHERE date(start_time) BETWEEN ? AND ?
        ORDER BY start_time DESC
    """
    return _rows(conn, sql, [opt.get(FILTER_START), opt.get(FILTER_END)])


@register("selfcheck_ledger", "自查整改台账", "员工与食安",
          [("check_date", "检查日期", 96, DATE), ("scope", "检查范围", 110, TEXT),
           ("issue", "发现问题", 220, TEXT), ("level", "级别", 64, TEXT),
           ("deadline", "整改期限", 96, DATE), ("rectified_at", "整改时间", 130, TEXT),
           ("rectifier", "整改人", 80, TEXT), ("result", "状态", 78, TEXT),
           ("overdue", "超期天数", 80, INT)],
          note="超期未整改会计入预警池，检查时需提供闭环证据")
def _selfcheck_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT check_date, scope, issue, level, deadline, rectified_at, rectifier,
               result,
               CASE WHEN result = '待整改' AND deadline <> ''
                    THEN CAST(julianday(date('now','localtime'))
                              - julianday(deadline) AS INTEGER)
                    ELSE 0 END AS overdue
        FROM food_selfcheck WHERE check_date BETWEEN ? AND ?
        ORDER BY check_date DESC
    """
    out = _rows(conn, sql, [opt.get(FILTER_START), opt.get(FILTER_END)])
    for row in out:
        row["overdue"] = max(int(row["overdue"] or 0), 0)
    return out


@register("companion_ledger", "陪餐记录表", "员工与食安",
          [("meal_date", "就餐日期", 96, DATE), ("meal", "餐次", 64, TEXT),
           ("companion", "陪餐人", 90, TEXT), ("dept", "部门", 110, TEXT),
           ("score", "评分", 64, INT), ("feedback", "意见与整改", 280, TEXT)],
          note="校领导与家长陪餐记录，是食堂管理的必查台账")
def _companion_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT meal_date, meal_type, companion, dept, score, feedback
        FROM food_companion WHERE meal_date BETWEEN ? AND ?
        ORDER BY meal_date DESC
    """
    out = _rows(conn, sql, [opt.get(FILTER_START), opt.get(FILTER_END)])
    for row in out:
        row["meal"] = MEAL_LABEL.get(str(row["meal_type"]), row["meal_type"])
    return out


# ================================================================ 预警
@register("alert_summary", "预警汇总表", "预警与审计",
          [("kind", "预警类型", 100, TEXT), ("level", "级别", 66, TEXT),
           ("subject", "对象", 180, TEXT), ("message", "内容", 300, TEXT),
           ("due_date", "到期日", 96, DATE), ("status", "状态", 76, TEXT),
           ("created_at", "生成时间", 148, TEXT), ("handler", "处理人", 80, TEXT)],
          filters=(FILTER_KEYWORD,),
          note="由定时任务扫描生成，处理完自动从待办清单消失")
def _alert_summary(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT kind, level, subject, message, due_date, status, created_at, handler
        FROM alert WHERE 1 = 1
    """
    params: list[Any] = []
    keyword = opt.get(FILTER_KEYWORD, "")
    if keyword.strip():
        sql += " AND (subject LIKE ? OR message LIKE ? OR kind LIKE ?)"
        params += [_like(keyword)] * 3
    sql += (" ORDER BY (status <> '待处理'), "
            "CASE level WHEN '严重' THEN 0 WHEN '警告' THEN 1 ELSE 2 END, due_date")
    return _rows(conn, sql, params)


@register("audit_trail", "操作审计日志", "预警与审计",
          [("at", "时间", 148, TEXT), ("operator", "操作员", 90, TEXT),
           ("module", "模块", 90, TEXT), ("action", "动作", 130, TEXT),
           ("target", "对象", 180, TEXT), ("detail", "详情", 300, TEXT)],
          filters=(FILTER_START, FILTER_END, FILTER_KEYWORD),
          note="所有增删改与审批都会留痕，用于责任追溯")
def _audit_trail(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    sql = """
        SELECT at, operator, module, action, target, detail FROM audit_log
        WHERE date(at) BETWEEN ? AND ?
    """
    params: list[Any] = [opt.get(FILTER_START), opt.get(FILTER_END)]
    keyword = opt.get(FILTER_KEYWORD, "")
    if keyword.strip():
        sql += " AND (operator LIKE ? OR action LIKE ? OR target LIKE ?)"
        params += [_like(keyword)] * 3
    sql += " ORDER BY at DESC, id DESC"
    return _rows(conn, sql, params)


# ---------------------------------------------------------------- 收支与利润
@register("daily_profit", "每日收支利润", "收支与利润",
          [("day", "日期", 100, DATE), ("income", "收入", 104, MONEY),
           ("food_cost", "食材成本", 100, MONEY), ("payroll", "人工工资", 100, MONEY),
           ("other_cost", "其他支出", 100, MONEY), ("expense", "支出合计", 104, MONEY),
           ("profit", "利润", 104, MONEY), ("margin", "利润率", 84, TEXT)],
          note="利润 = 收入 − 支出；利润率 = 利润 ÷ 收入（含人工与其他支出的净口径）")
def _daily_profit(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    from core.services import finance as finance_svc
    rows = finance_svc.daily_rows(conn, opt.get(FILTER_START),
                                  opt.get(FILTER_END))
    for row in rows:
        row["margin"] = f"{float(row.get('margin') or 0):.1f}%"
    return rows


@register("monthly_profit", "月度收支汇总", "收支与利润",
          [("ym", "月份", 90, TEXT), ("income", "收入", 110, MONEY),
           ("food_cost", "食材成本", 104, MONEY), ("payroll", "人工工资", 104, MONEY),
           ("other_cost", "其他支出", 104, MONEY), ("expense", "支出合计", 110, MONEY),
           ("profit", "利润", 110, MONEY), ("margin", "利润率", 84, TEXT),
           ("portions", "售出份数", 96, INT), ("avg_price", "客单价", 90, MONEY)],
          filters=(FILTER_START, FILTER_END),
          note="按月对比收入、成本与利润，看趋势比单看某一天更靠谱")
def _monthly_profit(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    from core.services import finance as finance_svc
    start = (opt.get(FILTER_START) or "")[:7]
    end = (opt.get(FILTER_END) or "")[:7]
    rows = finance_svc.monthly_rows(conn, 36)
    out = []
    for row in rows:
        ym = str(row["ym"])
        if start and ym < start:
            continue
        if end and ym > end:
            continue
        row["margin"] = f"{float(row.get('margin') or 0):.1f}%"
        out.append(row)
    return out


@register("expense_ledger", "支出明细账", "收支与利润",
          [("expense_date", "日期", 100, DATE), ("category", "支出类别", 100, TEXT),
           ("amount", "金额", 100, MONEY), ("payee", "收款方", 150, TEXT),
           ("method", "支付方式", 90, TEXT), ("source", "来源", 96, TEXT),
           ("operator", "登记人", 90, TEXT), ("note", "备注", 220, TEXT)])
def _expense_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    from core.data import finance as fin
    rows = fin.list_expenses(conn, opt.get(FILTER_START), opt.get(FILTER_END),
                             keyword=opt.get(FILTER_KEYWORD, ""), limit=5000)
    return [dict(r) for r in rows]


@register("payroll_ledger", "工资发放表", "收支与利润",
          [("month", "月份", 84, TEXT), ("emp_name", "姓名", 86, TEXT),
           ("dept", "部门", 100, TEXT), ("base_salary", "基本工资", 96, MONEY),
           ("post_allow", "岗位津贴", 96, MONEY), ("overtime_pay", "加班费", 90, MONEY),
           ("bonus", "奖金", 86, MONEY), ("attendance_deduct", "考勤扣款", 96, MONEY),
           ("insurance", "社保", 86, MONEY), ("other_deduct", "其他扣款", 96, MONEY),
           ("gross", "应发", 100, MONEY), ("net", "实发", 100, MONEY),
           ("status", "状态", 76, TEXT), ("paid_at", "发放日期", 100, DATE)],
          filters=(FILTER_START, FILTER_END, FILTER_KEYWORD),
          note="期间按发放月份筛选；状态为「待发」的还没有形成支出")
def _payroll_ledger(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    from core.data import finance as fin
    start = (opt.get(FILTER_START) or "")[:7]
    end = (opt.get(FILTER_END) or "")[:7]
    rows = fin.list_payroll(conn, keyword=opt.get(FILTER_KEYWORD, ""))
    out = []
    for row in rows:
        month = str(row["month"])
        if start and month < start:
            continue
        if end and month > end:
            continue
        out.append(dict(row))
    return out


# ---------------------------------------------------------------- 经营分析
@register("dish_sales", "菜品销量排行", "经营分析",
          [("name", "菜品", 160, TEXT), ("category", "分类", 80, TEXT),
           ("portions", "销量(份)", 96, INT), ("per_day", "日均", 80, NUM),
           ("amount", "销售额", 106, MONEY), ("cost", "材料成本", 106, MONEY),
           ("gross", "毛利", 106, MONEY), ("margin", "毛利率", 84, TEXT)],
          note="卖得多但毛利率低的菜，要重点看配料与定价")
def _dish_sales(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    from core.services import analytics
    rows = analytics.sales_rank(conn, opt.get(FILTER_START),
                                opt.get(FILTER_END), limit=500)
    for row in rows:
        row["margin"] = f"{float(row.get('margin') or 0):.1f}%"
    return rows


@register("ingredient_purchase", "配料采购汇总", "经营分析",
          [("name", "食材", 150, TEXT), ("category", "分类", 84, TEXT),
           ("qty", "入库量", 100, NUM), ("unit", "单位", 60, TEXT),
           ("amount", "入库金额", 110, MONEY), ("batches", "批次数", 84, INT),
           ("last_price", "最近进价", 100, MONEY), ("share", "金额占比", 90, TEXT)],
          note="按入库批次汇总，含采购收货与独立入库")
def _ingredient_purchase(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    from core.services import analytics
    rows = analytics.purchase_stats(conn, opt.get(FILTER_START),
                                    opt.get(FILTER_END), limit=1000)
    for row in rows:
        row["share"] = f"{float(row.get('share') or 0):.1f}%"
    return rows


@register("slow_dish", "滞销菜品", "经营分析",
          [("name", "菜品", 160, TEXT), ("category", "分类", 84, TEXT),
           ("portions", "期间销量", 96, INT), ("last_sale", "最后卖出", 110, DATE),
           ("tip", "建议", 300, TEXT)],
          note="在售且有配料表、但期间几乎没卖动的菜品，排菜单时先别再排")
def _slow_dish(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    from core.services import analytics
    start, end = opt.get(FILTER_START), opt.get(FILTER_END)
    try:
        span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    except (TypeError, ValueError):
        span = 30
    return analytics.slow_movers(conn, max(1, span), min_portions=10, limit=200)


@register("restock_plan", "备货建议（按销量）", "经营分析",
          [("name", "食材", 150, TEXT), ("category", "分类", 84, TEXT),
           ("balance", "当前结存", 100, NUM), ("daily", "日均用量", 100, NUM),
           ("days_left", "可用天数", 96, NUM), ("suggest_qty", "建议进货", 106, NUM),
           ("unit", "单位", 60, TEXT), ("amount", "预计金额", 110, MONEY)],
          filters=(FILTER_START, FILTER_END),
          note="日均用量由「卖出份数 × 每份用量 ÷ 出成率」反推，"
               "比出库登记更贴近真实消耗")
def _restock_plan(conn: sqlite3.Connection, opt: dict) -> list[dict]:
    from core.services import analytics
    start, end = opt.get(FILTER_START), opt.get(FILTER_END)
    try:
        span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    except (TypeError, ValueError):
        span = 30
    return analytics.restock_advice(conn, 7, max(1, span))


# ================================================================ 执行
def run(conn: sqlite3.Connection, code: str, **filters: str) -> dict:
    """跑一张报表：返回列定义、数据行、合计与筛选说明。"""
    if code not in REPORTS:
        raise KeyError(f"未知报表：{code}")
    conf = REPORTS[code]
    opt = default_filters()
    opt.update({k: ("" if v is None else str(v)) for k, v in filters.items()})
    rows = conf["provider"](conn, opt)
    rows = [dict(r) for r in rows]

    totals: dict[str, float] = {}
    for key, _title, _width, kind in conf["columns"]:
        if kind in (NUM, MONEY, INT):
            total = 0.0
            for row in rows:
                try:
                    total += float(row.get(key) or 0)
                except (TypeError, ValueError):
                    continue
            totals[key] = round(total, 2)

    return {
        "code": code, "name": conf["name"], "group": conf["group"],
        "note": conf["note"], "columns": conf["columns"],
        "rows": rows, "totals": totals, "count": len(rows),
        "filters": opt,
        "filter_text": describe(opt, conf["filters"]),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def describe(opt: dict, keys: Iterable[str]) -> str:
    bits = []
    if FILTER_START in keys or FILTER_END in keys:
        bits.append(f"期间 {opt.get(FILTER_START) or '不限'} 至 "
                    f"{opt.get(FILTER_END) or '不限'}")
    if FILTER_KEYWORD in keys and (opt.get(FILTER_KEYWORD) or "").strip():
        bits.append(f"关键字「{opt[FILTER_KEYWORD].strip()}」")
    return "　".join(bits)


def summary_line(report: dict) -> str:
    bits = [f"共 {report['count']} 行"]
    skip = ("price", "单价", "售价", "报价", "参考")
    for key, title, _w, kind in report["columns"]:
        if kind != MONEY or any(s in title or s in key for s in skip):
            continue
        if report["totals"].get(key):
            bits.append(f"{title}合计 {report['totals'][key]:,.2f} 元")
    return "　·　".join(bits)


# ================================================================ XLSX
_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _esc(text: Any) -> str:
    return html_lib.escape(_XML_BAD.sub("", str(text)), quote=False)


def _col(index: int) -> str:
    """0 → A，25 → Z，26 → AA。"""
    out = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def _cell(ref: str, value: Any, style: int, kind: str) -> str:
    if value is None or value == "":
        return f'<c r="{ref}" s="{style}"/>'
    if kind in (NUM, MONEY, INT):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return (f'<c r="{ref}" s="{style}" t="inlineStr">'
                    f'<is><t>{_esc(value)}</t></is></c>')
        if kind == INT:
            number = int(round(number))
        return f'<c r="{ref}" s="{style}"><v>{number}</v></c>'
    return (f'<c r="{ref}" s="{style}" t="inlineStr">'
            f'<is><t xml:space="preserve">{_esc(value)}</t></is></c>')


def _sheet_xml(report: dict) -> tuple[str, int]:
    columns = report["columns"]
    rows = report["rows"]
    width = len(columns)
    last_col = _col(width - 1)
    last_row = len(rows) + 3               # 1 标题 / 2 说明 / 3 表头 / 4+ 数据

    heights: dict[int, float] = {1: 28, 2: 18, 3: 26}
    body: list[str] = []

    # 标题
    title_cells = [f'<c r="A1" s="6" t="inlineStr"><is><t>{_esc(report["name"])}'
                   f'</t></is></c>']
    body.append('<row r="1" ht="28" customHeight="1">' + "".join(title_cells) + '</row>')

    # 说明
    row_note = report.get("row_note") or f"共 {len(rows)} 行"
    note = f'{report["filter_text"]}　生成时间 {report["generated_at"]}　{row_note}'
    body.append(f'<row r="2" ht="18" customHeight="1">'
                f'<c r="A2" s="7" t="inlineStr"><is><t>{_esc(note)}</t></is></c></row>')

    # 表头
    head = []
    for index, (_key, title, _w, _kind) in enumerate(columns):
        head.append(f'<c r="{_col(index)}3" s="1" t="inlineStr">'
                    f'<is><t>{_esc(title)}</t></is></c>')
    body.append('<row r="3" ht="26" customHeight="1">' + "".join(head) + '</row>')

    # 数据
    for offset, row in enumerate(rows, start=4):
        cells = []
        for index, (key, _title, _w, kind) in enumerate(columns):
            style = {TEXT: 2, DATE: 9, NUM: 3, MONEY: 4, INT: 5}[kind]
            cells.append(_cell(f"{_col(index)}{offset}", row.get(key), style, kind))
        body.append(f'<row r="{offset}">' + "".join(cells) + '</row>')

    # 合计行
    total_row = len(rows) + 4
    if report["totals"]:
        cells = []
        for index, (key, title, _w, kind) in enumerate(columns):
            if index == 0:
                cells.append(f'<c r="A{total_row}" s="8" t="inlineStr">'
                             f'<is><t>合计</t></is></c>')
            elif kind == MONEY:
                cells.append(f'<c r="{_col(index)}{total_row}" s="10">'
                             f'<v>{report["totals"].get(key, 0)}</v></c>')
            elif kind in (NUM, INT):
                cells.append(f'<c r="{_col(index)}{total_row}" s="11">'
                             f'<v>{report["totals"].get(key, 0)}</v></c>')
            else:
                cells.append(f'<c r="{_col(index)}{total_row}" s="8"/>')
        body.append(f'<row r="{total_row}" ht="22" customHeight="1">'
                    + "".join(cells) + '</row>')
        last_row = total_row

    cols = "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="{max(width_ // 7, 8)}" '
        f'customWidth="1"/>'
        for i, (_k, _t, width_, _kind) in enumerate(columns))

    xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>
<dimension ref="A1:{last_col}{last_row}"/>
<sheetViews><sheetView workbookViewId="0">
<pane ySplit="3" topLeftCell="A4" activePane="bottomLeft" state="frozen"/>
<selection pane="bottomLeft" activeCell="A4" sqref="A4"/>
</sheetView></sheetViews>
<sheetFormatPr defaultRowHeight="18"/>
<cols>{cols}</cols>
<sheetData>{''.join(body)}</sheetData>
<autoFilter ref="A3:{last_col}{max(len(rows) + 3, 3)}"/>
<mergeCells count="2"><mergeCell ref="A1:{last_col}1"/><mergeCell ref="A2:{last_col}2"/></mergeCells>
<printOptions horizontalCentered="1"/>
<pageMargins left="0.4" right="0.4" top="0.6" bottom="0.6" header="0.3" footer="0.3"/>
<pageSetup paperSize="9" orientation="landscape" fitToWidth="1" fitToHeight="0"/>
</worksheet>"""
    return xml, last_row


_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="1"><numFmt numFmtId="164" formatCode="#,##0.00"/></numFmts>
<fonts count="4">
<font><sz val="11"/><color rgb="FF2B211A"/><name val="微软雅黑"/></font>
<font><b/><sz val="11"/><color rgb="FF8C3D12"/><name val="微软雅黑"/></font>
<font><b/><sz val="16"/><color rgb="FF8C3D12"/><name val="微软雅黑"/></font>
<font><sz val="9"/><color rgb="FF7B7166"/><name val="微软雅黑"/></font>
</fonts>
<fills count="3">
<fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid">
<fgColor rgb="FFFBE9DA"/><bgColor indexed="64"/></patternFill></fill>
</fills>
<borders count="2">
<border><left/><right/><top/><bottom/><diagonal/></border>
<border><left style="thin"><color rgb="FFE3D3BF"/></left>
<right style="thin"><color rgb="FFE3D3BF"/></right>
<top style="thin"><color rgb="FFE3D3BF"/></top>
<bottom style="thin"><color rgb="FFE3D3BF"/></bottom><diagonal/></border>
</borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="12">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1"
 applyFill="1" applyBorder="1" applyAlignment="1">
 <alignment horizontal="center" vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"
 applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
<xf numFmtId="2" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"
 applyNumberFormat="1" applyAlignment="1">
 <alignment horizontal="right" vertical="center"/></xf>
<xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"
 applyNumberFormat="1" applyAlignment="1">
 <alignment horizontal="right" vertical="center"/></xf>
<xf numFmtId="1" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"
 applyNumberFormat="1" applyAlignment="1">
 <alignment horizontal="right" vertical="center"/></xf>
<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1"
 applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>
<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1"
 applyFill="1" applyBorder="1" applyAlignment="1">
 <alignment horizontal="center" vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"
 applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
<xf numFmtId="164" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1"
 applyFill="1" applyBorder="1" applyNumberFormat="1" applyAlignment="1">
 <alignment horizontal="right" vertical="center"/></xf>
<xf numFmtId="1" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1"
 applyFill="1" applyBorder="1" applyNumberFormat="1" applyAlignment="1">
 <alignment horizontal="right" vertical="center"/></xf>
</cellXfs>
<cellStyles count="1"><cellStyle name="常规" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def write_xlsx(path: str | Path, reports: Sequence[dict]) -> Path:
    """把一到多张报表写成同一个工作簿，每张报表一个 sheet。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not reports:
        raise ValueError("没有可导出的报表")

    sheet_xmls = [_sheet_xml(r)[0] for r in reports]
    names = _unique_names([r["name"] for r in reports])

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        + "".join(
            f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(len(reports)))
        + '<Override PartName="/xl/styles.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
          '<Override PartName="/docProps/core.xml" '
          'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
          '</Types>')

    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '</Relationships>')

    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>' + "".join(
            f'<sheet name="{_esc(n)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
            for i, n in enumerate(names))
        + '</sheets></workbook>')

    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{i + 1}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{i + 1}.xml"/>'
            for i in range(len(reports)))
        + f'<Relationship Id="rId{len(reports) + 1}" '
          'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
          'Target="styles.xml"/>'
          '</Relationships>')

    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f'<dc:title>{_esc(reports[0]["name"])}</dc:title>'
        '<dc:creator>食堂管理系统</dc:creator>'
        f'<dcterms:created xsi:type="dcterms:W3CDTF">'
        f'{datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")}</dcterms:created>'
        '</cp:coreProperties>')

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("docProps/core.xml", core)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/styles.xml", _STYLES)
        for index, xml in enumerate(sheet_xmls, start=1):
            zf.writestr(f"xl/worksheets/sheet{index}.xml", xml)
    return path


def _unique_names(names: Sequence[str]) -> list[str]:
    """sheet 名去重、去非法字符、截到 31 字以内（Excel 硬限制）。"""
    used: set[str] = set()
    out: list[str] = []
    for raw in names:
        name = re.sub(r"[\[\]:*?/\\]", "", str(raw))[:28] or "报表"
        candidate, index = name, 2
        while candidate in used:
            candidate = f"{name[:26]}({index})"
            index += 1
        used.add(candidate)
        out.append(candidate)
    return out


# ================================================================ 打印
_HTML_HEAD = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{title}</title>
<style>
  @page {{ size: A4 landscape; margin: 12mm 10mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
         color: #16211C; margin: 0; padding: 18px 22px; background: #fff; }}
  h1 {{ font-size: 20px; text-align: center; margin: 0 0 4px; letter-spacing: 2px; }}
  .meta {{ display: flex; justify-content: space-between; font-size: 12px;
           color: #556A63; margin: 2px 0 10px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  thead th {{ background: #E4F2EA; color: #14543E; font-weight: 600;
              border: 1px solid #BFD5C9; padding: 7px 6px; text-align: center;
              white-space: nowrap; }}
  tbody td {{ border: 1px solid #D6E3DB; padding: 6px; vertical-align: top; }}
  tbody tr:nth-child(even) {{ background: #F7FAF8; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  tr.total td {{ background: #E4F2EA; font-weight: 600; }}
  .foot {{ display: flex; justify-content: space-between; font-size: 12px;
           color: #556A63; margin-top: 14px; }}
  .sign {{ margin-top: 34px; display: flex; gap: 60px; font-size: 12px; }}
  .sign span {{ border-bottom: 1px solid #7A8C84; min-width: 150px;
                display: inline-block; }}
  @media screen {{ body {{ box-shadow: none; }} }}
</style></head><body>
<h1>{title}</h1>
<div class="meta"><span>{filter_text}</span>
<span>生成时间 {generated_at}　共 {count} 行</span></div>
<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>
{total}
<div class="sign"><span>制表人：</span><span>审核人：</span><span>负责人：</span></div>
<div class="foot"><span>校园餐厅食材与菜单管理系统</span>
<span>打印时间 {generated_at}</span></div>
</body></html>"""


def render_html(report: dict, title: str = "") -> str:
    columns = report["columns"]
    head = "".join(
        f'<th class="{"num" if kind in (NUM, MONEY, INT) else ""}">{_esc(name)}</th>'
        for _k, name, _w, kind in columns)
    body_rows = []
    for row in report["rows"]:
        cells = []
        for key, _name, _w, kind in columns:
            value = row.get(key)
            if value is None:
                value = ""
            klass = ' class="num"' if kind in (NUM, MONEY, INT) else ""
            if kind == MONEY and value != "":
                text = f"{float(value):,.2f}"
            elif kind == NUM and value != "":
                text = f"{float(value):.3f}".rstrip("0").rstrip(".")
            elif kind == INT and value != "":
                text = str(int(float(value)))
            else:
                text = str(value)
            cells.append(f"<td{klass}>{_esc(text)}</td>")
        body_rows.append("<tr>" + "".join(cells) + "</tr>")

    total_html = ""
    if report["totals"]:
        cells = []
        for index, (key, _name, _w, kind) in enumerate(columns):
            if index == 0:
                cells.append("<td>合计</td>")
            elif kind in (NUM, MONEY, INT):
                value = report["totals"].get(key, 0)
                text = f"{value:,.2f}" if kind == MONEY else f"{value:g}"
                cells.append(f'<td class="num">{text}</td>')
            else:
                cells.append("<td></td>")
        total_html = ('<tfoot><tr class="total">' + "".join(cells)
                      + "</tr></tfoot>")

    return _HTML_HEAD.format(
        title=_esc(title or report["name"]), head=head,
        body="".join(body_rows) or f'<tr><td colspan="{len(columns)}">无数据</td></tr>',
        total=total_html, count=report["count"],
        filter_text=_esc(report["filter_text"] or "全部记录"),
        generated_at=report["generated_at"])


def save_html(report: dict, path: str | Path, title: str = "") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(report, title), encoding="utf-8")
    return path


__all__ = ["REPORTS", "Column", "TEXT", "NUM", "MONEY", "INT", "DATE",
           "register", "meta", "groups", "codes_in", "default_filters",
           "run", "summary_line", "describe", "write_xlsx", "render_html",
           "save_html"]
