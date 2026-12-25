"""员工服务：建档、异动、健康证合规判断。"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from core.data import hr, sysm
from core.errors import ServiceError
from core.services import records, validate as v

POSITIONS = ["厨师长", "厨师", "切配", "面点", "打荷", "洗消", "库管", "采购", "食品安全员"]


def save_employee(conn: sqlite3.Connection, values: dict[str, Any],
                  operator: str = "admin", employee_id: int | None = None) -> int:
    name = v.text(values.get("name"), "姓名", required=True, maxlen=30)
    emp_no = v.text(values.get("emp_no"), "工号", maxlen=20)
    gender = v.choice(values.get("gender"), "性别", ["男", "女"], default="男")
    phone = v.phone(values.get("phone"))
    dept = v.text(values.get("dept"), "部门", maxlen=40)
    position = v.text(values.get("position"), "岗位", maxlen=40)
    hire_date = v.date_str(values.get("hire_date"), "入职日期")
    status = v.choice(values.get("status"), "在职状态", hr.STATUSES, default="在职")
    note = v.text(values.get("note"), "备注", maxlen=200)
    base = v.number(values.get("base_salary"), "基本工资", required=False,
                    minimum=0, maximum=200000, default=0, digits=2)
    allow = v.number(values.get("post_allow"), "岗位津贴", required=False,
                     minimum=0, maximum=100000, default=0, digits=2)
    insurance = v.number(values.get("insurance"), "社保个人部分", required=False,
                         minimum=0, maximum=50000, default=0, digits=2)

    if not emp_no:
        emp_no = hr.next_emp_no(conn)
    exists = hr.find_employee_by_no(conn, emp_no)
    if exists is not None and (employee_id is None or int(exists["id"]) != employee_id):
        raise ServiceError(f"工号 {emp_no} 已被「{exists['name']}」占用")

    data = {"emp_no": emp_no, "name": name, "gender": gender, "phone": phone,
            "dept": dept, "position": position, "hire_date": hire_date,
            "status": status, "note": note,
            "base_salary": base, "post_allow": allow, "insurance": insurance}
    with conn:
        if employee_id is None:
            employee_id = hr.insert_employee(conn, data)
            sysm.audit(conn, operator, "员工", "新增员工档案", f"{emp_no} {name}",
                       f"岗位 {position or '—'} 部门 {dept or '—'} "
                       f"月薪 {base + allow:.2f} 元")
        else:
            before = hr.get_employee(conn, employee_id)
            if before is None:
                raise ServiceError("员工不存在")
            hr.update_employee(conn, employee_id, data)
            old_pay = float(before["base_salary"] or 0) + float(before["post_allow"] or 0)
            detail = f"状态 {before['status']} → {status}"
            if abs(old_pay - (base + allow)) >= 0.005:
                detail += f"；月薪 {old_pay:.2f} → {base + allow:.2f} 元"
            sysm.audit(conn, operator, "员工", "修改员工档案", f"{emp_no} {name}", detail)
    return int(employee_id)


def set_salary(conn: sqlite3.Connection, employee_id: int, base_salary: float,
               post_allow: float, insurance: float, reason: str = "",
               operator: str = "admin") -> None:
    """单独调薪：只动三块钱，不动档案，审计里留一条「调薪」记录。"""
    emp = hr.get_employee(conn, employee_id)
    if emp is None:
        raise ServiceError("员工不存在")
    base = v.number(base_salary, "基本工资", required=False, minimum=0,
                    maximum=200000, default=0, digits=2)
    allow = v.number(post_allow, "岗位津贴", required=False, minimum=0,
                     maximum=100000, default=0, digits=2)
    insurance = v.number(insurance, "社保个人部分", required=False, minimum=0,
                         maximum=50000, default=0, digits=2)
    if base <= 0 and allow <= 0:
        raise ServiceError("基本工资与岗位津贴不能同时为 0，否则工资表会跳过该员工")
    old = (float(emp["base_salary"] or 0), float(emp["post_allow"] or 0),
           float(emp["insurance"] or 0))
    if (round(base, 2), round(allow, 2), round(insurance, 2)) == tuple(
            round(x, 2) for x in old):
        raise ServiceError("薪资标准没有变化")
    reason = v.text(reason, "调薪原因", maxlen=100)
    with conn:
        conn.execute("""UPDATE employee SET base_salary = ?, post_allow = ?,
                        insurance = ? WHERE id = ?""",
                     (base, allow, insurance, employee_id))
        sysm.audit(conn, operator, "员工", "调整薪资标准",
                   f"{emp['emp_no']} {emp['name']}",
                   f"基本 {old[0]:.0f}→{base:.0f} 津贴 {old[1]:.0f}→{allow:.0f} "
                   f"社保 {old[2]:.0f}→{insurance:.0f}"
                   + (f"；原因：{reason}" if reason else ""))


def set_status(conn: sqlite3.Connection, employee_id: int, status: str,
               reason: str = "", operator: str = "admin") -> None:
    """调整在职状态，并自动留一条异动记录 —— 离岗调岗离职都要可查。"""
    status = v.choice(status, "在职状态", hr.STATUSES)
    emp = hr.get_employee(conn, employee_id)
    if emp is None:
        raise ServiceError("员工不存在")
    if emp["status"] == status:
        raise ServiceError(f"该员工已是「{status}」状态")
    today = date.today().isoformat()
    with conn:
        conn.execute("UPDATE employee SET status = ?, leave_date = ? WHERE id = ?",
                     (status, today if status == "离职" else None, employee_id))
        conn.execute("""
            INSERT INTO employee_change(employee_id, change_type, change_date,
                                        from_post, to_post, reason, operator)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (employee_id, status if status in ("调岗", "离职") else "复岗",
              today, emp["position"], emp["position"], reason.strip(), operator))
        sysm.audit(conn, operator, "员工", f"状态调整为{status}",
                   f"{emp['emp_no']} {emp['name']}", reason.strip())


def delete_employee(conn: sqlite3.Connection, employee_id: int,
                    operator: str = "admin") -> None:
    emp = hr.get_employee(conn, employee_id)
    if emp is None:
        raise ServiceError("员工不存在")
    if emp["status"] != "离职":
        raise ServiceError("只能删除已离职员工，在职人员请先办理离职")
    with conn:
        users = conn.execute("SELECT COUNT(*) FROM app_user WHERE employee_id = ?",
                             (employee_id,)).fetchone()[0]
        if users:
            raise ServiceError("该员工还绑定了系统账号，请先解绑")
        hr.delete_employee(conn, employee_id)
        sysm.audit(conn, operator, "员工", "删除员工档案",
                   f"{emp['emp_no']} {emp['name']}", "")


def cert_badge(expire: str | None, days: int = 30) -> tuple[str, str]:
    """健康证状态：返回 (文字, 色标)。色标 ok / warn / danger 与表格标签一致。"""
    if not expire:
        return "未办证", "danger"
    try:
        due = date.fromisoformat(str(expire))
    except ValueError:
        return "日期异常", "danger"
    left = (due - date.today()).days
    if left < 0:
        return f"已过期 {abs(left)} 天", "danger"
    if left <= days:
        return f"{left} 天后到期", "warn"
    return f"有效至 {expire}", "ok"


def coverage(conn: sqlite3.Connection) -> dict[str, int]:
    return hr.cert_coverage(conn)


def add_cert(conn: sqlite3.Connection, employee_id: int, values: dict[str, Any],
             operator: str = "admin") -> int:
    emp = hr.get_employee(conn, employee_id)
    if emp is None:
        raise ServiceError("员工不存在")
    return records.save(conn, "cert", values, operator, parent_id=employee_id)


def morning_check_required(conn: sqlite3.Connection) -> list[dict]:
    """今日应晨检但尚未晨检的在岗人员 —— 食安台账每天要交代清楚。"""
    rows = conn.execute("""
        SELECT e.id, e.emp_no, e.name, e.dept, e.position
        FROM employee e
        WHERE e.status IN ('在职','调岗')
          AND NOT EXISTS (
            SELECT 1 FROM morning_check m
            WHERE m.employee_id = e.id AND m.check_date = date('now','localtime'))
        ORDER BY e.emp_no
    """).fetchall()
    return [dict(r) for r in rows]
