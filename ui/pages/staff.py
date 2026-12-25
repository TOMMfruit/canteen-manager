"""员工与健康证：档案、健康证、晨检、排班考勤。

食堂检查先看人：有没有健康证、今天有没有晨检、谁在哪个班次。
所以这一页把「人」和「证」放在一起，健康证到期颜色直接标在列表里。
"""
from __future__ import annotations

from datetime import date
from tkinter import messagebox, ttk

from core import repo
from core.data import hr as hr_data
from core.services import finance as finance_svc
from core.services import hr as hr_service, records
from ui.dialogs.child import add_record, open_children
from ui.dialogs.form import (CHOICE, DATE, ENTITY, MULTILINE, NUMBER, TEXT,
                             ask_form, field)
from ui.widgets import (DataTab, FlowBar, button, clear, metric_card,
                        page_header, table)

STATUS_TAG = {"在职": "ok", "调岗": "warn", "离岗": "warn", "离职": "danger"}

# 薪资与发放：上表是「人 + 标准」，下表是选中人近 12 个月的工资单
PAY_COLS = (
    ("emp_no", "工号", 78, "w"), ("name", "姓名", 82, "w"),
    ("dept", "部门", 100, "w"), ("position", "岗位", 98, "w"),
    ("base", "基本工资", 92, "e"), ("allow", "岗位津贴", 92, "e"),
    ("insurance", "社保(个人)", 96, "e"), ("std", "月薪标准", 96, "e"),
    ("gross", "本月应发", 96, "e"), ("net", "本月实发", 96, "e"),
    ("pay_state", "本月发放", 92, "center"),
)
HIST_COLS = (
    ("month", "月份", 86, "center"), ("gross", "应发", 96, "e"),
    ("insurance", "社保", 88, "e"), ("other", "其他扣款", 92, "e"),
    ("net", "实发", 96, "e"), ("days", "出勤", 70, "e"),
    ("status", "状态", 70, "center"), ("paid_at", "发放日期", 104, "center"),
)


class StaffPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 12))
        self.ctx = ctx
        page_header(self, "员工与健康证",
                    "建档 → 健康证 → 培训 → 排班考勤 → 晨检，人员合规一目了然")

        cards = ttk.Frame(self)
        cards.pack(fill="x", pady=(16, 6))
        self.metrics: dict[str, ttk.Label] = {}
        for index, (key, title, hint) in enumerate((
                ("total", "在岗人数", "在职 + 调岗"),
                ("valid", "持有效健康证", "含 30 天内到期"),
                ("expired", "健康证过期", "须立即离岗补办"),
                ("missing", "未办健康证", "检查重大不符合项"),
                ("payroll", "月薪合计", "基本 + 津贴"))):
            card, value = metric_card(cards, title, hint)
            card.grid(row=0, column=index, sticky="ew", padx=(0, 12))
            cards.columnconfigure(index, weight=1, uniform="card")
            self.metrics[key] = value

        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True, pady=(12, 0))
        self._build_staff()
        self._build_certs()
        self._build_checks()
        self._build_shifts()
        self._build_pay()
        self.book.bind("<<NotebookTabChanged>>", lambda _e: self.refresh())

    # ---------------------------------------------------------- 档案
    def _build_staff(self) -> None:
        tab = DataTab(self.book, (
            ("emp_no", "工号", 72, "w"), ("name", "姓名", 76, "w"),
            ("dept", "部门", 96, "w"), ("position", "岗位", 88, "w"),
            ("pay_std", "月薪", 80, "e"),
            ("hire_date", "入职日期", 96, "center"), ("status", "状态", 66, "center"),
            ("cert_state", "健康证", 150, "w")),
            actions=(("＋ 新增员工", self.on_add, True),
                     ("修改档案", self.on_edit),
                     ("调整状态", self.on_status),
                     ("健康证", lambda: self._child("cert", "健康证")),
                     ("培训记录", lambda: self._child("training", "培训记录")),
                     ("排班", lambda: self._child("shift", "排班")),
                     ("考勤", lambda: self._child("attendance", "考勤")),
                     ("晨检", lambda: self._child("check", "晨检")),
                     ("异动记录", lambda: self._child("change", "异动")),
                     ("删除离职员工", self.on_delete),
                     ("刷新", self.refresh)),
            height=11,
            note="双击可修改档案；离职员工才能删除，且需先解绑系统账号")
        tab.on_activate = lambda row: self.on_edit()
        self.tab_staff = tab
        self.book.add(tab, text=" 员工档案 ")

    def _employee_options(self) -> list[tuple[int, str]]:
        return hr_data.employee_options(self.ctx.conn)

    def _form_fields(self) -> list[dict]:
        depts = repo.department_names(self.ctx.conn) or ["后厨一班"]
        return [
            field("emp_no", "工号", TEXT, width=28, hint="留空自动生成"),
            field("name", "姓名", TEXT, required=True, width=28),
            field("gender", "性别", CHOICE, options=["男", "女"]),
            field("phone", "联系电话", TEXT, width=28),
            field("dept", "部门", CHOICE, options=depts),
            field("position", "岗位", CHOICE,
                  options=hr_service.POSITIONS),
            field("base_salary", "基本工资", NUMBER, width=28,
                  hint="元/月；与岗位津贴都为 0 时工资表跳过该员工"),
            field("post_allow", "岗位津贴", NUMBER, width=28, hint="元/月"),
            field("insurance", "社保个人部分", NUMBER, width=28,
                  hint="元/月，发放时从应发里扣除"),
            field("hire_date", "入职日期", DATE, width=28),
            field("status", "在职状态", CHOICE,
                  options=["在职", "调岗", "离岗", "离职"]),
            field("note", "备注", MULTILINE, width=28),
        ]

    def on_add(self) -> None:
        ok = ask_form(self, "新增员工", self._form_fields(),
                      initial={"hire_date": date.today().isoformat(),
                               "status": "在职", "gender": "男"},
                      width=430,
                      submit=lambda v: hr_service.save_employee(
                          self.ctx.conn, v, self.ctx.operator))
        if ok:
            self.refresh()

    def on_edit(self) -> None:
        row = self.tab_staff.selected_or_warn("员工", self)
        if row is None:
            return
        full = hr_data.get_employee(self.ctx.conn, int(row["id"]))
        init = dict(full)
        for key in ("base_salary", "post_allow", "insurance"):
            init[key] = f"{float(init.get(key) or 0):g}"
        ok = ask_form(self, f"修改档案 · {row['name']}", self._form_fields(),
                      initial=init, width=430,
                      submit=lambda v: hr_service.save_employee(
                          self.ctx.conn, v, self.ctx.operator,
                          employee_id=int(row["id"])))
        if ok:
            self.refresh()

    def on_status(self) -> None:
        row = self.tab_staff.selected_or_warn("员工", self)
        if row is None:
            return
        values = ask_form(self, f"调整状态 · {row['name']}", [
            field("status", "新状态", CHOICE,
                  options=["在职", "调岗", "离岗", "离职"]),
            field("reason", "原因", TEXT, width=30,
                  hint="例如：合同到期 / 岗位调整"),
        ], initial={"status": row["status"]}, width=420,
            subtitle="调整状态会自动生成一条异动记录，可追溯")
        if not values:
            return
        try:
            hr_service.set_status(self.ctx.conn, int(row["id"]), values["status"],
                                  values.get("reason", ""), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("调整失败", str(exc), parent=self)
            return
        self.refresh()

    def on_delete(self) -> None:
        row = self.tab_staff.selected_or_warn("员工", self)
        if row is None:
            return
        if not messagebox.askyesno("删除", f"确定删除 {row['emp_no']} {row['name']}？"
                                           "其健康证、考勤等记录会一并删除",
                                   parent=self):
            return
        try:
            hr_service.delete_employee(self.ctx.conn, int(row["id"]), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("删除失败", str(exc), parent=self)
            return
        self.refresh()

    def _child(self, kind: str, title: str) -> None:
        row = self.tab_staff.selected_or_warn("员工", self)
        if row is None:
            return
        open_children(self, self.ctx, kind, int(row["id"]),
                      f"{row['emp_no']} {row['name']} · {title}")

    # ---------------------------------------------------------- 健康证
    def _build_certs(self) -> None:
        tab = DataTab(self.book, (
            ("emp_no", "工号", 80, "w"), ("employee_name", "姓名", 86, "w"),
            ("dept", "部门", 100, "w"), ("cert_no", "证号", 140, "w"),
            ("issue_date", "发证日期", 96, "center"),
            ("expire_date", "有效期至", 96, "center"),
            ("days_left", "剩余天数", 84, "e"), ("state", "状态", 98, "w"),
            ("issuer", "发证机构", 150, "w")),
            actions=(("＋ 登记健康证", self.on_cert_add, True),
                     ("修改", self.on_cert_edit),
                     ("删除", self.on_cert_delete),
                     ("刷新", self.refresh)),
            note="从业人员必须持有效健康证上岗；到期前 30 天进入预警池")
        self.tab_cert = tab
        self.book.add(tab, text=" 健康证台账 ")

    def on_cert_add(self) -> None:
        options = self._employee_options()
        if not options:
            messagebox.showinfo("没有员工", "请先在「员工档案」建立员工", parent=self)
            return
        pick = ask_form(self, "登记健康证", [
            field("employee_id", "员工", ENTITY, options=options, required=True),
        ], width=380)
        if not pick:
            return
        try:
            if add_record(self, self.ctx, "cert", int(pick["employee_id"]),
                          "登记健康证") is not None:
                self.refresh()
        except Exception as exc:
            messagebox.showerror("登记失败", str(exc), parent=self)

    def _cert_row(self):
        return self.tab_cert.selected_or_warn("健康证", self)

    def on_cert_edit(self) -> None:
        row = self._cert_row()
        if row is None:
            return
        from ui.dialogs.form import record_fields, record_values
        ok = ask_form(self, "修改健康证", record_fields("cert", self.ctx.conn),
                      initial=dict(row), width=460,
                      submit=lambda v: records.save(
                          self.ctx.conn, "cert", record_values("cert", v),
                          self.ctx.operator, row_id=int(row["id"])))
        if ok is not None:
            self.refresh()

    def on_cert_delete(self) -> None:
        row = self._cert_row()
        if row is None:
            return
        if not messagebox.askyesno("删除", "确定删除这条健康证记录？", parent=self):
            return
        records.delete(self.ctx.conn, "cert", int(row["id"]), self.ctx.operator)
        self.refresh()

    # ---------------------------------------------------------- 晨检
    def _build_checks(self) -> None:
        tab = DataTab(self.book, (
            ("check_date", "日期", 96, "center"), ("emp_no", "工号", 80, "w"),
            ("employee_name", "姓名", 86, "w"), ("dept", "部门", 100, "w"),
            ("temperature", "体温(℃)", 80, "e"),
            ("hand_wound", "手部伤口", 80, "center"),
            ("health_status", "健康状况", 90, "center"),
            ("handled", "异常处理", 200, "w"), ("handler", "检查人", 86, "w")),
            actions=(("＋ 登记晨检", self.on_check_add, True),
                     ("修改", self.on_check_edit),
                     ("今日应检未检", self.on_check_missing),
                     ("刷新", self.refresh)),
            note="体温 ≥37.3℃、手部有伤口或健康异常，必须填写处理措施后才能保存")
        self.tab_check = tab
        self.book.add(tab, text=" 晨检记录 ")

    def on_check_add(self) -> None:
        options = self._employee_options()
        if not options:
            return
        pick = ask_form(self, "登记晨检", [
            field("employee_id", "员工", ENTITY, options=options, required=True),
        ], width=380)
        if not pick:
            return
        try:
            if add_record(self, self.ctx, "check", int(pick["employee_id"]),
                          "登记晨检") is not None:
                self.refresh()
        except Exception as exc:
            messagebox.showerror("登记失败", str(exc), parent=self)

    def on_check_edit(self) -> None:
        row = self.tab_check.selected_or_warn("晨检记录", self)
        if row is None:
            return
        from ui.dialogs.form import record_fields, record_values
        ok = ask_form(self, "修改晨检", record_fields("check", self.ctx.conn),
                      initial=dict(row), width=460,
                      submit=lambda v: records.save(
                          self.ctx.conn, "check", record_values("check", v),
                          self.ctx.operator, row_id=int(row["id"])))
        if ok is not None:
            self.refresh()

    def on_check_missing(self) -> None:
        rows = hr_service.morning_check_required(self.ctx.conn)
        from ui.dialogs.detail import show_table
        show_table(self, "今日尚未晨检人员",
                   f"{date.today().isoformat()} · 在岗人员应全部完成晨检",
                   (("emp_no", "工号", 90, "w"), ("name", "姓名", 100, "w"),
                    ("dept", "部门", 130, "w"), ("position", "岗位", 130, "w")),
                   [(r["emp_no"], r["name"], r["dept"] or "—", r["position"] or "—")
                    for r in rows],
                   note="没有记录不代表合格，请及时补检并登记", width=640, height=380)

    # ---------------------------------------------------------- 排班
    def _build_shifts(self) -> None:
        wrap = ttk.Frame(self.book, padding=(2, 10, 2, 4))
        from ui.widgets import button, table
        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(0, 8))
        self.shift_day = ttk.Entry(bar, width=14)
        self.shift_day.insert(0, date.today().isoformat())
        self.shift_day.pack(side="left")
        button(bar, "查看该日排班", self.refresh)
        button(bar, "上一日", lambda: self._shift_step(-1))
        button(bar, "下一日", lambda: self._shift_step(1))
        button(bar, "＋ 排班", self.on_shift_add, accent=True)
        self.shift_summary = ttk.Label(wrap, text="", style="Muted.TLabel")
        self.shift_summary.pack(anchor="w", pady=(0, 6))
        _wrap, self.shift_tree = table(wrap, (
            ("shift", "班次", 90, "center"), ("emp_no", "工号", 80, "w"),
            ("employee_name", "姓名", 90, "w"), ("position", "岗位", 100, "w"),
            ("start_time", "开始", 90, "center"), ("end_time", "结束", 90, "center"),
            ("post", "岗位安排", 160, "w"), ("note", "备注", 220, "w")), height=13)
        self.tab_shift = wrap
        self.book.add(wrap, text=" 排班 ")

    def _shift_step(self, delta: int) -> None:
        try:
            current = date.fromisoformat(self.shift_day.get().strip())
        except ValueError:
            current = date.today()
        from datetime import timedelta
        self.shift_day.delete(0, "end")
        self.shift_day.insert(0, (current + timedelta(days=delta)).isoformat())
        self.refresh()

    def on_shift_add(self) -> None:
        options = self._employee_options()
        if not options:
            return
        pick = ask_form(self, "新增排班", [
            field("employee_id", "员工", ENTITY, options=options, required=True),
        ], width=380)
        if not pick:
            return
        try:
            if add_record(self, self.ctx, "shift", int(pick["employee_id"]),
                          "新增排班") is not None:
                self.refresh()
        except Exception as exc:
            messagebox.showerror("排班失败", str(exc), parent=self)

    # ---------------------------------------------------------- 薪资
    def _build_pay(self) -> None:
        tab = ttk.Frame(self.book, padding=(2, 10, 2, 4))
        bar = FlowBar(tab, uniform=True)
        bar.pack(fill="x", pady=(0, 8))
        button(bar, "调整薪资", self.on_adjust_pay, accent=True)
        button(bar, "生成本月工资表", self.on_gen_payroll)
        button(bar, "刷新", self.refresh)

        self.pay_summary = ttk.Label(tab, text="", style="Muted.TLabel")
        self.pay_summary.pack(anchor="w", pady=(0, 6))

        self.pay_tree = table(tab, PAY_COLS, height=7, expand=False)[1]
        self.pay_tree.bind("<<TreeviewSelect>>",
                           lambda _e: self._load_pay_history())

        head = ttk.Frame(tab)
        head.pack(fill="x", pady=(10, 4))
        self.pay_hist_title = ttk.Label(head, text="近 12 个月工资单：未选人",
                                        style="Muted.TLabel")
        self.pay_hist_title.pack(side="left")
        self.pay_hist = table(tab, HIST_COLS, height=4, xscroll=False)[1]
        self.book.add(tab, text=" 薪资与发放 ")

    def _pay_rows(self) -> list:
        month = date.today().strftime("%Y-%m")
        return self.ctx.conn.execute("""
            SELECT e.id, e.emp_no, e.name, e.dept, e.position,
                   COALESCE(e.base_salary, 0) AS base,
                   COALESCE(e.post_allow, 0) AS allow,
                   COALESCE(e.insurance, 0) AS insurance,
                   p.gross, p.net, p.status AS pay_status
            FROM employee e
            LEFT JOIN payroll_record p
                   ON p.employee_id = e.id AND p.month = ?
            WHERE e.status IN ('在职', '调岗')
            ORDER BY e.dept, e.emp_no
        """, (month,)).fetchall()

    def _fill_pay(self) -> None:
        month = date.today().strftime("%Y-%m")
        rows = self._pay_rows()
        self._pay_cache = rows
        clear(self.pay_tree)
        std_sum = gross_sum = net_sum = 0.0
        paid = 0
        for row in rows:
            std = float(row["base"] or 0) + float(row["allow"] or 0)
            std_sum += std
            gross = float(row["gross"] or 0)
            net = float(row["net"] or 0)
            gross_sum += gross
            net_sum += net
            state = str(row["pay_status"] or "未生成")
            if state == "已发":
                paid += 1
            self.pay_tree.insert("", "end", iid=str(row["id"]), values=(
                row["emp_no"], row["name"], row["dept"] or "—",
                row["position"] or "—", f"{float(row['base'] or 0):,.0f}",
                f"{float(row['allow'] or 0):,.0f}",
                f"{float(row['insurance'] or 0):,.0f}",
                f"{std:,.0f}", f"{gross:,.0f}" if gross else "—",
                f"{net:,.0f}" if net else "—", state),
                tags=("ok",) if state == "已发" else
                     (("warn",) if state == "待发" else ()))
        self.pay_summary.configure(
            text=f"{month}　在岗 {len(rows)} 人　·　月薪标准合计 "
                 f"{std_sum:,.0f} 元　·　本月应发 {gross_sum:,.0f} 元　·　"
                 f"实发 {net_sum:,.0f} 元　·　已发 {paid} 人"
                 + ("" if gross_sum else "　（本月工资表还没生成）"))
        # 默认选第一位，下方的工资单明细不留空
        kids = self.pay_tree.get_children()
        if kids and not self.pay_tree.selection():
            self.pay_tree.selection_set(kids[0])
        self._load_pay_history()

    def _pay_selected(self):
        sel = self.pay_tree.selection()
        if not sel:
            return None
        want = int(sel[0])
        for row in getattr(self, "_pay_cache", []):
            if int(row["id"]) == want:
                return row
        return None

    def _load_pay_history(self) -> None:
        row = self._pay_selected()
        clear(self.pay_hist)
        if row is None:
            self.pay_hist_title.configure(text="近 12 个月工资单：未选人")
            return
        self.pay_hist_title.configure(
            text=f"近 12 个月工资单：{row['emp_no']} {row['name']}")
        hist = self.ctx.conn.execute("""
            SELECT month, gross, insurance, other_deduct, net, work_days,
                   status, paid_at
            FROM payroll_record WHERE employee_id = ?
            ORDER BY month DESC LIMIT 12
        """, (int(row["id"]),)).fetchall()
        for index, item in enumerate(hist):
            self.pay_hist.insert("", "end", values=(
                item["month"], f"{float(item['gross']):,.2f}",
                f"{float(item['insurance']):,.2f}",
                f"{float(item['other_deduct']):,.2f}",
                f"{float(item['net']):,.2f}",
                f"{float(item['work_days']):g}", item["status"],
                item["paid_at"] or "—"),
                tags=("ok",) if item["status"] == "已发" else
                     (("warn",) if index % 2 == 0 else ()))
        if not hist:
            self.pay_hist_title.configure(
                text=f"近 12 个月工资单：{row['emp_no']} {row['name']}"
                     "　（还没有工资单，点「生成本月工资表」）")

    def on_adjust_pay(self) -> None:
        row = self._pay_selected()
        if row is None:
            messagebox.showinfo("未选择", "请先在列表中选择一位员工", parent=self)
            return
        values = ask_form(self, f"调整薪资 · {row['name']}", [
            field("base_salary", "基本工资", NUMBER, width=28, hint="元/月"),
            field("post_allow", "岗位津贴", NUMBER, width=28, hint="元/月"),
            field("insurance", "社保个人部分", NUMBER, width=28,
                  hint="元/月，发放时从应发里扣"),
            field("reason", "调薪原因", TEXT, width=36,
                  hint="例如：转正 / 年度调薪 / 岗位变动"),
        ], initial={"base_salary": f"{float(row['base'] or 0):g}",
                    "post_allow": f"{float(row['allow'] or 0):g}",
                    "insurance": f"{float(row['insurance'] or 0):g}"},
            width=430, subtitle="调薪只改标准，不影响已生成的工资单；写入审计日志")
        if not values:
            return
        try:
            hr_service.set_salary(self.ctx.conn, int(row["id"]),
                                  values.get("base_salary"),
                                  values.get("post_allow"),
                                  values.get("insurance"),
                                  values.get("reason", ""), self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("调薪失败", str(exc), parent=self)
            return
        self.refresh()
        if self.pay_tree.exists(str(row["id"])):
            self.pay_tree.selection_set(str(row["id"]))

    def on_gen_payroll(self) -> None:
        month = date.today().strftime("%Y-%m")
        if not messagebox.askyesno(
                "生成本月工资表",
                f"按当前薪资标准生成 {month} 工资表？\n"
                "已有工资单不会被覆盖，已发放的也不会变。", parent=self):
            return
        try:
            res = finance_svc.generate_payroll(self.ctx.conn, month,
                                               self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("生成失败", str(exc), parent=self)
            return
        tip = f"{month} 新生成 {res.get('made', 0)} 张，保留 {res.get('kept', 0)} 张"
        skipped = res.get("skipped") or []
        if skipped:
            tip += f"\n未定薪跳过：{'、'.join(skipped)}"
        messagebox.showinfo("工资表", tip + "\n\n去「收支与工资 → 工资表」可逐人调整并发放。",
                            parent=self)
        self.refresh()

    # ---------------------------------------------------------- 刷新
    def refresh(self) -> None:
        conn = self.ctx.conn
        cover = hr_service.coverage(conn)
        for key in ("total", "valid", "expired", "missing"):
            self.metrics[key].configure(text=str(cover.get(key, 0)))

        employees = hr_data.list_employees(conn)
        self.tab_staff.set_rows(
            employees,
            values=lambda r: (
                r["emp_no"], r["name"], r["dept"] or "—",
                r["position"] or "—",
                f"{float(r['base_salary'] or 0) + float(r['post_allow'] or 0):,.0f}",
                r["hire_date"] or "—",
                r["status"], hr_service.cert_badge(r["cert_expire"])[0]),
            tag=lambda r, i: (STATUS_TAG.get(r["status"], ""),) if r["status"] != "在职"
            else (hr_service.cert_badge(r["cert_expire"])[1],))

        self._fill_pay()
        std_total = sum(float(x["base"] or 0) + float(x["allow"] or 0)
                        for x in getattr(self, "_pay_cache", []))
        self.metrics["payroll"].configure(text=f"{std_total:,.0f}")

        self.tab_cert.set_rows(
            conn.execute("""
                SELECT c.*, e.name AS employee_name, e.emp_no, e.dept,
                       CAST(julianday(c.expire_date)
                            - julianday(date('now','localtime')) AS INTEGER)
                           AS days_left
                FROM health_cert c JOIN employee e ON e.id = c.employee_id
                ORDER BY c.expire_date
            """).fetchall(),
            values=lambda r: (
                r["emp_no"], r["employee_name"], r["dept"] or "—",
                r["cert_no"] or "—", r["issue_date"] or "—", r["expire_date"],
                int(r["days_left"] or 0), _cert_state(int(r["days_left"] or 0)),
                r["issuer"] or "—"),
            tag=lambda r, i: (_cert_tag(int(r["days_left"] or 0)),))

        self.tab_check.set_rows(
            hr_data.morning_checks(conn),
            values=lambda r: (
                r["check_date"], r["emp_no"], r["employee_name"], r["dept"] or "—",
                f"{float(r['temperature']):.1f}", "有" if r["hand_wound"] else "无",
                r["health_status"], r["handled"] or "—", r["handler"] or "—"),
            tag=lambda r, i: ("danger",) if (float(r["temperature"]) >= 37.3
                                            or r["hand_wound"]
                                            or r["health_status"] != "正常")
            else ("odd",) if i % 2 else ())

        day = self.shift_day.get().strip() or date.today().isoformat()
        try:
            date.fromisoformat(day)
        except ValueError:
            day = date.today().isoformat()
            self.shift_day.delete(0, "end")
            self.shift_day.insert(0, day)
        roster = hr_data.shift_roster(conn, day)
        self.shift_tree.delete(*self.shift_tree.get_children())
        for index, r in enumerate(roster):
            self.shift_tree.insert("", "end", values=(
                r["shift"], r["emp_no"], r["employee_name"], r["position"] or "—",
                r["start_time"] or "—", r["end_time"] or "—", r["post"] or "—",
                r["note"] or "—"), tags=("odd",) if index % 2 else ())
        self.shift_summary.configure(text=f"{day} 共 {len(roster)} 条排班")


def _cert_state(days: int) -> str:
    if days < 0:
        return f"已过期 {-days} 天"
    if days <= 30:
        return f"{days} 天后到期"
    return "有效"


def _cert_tag(days: int) -> str:
    if days < 0:
        return "danger"
    if days <= 30:
        return "warn"
    return "ok"
