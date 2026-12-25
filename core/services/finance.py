"""收支与工资服务：营业登记、支出登记、日/月汇总、利润与工资表。

三条口径在模块顶部固定下来，全系统共用：
    收入  = sale_record.amount 求和
    支出  = expense_record.amount 求和（食材采购 + 人工工资 + 其他）
    利润  = 收入 − 支出
工资发放不另开账，直接落一条「人工工资」支出，账实一致。

所有写操作都自带事务；失败整体回滚，不会留下半条流水。
"""
from __future__ import annotations

import calendar
import sqlite3
from datetime import date, timedelta
from typing import Any, Sequence

from core.data import finance as fin
from core.data import sysm
from core.errors import ServiceError
from core.services import validate as v

MEAL_LABELS = fin.MEAL_LABELS
STD_WORK_DAYS = 22          # 没填考勤也没给标准工时时的默认月工作天数


# ---------------------------------------------------------------- 工具
def _month_range(month: str) -> tuple[str, str]:
    """'2026-11' → ('2026-11-01', '2026-11-30')，顺便校验格式。"""
    text = (month or "").strip()
    try:
        year, mon = int(text[:4]), int(text[5:7])
        last = calendar.monthrange(year, mon)[1]
    except (ValueError, IndexError):
        raise ServiceError("月份格式应为 YYYY-MM")
    return f"{year:04d}-{mon:02d}-01", f"{year:04d}-{mon:02d}-{last:02d}"


def this_month() -> str:
    return date.today().strftime("%Y-%m")


def month_range(month: str) -> tuple[str, str]:
    return _month_range(month)


def _weekdays(month: str) -> int:
    """当月周一至周五天数，作为标准出勤天数的默认值。"""
    start, end = _month_range(month)
    d0 = date.fromisoformat(start)
    d1 = date.fromisoformat(end)
    return sum(1 for i in range((d1 - d0).days + 1)
               if (d0 + timedelta(days=i)).weekday() < 5)


# ---------------------------------------------------------------- 收入
def record_sale(conn: sqlite3.Connection, values: dict[str, Any],
                operator: str = "admin") -> int:
    """登记一笔营业收入：给了菜品就带出单价与分类，也可只记餐次总额。"""
    sale_date = v.date_str(values.get("sale_date") or date.today().isoformat(),
                           "营业日期", required=True)
    meal_type = v.choice(values.get("meal_type"), "餐次",
                         ("breakfast", "lunch", "dinner", "snack"), default="lunch")
    channel = v.choice(values.get("channel"), "收款方式", fin.SALE_CHANNELS,
                       default="刷卡")
    dish_id = values.get("dish_id")
    dish_id = int(dish_id) if dish_id not in (None, "", 0, "0") else None

    dish_name, category, price_hint = "", "", 0.0
    if dish_id is not None:
        row = conn.execute("SELECT name, category, sale_price FROM dish WHERE id = ?",
                           (dish_id,)).fetchone()
        if row is None:
            raise ServiceError("菜品不存在，请刷新后重选")
        dish_name, category = str(row["name"]), str(row["category"])
        price_hint = float(row["sale_price"] or 0)
        recipe = conn.execute("SELECT COUNT(*) FROM recipe_item WHERE dish_id = ?",
                              (dish_id,)).fetchone()[0]
        if not recipe:
            raise ServiceError(f"「{dish_name}」还没维护配料，先到菜品库补上再登记销量")

    portions = v.integer(values.get("portions"), "份数", minimum=0, maximum=100000,
                         required=False, default=0)
    unit_price = v.number(values.get("unit_price"), "单价", required=False,
                          minimum=0, maximum=10000, digits=2,
                          default=price_hint)
    amount_in = v.number(values.get("amount"), "金额", required=False,
                         minimum=0, maximum=1e7, digits=2, default=0)
    if portions and unit_price:
        amount = round(portions * unit_price, 2)
    elif amount_in:
        amount = amount_in
    else:
        raise ServiceError("请填写份数或金额，至少一样")
    if amount <= 0:
        raise ServiceError("金额必须大于 0")

    data = {"sale_date": sale_date, "meal_type": meal_type, "dish_id": dish_id,
            "dish_name": dish_name, "category": category, "portions": portions,
            "unit_price": round(unit_price, 2), "amount": amount,
            "channel": channel, "operator": operator,
            "note": v.text(values.get("note"), "备注", maxlen=100)}
    with conn:
        sale_id = fin.insert_sale(conn, data)
        sysm.audit(conn, operator, "收支", "登记收入",
                   f"{sale_date} {MEAL_LABELS.get(meal_type, meal_type)}",
                   f"{dish_name or '餐次合计'} {portions} 份 {amount:.2f} 元 {channel}")
    return sale_id


def delete_sale(conn: sqlite3.Connection, sale_id: int, operator: str = "admin") -> None:
    row = fin.get_sale(conn, sale_id)
    if row is None:
        raise ServiceError("该笔收入已不存在，请刷新")
    with conn:
        fin.delete_sale(conn, sale_id)
        sysm.audit(conn, operator, "收支", "删除收入",
                   f"{row['sale_date']} {row['dish_name'] or '餐次合计'}",
                   f"{float(row['amount']):.2f} 元")


def quick_sale(conn: sqlite3.Connection, dish_ids: Sequence[int], sale_date: str,
               meal_type: str, operator: str = "admin") -> dict:
    """按菜单批量登记：勾中的菜品按其售价各记一笔，份数可后续微调。"""
    if not dish_ids:
        raise ServiceError("请先勾选要登记销量的菜品")
    sale_date = v.date_str(sale_date, "营业日期", required=True)
    meal_type = v.choice(meal_type, "餐次",
                         ("breakfast", "lunch", "dinner", "snack"), default="lunch")
    done, skipped = 0, []
    with conn:
        for dish_id in dish_ids:
            row = conn.execute(
                "SELECT name, category, sale_price FROM dish WHERE id = ?",
                (int(dish_id),)).fetchone()
            if row is None:
                continue
            if not conn.execute("SELECT 1 FROM recipe_item WHERE dish_id = ? LIMIT 1",
                                (int(dish_id),)).fetchone():
                skipped.append(str(row["name"]))
                continue
            fin.insert_sale(conn, {
                "sale_date": sale_date, "meal_type": meal_type, "dish_id": int(dish_id),
                "dish_name": str(row["name"]), "category": str(row["category"]),
                "portions": 0, "unit_price": round(float(row["sale_price"] or 0), 2),
                "amount": 0.0, "channel": "刷卡", "operator": operator,
                "note": "菜单批量登记，待补份数"})
            done += 1
        sysm.audit(conn, operator, "收支", "菜单批量登记收入", sale_date,
                   f"{done} 个菜品" + (f"，跳过 {len(skipped)} 个无配料菜品" if skipped else ""))
    return {"done": done, "skipped": skipped}


# ---------------------------------------------------------------- 支出
def record_expense(conn: sqlite3.Connection, values: dict[str, Any],
                   operator: str = "admin") -> int:
    expense_date = v.date_str(values.get("expense_date") or date.today().isoformat(),
                              "支出日期", required=True)
    category = v.choice(values.get("category"), "支出类别", fin.EXPENSE_CATEGORIES,
                        default="其他")
    amount = v.number(values.get("amount"), "金额", minimum=0.01, maximum=1e7,
                      digits=2)
    method = v.choice(values.get("method"), "支付方式", fin.PAY_METHODS,
                      default="转账")
    data = {"expense_date": expense_date, "category": category, "amount": amount,
            "payee": v.text(values.get("payee"), "收款方", maxlen=60),
            "method": method, "note": v.text(values.get("note"), "备注", maxlen=200),
            "source": "手工", "ref_type": "",
            "ref_id": None, "operator": operator}
    with conn:
        expense_id = fin.insert_expense(conn, data)
        sysm.audit(conn, operator, "收支", "登记支出", f"{expense_date} {category}",
                   f"{amount:.2f} 元 · {data['payee'] or '未填收款方'}")
    return expense_id


def delete_expense(conn: sqlite3.Connection, expense_id: int,
                   operator: str = "admin") -> None:
    row = fin.get_expense(conn, expense_id)
    if row is None:
        raise ServiceError("该笔支出已不存在，请刷新")
    if row["source"] == "工资发放":
        raise ServiceError("工资发放生成的支出不能单独删除，请到工资表撤销发放")
    if row["source"] == "采购自动":
        raise ServiceError("采购收货生成的支出不能单独删除，请走退货流程")
    with conn:
        fin.delete_expense(conn, expense_id)
        sysm.audit(conn, operator, "收支", "删除支出",
                   f"{row['expense_date']} {row['category']}",
                   f"{float(row['amount']):.2f} 元")


def add_purchase_expense(conn: sqlite3.Connection, receive_date: str, amount: float,
                         payee: str, ref_id: int, note: str = "",
                         operator: str = "admin") -> int | None:
    """采购收货回写「食材采购」支出。不包事务 —— 由收货流程同一事务提交。"""
    if amount <= 0:
        return None
    if fin.find_expense_by_ref(conn, "receiving", ref_id) is not None:
        return None
    return fin.insert_expense(conn, {
        "expense_date": receive_date, "category": "食材采购",
        "amount": round(float(amount), 2), "payee": payee or "供应商",
        "method": "转账", "note": note or "采购收货自动记账",
        "source": "采购自动", "ref_type": "receiving", "ref_id": int(ref_id),
        "operator": operator})


def backfill_purchase_expense(conn: sqlite3.Connection,
                              operator: str = "admin") -> dict:
    """把升级前已收货但没记支出的收货单补齐 —— 老库一次补完账才对得上。"""
    rows = conn.execute("""
        SELECT r.id, r.receive_date, r.total_amount, COALESCE(s.name, '供应商') AS supplier,
               r.receive_no
        FROM receiving r
        LEFT JOIN purchase_order o ON o.id = r.order_id
        LEFT JOIN supplier s ON s.id = o.supplier_id
        WHERE r.total_amount > 0
          AND NOT EXISTS (SELECT 1 FROM expense_record e
                          WHERE e.ref_type = 'receiving' AND e.ref_id = r.id)
    """).fetchall()
    total = 0.0
    with conn:
        for row in rows:
            fin.insert_expense(conn, {
                "expense_date": row["receive_date"], "category": "食材采购",
                "amount": round(float(row["total_amount"]), 2),
                "payee": row["supplier"], "method": "转账",
                "note": f"补记采购收货 {row['receive_no']}",
                "source": "采购自动", "ref_type": "receiving",
                "ref_id": int(row["id"]), "operator": operator})
            total += float(row["total_amount"])
        if rows:
            sysm.audit(conn, operator, "收支", "补记采购支出",
                       f"{len(rows)} 张收货单", f"合计 {total:.2f} 元")
    return {"count": len(rows), "amount": round(total, 2)}


# ---------------------------------------------------------------- 工资
def _attendance(conn: sqlite3.Connection, employee_id: int, month: str) -> dict[str, float]:
    start, end = _month_range(month)
    rows = conn.execute("""
        SELECT status, COUNT(*) AS c FROM attendance_record
        WHERE employee_id = ? AND work_date BETWEEN ? AND ?
        GROUP BY status
    """, (employee_id, start, end)).fetchall()
    stat = {str(r["status"]): float(r["c"]) for r in rows}
    work = stat.get("正常", 0) + stat.get("迟到", 0) + stat.get("早退", 0)
    return {"work": work, "leave": stat.get("请假", 0), "absent": stat.get("缺勤", 0),
            "records": sum(stat.values())}


def generate_payroll(conn: sqlite3.Connection, month: str, operator: str = "admin",
                     std_days: float | None = None, overwrite: bool = False) -> dict:
    """按月生成工资表。

    应发 = 基本工资 + 岗位津贴 + 加班费 + 奖金 − 考勤扣款
    实发 = 应发 − 社保扣款 − 其他扣款
    有考勤记录按实际出勤扣；一条考勤都没有的，视作全勤不扣。
    已发放的工资单不会被覆盖，避免账已出了还被改数。
    """
    month = (month or this_month()).strip()
    start, end = _month_range(month)
    std = float(std_days or _weekdays(month) or STD_WORK_DAYS)
    if std <= 0:
        raise ServiceError("标准出勤天数必须大于 0")

    emps = conn.execute("""
        SELECT id, emp_no, name, dept, position,
               COALESCE(base_salary, 0) AS base_salary,
               COALESCE(post_allow, 0) AS post_allow,
               COALESCE(insurance, 0) AS insurance
        FROM employee
        WHERE status IN ('在职', '调岗')
        ORDER BY dept, emp_no
    """).fetchall()

    made, kept, skipped = 0, 0, []
    total_net = 0.0
    with conn:
        for emp in emps:
            base = float(emp["base_salary"] or 0)
            allow = float(emp["post_allow"] or 0)
            if base <= 0 and allow <= 0:
                skipped.append(str(emp["name"]))
                continue
            exists = fin.get_payroll(conn, month, int(emp["id"]))
            if exists is not None:
                if exists["status"] == "已发":
                    kept += 1
                    continue
                if not overwrite:
                    kept += 1
                    continue

            att = _attendance(conn, int(emp["id"]), month)
            if att["records"]:
                work_days = att["work"]
                leave_days = att["leave"]
                absent_days = att["absent"]
            else:                      # 没录考勤：视作全勤
                work_days, leave_days, absent_days = std, 0.0, 0.0

            daily = base / std if std else 0.0
            deduct = round(daily * (absent_days + leave_days * 0.5), 2)
            overtime = round(float((exists["overtime_pay"] if exists else 0) or 0), 2)
            bonus = round(float((exists["bonus"] if exists else 0) or 0), 2)
            other = round(float((exists["other_deduct"] if exists else 0) or 0), 2)
            gross = round(base + allow + overtime + bonus - deduct, 2)
            net = round(gross - float(emp["insurance"] or 0) - other, 2)
            if net < 0:
                net = 0.0
            fin.upsert_payroll(conn, {
                "month": month, "employee_id": int(emp["id"]),
                "emp_name": str(emp["name"]), "dept": str(emp["dept"] or ""),
                "base_salary": round(base, 2), "post_allow": round(allow, 2),
                "overtime_pay": overtime, "bonus": bonus,
                "attendance_deduct": deduct,
                "insurance": round(float(emp["insurance"] or 0), 2),
                "other_deduct": other, "gross": gross, "net": net,
                "work_days": round(work_days, 1), "leave_days": round(leave_days, 1),
                "absent_days": round(absent_days, 1), "status": "待发",
                "paid_at": "", "operator": operator,
                "note": "" if att["records"] else "无考勤记录，按全勤计"})
            made += 1
            total_net += net
        if made:
            sysm.audit(conn, operator, "收支", "生成工资表", month,
                       f"{made} 人 · 应发合计 {total_net:,.2f} 元 · 标准 {std:g} 天")
    return {"month": month, "made": made, "kept": kept, "skipped": skipped,
            "total_net": round(total_net, 2), "std_days": std,
            "range": (start, end)}


def update_payroll(conn: sqlite3.Connection, payroll_id: int, values: dict[str, Any],
                   operator: str = "admin") -> None:
    """只调加班费、奖金、其他扣款三项；基本工资在员工档案里改。"""
    row = fin.get_payroll_by_id(conn, payroll_id)
    if row is None:
        raise ServiceError("工资单不存在，请刷新")
    if row["status"] == "已发":
        raise ServiceError("该工资已发放，不能再改；如需调整请先撤销发放")
    overtime = v.number(values.get("overtime_pay", row["overtime_pay"]), "加班费",
                        required=False, minimum=0, maximum=1e6, digits=2,
                        default=float(row["overtime_pay"] or 0))
    bonus = v.number(values.get("bonus", row["bonus"]), "奖金", required=False,
                     minimum=0, maximum=1e6, digits=2, default=float(row["bonus"] or 0))
    other = v.number(values.get("other_deduct", row["other_deduct"]), "其他扣款",
                     required=False, minimum=0, maximum=1e6, digits=2,
                     default=float(row["other_deduct"] or 0))
    note = v.text(values.get("note", row["note"]), "备注", maxlen=200)

    base = float(row["base_salary"] or 0)
    allow = float(row["post_allow"] or 0)
    gross = round(base + allow + overtime + bonus - float(row["attendance_deduct"] or 0), 2)
    net = round(gross - float(row["insurance"] or 0) - other, 2)
    with conn:
        conn.execute("""
            UPDATE payroll_record SET overtime_pay = ?, bonus = ?, other_deduct = ?,
                                     gross = ?, net = ?, note = ?, operator = ?
            WHERE id = ?
        """, (overtime, bonus, other, gross, max(net, 0.0), note, operator, payroll_id))
        sysm.audit(conn, operator, "收支", "调整工资单",
                   f"{row['month']} {row['emp_name']}",
                   f"加班 {overtime:.2f} 奖金 {bonus:.2f} 扣款 {other:.2f} → 实发 {max(net, 0):.2f}")


def pay_payroll(conn: sqlite3.Connection, payroll_id: int, operator: str = "admin",
                pay_date: str | None = None) -> dict:
    """发放一份工资：改状态 + 落一条「人工工资」支出，两件事同一事务。"""
    row = fin.get_payroll_by_id(conn, payroll_id)
    if row is None:
        raise ServiceError("工资单不存在，请刷新")
    if row["status"] == "已发":
        raise ServiceError(f"{row['emp_name']} {row['month']} 的工资已经发放过了")
    if float(row["net"] or 0) <= 0:
        raise ServiceError("实发金额为 0，请先核对应发与扣款")
    day = v.date_str(pay_date or date.today().isoformat(), "发放日期", required=True)
    amount = round(float(row["net"]), 2)
    with conn:
        fin.set_payroll_status(conn, payroll_id, "已发", day, operator)
        expense_id = fin.insert_expense(conn, {
            "expense_date": day, "category": "人工工资", "amount": amount,
            "payee": str(row["emp_name"]), "method": "转账",
            "note": f"{row['month']} 工资实发",
            "source": "工资发放", "ref_type": "payroll",
            "ref_id": int(payroll_id), "operator": operator})
        sysm.audit(conn, operator, "收支", "发放工资",
                   f"{row['month']} {row['emp_name']}", f"{amount:.2f} 元")
    return {"amount": amount, "expense_id": expense_id, "pay_date": day}


def pay_month(conn: sqlite3.Connection, month: str, operator: str = "admin",
              pay_date: str | None = None) -> dict:
    """整月一键发放：只发「待发」的，已发的自动跳过。"""
    rows = [r for r in fin.list_payroll(conn, month, "待发")]
    if not rows:
        raise ServiceError(f"{month} 没有待发放的工资单，先生成工资表")
    day = v.date_str(pay_date or date.today().isoformat(), "发放日期", required=True)
    paid, total = 0, 0.0
    with conn:
        for row in rows:
            amount = round(float(row["net"] or 0), 2)
            if amount <= 0:
                continue
            fin.set_payroll_status(conn, int(row["id"]), "已发", day, operator)
            fin.insert_expense(conn, {
                "expense_date": day, "category": "人工工资", "amount": amount,
                "payee": str(row["emp_name"]), "method": "转账",
                "note": f"{month} 工资实发", "source": "工资发放",
                "ref_type": "payroll", "ref_id": int(row["id"]),
                "operator": operator})
            paid += 1
            total += amount
        if paid:
            sysm.audit(conn, operator, "收支", "批量发放工资", month,
                       f"{paid} 人 · 合计 {total:,.2f} 元")
    return {"paid": paid, "amount": round(total, 2), "pay_date": day}


def revoke_payroll(conn: sqlite3.Connection, payroll_id: int,
                   operator: str = "admin") -> None:
    """撤销发放：状态退回待发，并删掉对应的工资支出。"""
    row = fin.get_payroll_by_id(conn, payroll_id)
    if row is None:
        raise ServiceError("工资单不存在，请刷新")
    if row["status"] != "已发":
        raise ServiceError("该工资尚未发放，无需撤销")
    with conn:
        exp = fin.find_expense_by_ref(conn, "payroll", payroll_id)
        if exp is not None:
            fin.delete_expense(conn, int(exp["id"]))
        fin.set_payroll_status(conn, payroll_id, "待发", "", operator)
        sysm.audit(conn, operator, "收支", "撤销工资发放",
                   f"{row['month']} {row['emp_name']}", f"{float(row['net']):.2f} 元")


def delete_payroll(conn: sqlite3.Connection, payroll_id: int,
                   operator: str = "admin") -> None:
    row = fin.get_payroll_by_id(conn, payroll_id)
    if row is None:
        raise ServiceError("工资单不存在，请刷新")
    if row["status"] == "已发":
        raise ServiceError("已发放的工资单不能删除，请先撤销发放")
    with conn:
        fin.delete_payroll(conn, payroll_id)
        sysm.audit(conn, operator, "收支", "删除工资单",
                   f"{row['month']} {row['emp_name']}", "")


def payroll_totals(rows: Sequence[sqlite3.Row]) -> dict[str, float]:
    total = {"gross": 0.0, "net": 0.0, "insurance": 0.0, "overtime": 0.0,
             "bonus": 0.0, "deduct": 0.0, "pending": 0.0, "paid": 0.0}
    for row in rows:
        total["gross"] += float(row["gross"] or 0)
        total["net"] += float(row["net"] or 0)
        total["insurance"] += float(row["insurance"] or 0)
        total["overtime"] += float(row["overtime_pay"] or 0)
        total["bonus"] += float(row["bonus"] or 0)
        total["deduct"] += (float(row["attendance_deduct"] or 0)
                            + float(row["other_deduct"] or 0))
        if row["status"] == "已发":
            total["paid"] += float(row["net"] or 0)
        else:
            total["pending"] += float(row["net"] or 0)
    return {k: round(v, 2) for k, v in total.items()}


# ---------------------------------------------------------------- 汇总
def summary(conn: sqlite3.Connection, start: str, end: str) -> dict[str, Any]:
    """区间经营结果：收入、各类支出、利润、毛利率、人均消费。"""
    inc = fin.sale_totals(conn, start, end)
    by_cat = {str(r["category"]): round(float(r["amount"] or 0), 2)
              for r in fin.expenses_by_category(conn, start, end)}
    food_cost = by_cat.get("食材采购", 0.0)
    payroll = by_cat.get("人工工资", 0.0)
    expense = round(sum(by_cat.values()), 2)
    other = round(expense - food_cost - payroll, 2)
    income = inc["amount"]
    profit = round(income - expense, 2)
    return {"start": start, "end": end, "income": income, "expense": expense,
            "food_cost": food_cost, "payroll": payroll,
            "other_cost": max(other, 0.0), "profit": profit,
            "margin": round(profit / income * 100, 1) if income else 0.0,
            "portions": inc["portions"], "avg_price": inc["avg_price"],
            "cost_rate": round(food_cost / income * 100, 1) if income else 0.0}


def daily_rows(conn: sqlite3.Connection, start: str, end: str) -> list[dict[str, Any]]:
    """日汇总，顺手补上毛利率，页面与报表共用。"""
    out = []
    for row in fin.daily_summary(conn, start, end):
        item = dict(row)
        income = float(item["income"] or 0)
        item["margin"] = round(float(item["profit"] or 0) / income * 100, 1) if income else 0.0
        out.append(item)
    return out


def monthly_rows(conn: sqlite3.Connection, months: int = 12) -> list[dict[str, Any]]:
    out = []
    for row in fin.monthly_summary(conn, months):
        item = dict(row)
        income = float(item["income"] or 0)
        item["margin"] = round(float(item["profit"] or 0) / income * 100, 1) if income else 0.0
        portions = int(item["portions"] or 0)
        item["avg_price"] = round(income / portions, 2) if portions else 0.0
        out.append(item)
    return out


def overview(conn: sqlite3.Connection) -> dict[str, Any]:
    """仪表板指标卡：今日、本月、本年的收入支出利润，加上待发工资。"""
    today = date.today()
    month_start = today.replace(day=1).isoformat()
    year_start = today.replace(month=1, day=1).isoformat()
    t = today.isoformat()
    cur_month = today.strftime("%Y-%m")
    pending = conn.execute("""
        SELECT COALESCE(SUM(net), 0) AS a, COUNT(*) AS c FROM payroll_record
        WHERE month = ? AND status = '待发'
    """, (cur_month,)).fetchone()
    return {
        "today": summary(conn, t, t),
        "month": summary(conn, month_start, t),
        "year": summary(conn, year_start, t),
        "pending_payroll": round(float(pending["a"] or 0), 2),
        "pending_people": int(pending["c"] or 0),
        "month_label": cur_month,
        "sale_days": fin.sale_days(conn),
    }


def breakdown(conn: sqlite3.Connection, start: str, end: str) -> dict[str, list[dict]]:
    """结构分析：收入按餐次/渠道，支出按类别，画图与表都用得上。"""
    return {
        "meal": [{"name": MEAL_LABELS.get(str(r["meal_type"]), str(r["meal_type"])),
                  "amount": round(float(r["amount"] or 0), 2),
                  "portions": int(r["portions"] or 0)}
                 for r in fin.sales_by_meal(conn, start, end)],
        "channel": [{"name": str(r["channel"]),
                     "amount": round(float(r["amount"] or 0), 2),
                     "portions": int(r["portions"] or 0)}
                    for r in fin.sales_by_channel(conn, start, end)],
        "expense": [{"name": str(r["category"]),
                     "amount": round(float(r["amount"] or 0), 2),
                     "count": int(r["cnt"] or 0)}
                    for r in fin.expenses_by_category(conn, start, end)],
    }
