"""系统管理：账号、角色权限、审计日志、登录日志、定时任务、公告。

权限按「模块」授权，左侧导航只显示有权限的页面；所有写操作都进审计表，
谁在什么时候改了什么，随时可查。
"""
from __future__ import annotations

import json
import tkinter as tk
from tkinter import messagebox, ttk

from core.data import hr as hr_data, sysm
from core.services import alerts as alert_service
from core.services import auth
from ui.dialogs.form import (CHOICE, ENTITY, MULTILINE, PASSWORD, TEXT,
                             ask_form, field)
from ui.theme import PALETTE
from ui.widgets import DataTab, button, page_header


class SystemPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(24, 18, 24, 12))
        self.ctx = ctx
        page_header(self, "系统管理",
                    "账号与角色、操作审计、登录日志、定时任务与通知公告")
        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True, pady=(14, 0))
        self._build_users()
        self._build_roles()
        self._build_audits()
        self._build_logins()
        self._build_tasks()
        self._build_notices()
        self.book.bind("<<NotebookTabChanged>>", lambda _e: self.refresh())

    # ---------------------------------------------------------- 账号
    def _build_users(self) -> None:
        tab = DataTab(self.book, (
            ("username", "登录名", 120, "w"), ("display_name", "姓名", 100, "w"),
            ("role_name", "角色", 120, "w"), ("employee_name", "绑定员工", 110, "w"),
            ("state", "状态", 76, "center"), ("last_login_at", "最近登录", 150, "center"),
            ("created_at", "创建时间", 150, "center")),
            actions=(("＋ 新增账号", self.on_user_add, True),
                     ("修改", self.on_user_edit),
                     ("重置密码", self.on_user_password),
                     ("启用 / 停用", self.on_user_toggle),
                     ("刷新", self.refresh)),
            note="密码以 PBKDF2 加盐散列存储，忘记密码只能重置，无法反查")
        tab.on_activate = lambda _row: self.on_user_edit()
        self.tab_user = tab
        self.book.add(tab, text=" 用户账号 ")

    def _user_fields(self, editing: bool) -> list[dict]:
        roles = [(int(r["id"]), r["name"]) for r in sysm.list_roles(self.ctx.conn)]
        staff = hr_data.employee_options(self.ctx.conn)
        out = [
            field("username", "登录名", TEXT, required=True, width=26,
                  hint="登录后不可修改" if editing else "字母数字，建议用姓名拼音"),
            field("display_name", "姓名", TEXT, width=26),
            field("role_id", "角色", ENTITY, options=roles, required=True),
            field("employee_id", "绑定员工", ENTITY, options=staff),
        ]
        if not editing:
            out.append(field("password", "初始密码", PASSWORD, required=True,
                             width=26, hint="至少 6 位"))
        else:
            out.append(field("password", "新密码", PASSWORD, width=26,
                             hint="留空表示不改密码"))
        return out

    def on_user_add(self) -> None:
        ok = ask_form(self, "新增账号", self._user_fields(False),
                      initial={"role_id": self._default_role(), "password": "123456"},
                      width=440,
                      submit=lambda v: auth.create_user(self.ctx.conn, v,
                                                        self.ctx.operator))
        if ok:
            self.refresh()

    def _default_role(self) -> int:
        roles = sysm.list_roles(self.ctx.conn)
        for role in roles:
            if role["code"] == "staff":
                return int(role["id"])
        return int(roles[0]["id"]) if roles else 0

    def on_user_edit(self) -> None:
        row = self.tab_user.selected_or_warn("账号", self)
        if row is None:
            return
        initial = {"username": row["username"], "display_name": row["display_name"],
                   "role_id": row["role_id"], "employee_id": row["employee_id"]}
        ok = ask_form(self, f"修改账号 · {row['username']}",
                      self._user_fields(True), initial=initial, width=440,
                      submit=lambda v: auth.create_user(self.ctx.conn, v,
                                                        self.ctx.operator,
                                                        user_id=int(row["id"])))
        if ok:
            self.refresh()

    def on_user_password(self) -> None:
        row = self.tab_user.selected_or_warn("账号", self)
        if row is None:
            return
        ok = ask_form(self, f"重置密码 · {row['username']}", [
            field("password", "新密码", PASSWORD, required=True, width=24,
                  hint="至少 6 位，重置后请通知本人"),
        ], width=380,
            submit=lambda v: auth.reset_password(self.ctx.conn, int(row["id"]),
                                                 v["password"], self.ctx.operator))
        if ok:
            messagebox.showinfo("已重置", "密码已更新", parent=self)

    def on_user_toggle(self) -> None:
        row = self.tab_user.selected_or_warn("账号", self)
        if row is None:
            return
        active = not bool(row["is_active"])
        try:
            auth.set_active(self.ctx.conn, int(row["id"]), active, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("操作失败", str(exc), parent=self)
            return
        self.refresh()

    # ---------------------------------------------------------- 角色
    def _build_roles(self) -> None:
        tab = DataTab(self.book, (
            ("name", "角色", 130, "w"), ("code", "编码", 110, "w"),
            ("perm_text", "权限", 460, "w"), ("user_count", "账号数", 80, "e"),
            ("is_system", "内置", 66, "center"), ("note", "说明", 220, "w")),
            actions=(("＋ 新增角色", self.on_role_add, True),
                     ("修改权限", self.on_role_edit),
                     ("删除角色", self.on_role_delete),
                     ("刷新", self.refresh)),
            note="权限按模块授予；勾选「采购审批」才能审批采购申请")
        tab.on_activate = lambda _row: self.on_role_edit()
        self.tab_role = tab
        self.book.add(tab, text=" 角色权限 ")

    def on_role_add(self) -> None:
        RoleDialog(self, self.ctx)
        self.refresh()

    def on_role_edit(self) -> None:
        row = self.tab_role.selected_or_warn("角色", self)
        if row is None:
            return
        RoleDialog(self, self.ctx, dict(row))
        self.refresh()

    def on_role_delete(self) -> None:
        row = self.tab_role.selected_or_warn("角色", self)
        if row is None:
            return
        if not messagebox.askyesno("删除", f"确定删除角色「{row['name']}」？", parent=self):
            return
        try:
            with self.ctx.conn:
                sysm.delete_role(self.ctx.conn, int(row["id"]))
                sysm.audit(self.ctx.conn, self.ctx.operator, "系统", "删除角色",
                           row["name"], "")
        except Exception as exc:
            messagebox.showerror("删除失败", str(exc), parent=self)
            return
        self.refresh()

    # ---------------------------------------------------------- 审计
    def _build_audits(self) -> None:
        wrap = ttk.Frame(self.book, padding=(2, 10, 2, 4))
        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="模块", style="Muted.TLabel").pack(side="left")
        self.audit_module = ttk.Combobox(bar, width=14, state="readonly")
        self.audit_module.pack(side="left", padx=(4, 10))
        ttk.Label(bar, text="关键字", style="Muted.TLabel").pack(side="left")
        self.audit_keyword = ttk.Entry(bar, width=20)
        self.audit_keyword.pack(side="left", padx=(4, 8))
        self.audit_keyword.bind("<Return>", lambda _e: self.refresh())
        button(bar, "查询", self.refresh, accent=True)
        self.audit_summary = ttk.Label(wrap, text="", style="Muted.TLabel")
        self.audit_summary.pack(anchor="w", pady=(0, 6))
        from ui.widgets import table
        _wrap, self.audit_tree = table(wrap, (
            ("at", "时间", 150, "center"), ("operator", "操作员", 90, "w"),
            ("module", "模块", 90, "w"), ("action", "动作", 140, "w"),
            ("target", "对象", 200, "w"), ("detail", "详情", 420, "w")), height=15)
        self.tab_audit = wrap
        self.book.add(wrap, text=" 操作审计 ")

    def _build_logins(self) -> None:
        self.tab_login = DataTab(self.book, (
            ("at", "时间", 160, "center"), ("username", "账号", 140, "w"),
            ("result", "结果", 90, "center"), ("note", "说明", 300, "w")),
            actions=(("刷新", self.refresh),),
            note="登录失败集中出现要留意暴力破解；停用账号登录会被拒绝并记录")
        self.book.add(self.tab_login, text=" 登录日志 ")

    def _build_tasks(self) -> None:
        self.tab_task = DataTab(self.book, (
            ("code", "任务编码", 120, "w"), ("name", "任务名称", 160, "w"),
            ("interval_min", "间隔(分钟)", 100, "e"),
            ("last_run_at", "上次执行", 160, "center"),
            ("last_result", "执行结果", 320, "w"), ("state", "状态", 80, "center")),
            actions=(("立即执行", self.on_task_run, True),
                     ("启用 / 停用", self.on_task_toggle),
                     ("刷新", self.refresh)),
            note="预警扫描会汇总健康证、资质、保质期、低库存、采购逾期与整改超期")
        self.book.add(self.tab_task, text=" 定时任务 ")

    def on_task_run(self) -> None:
        row = self.tab_task.selected_or_warn("任务", self)
        if row is None:
            return
        if row["code"] != "alert":
            messagebox.showinfo("暂不支持", "当前只有预警扫描任务可以手动执行",
                                parent=self)
            return
        try:
            counts = alert_service.refresh(self.ctx.conn, self.ctx.operator)
        except Exception as exc:
            messagebox.showerror("执行失败", str(exc), parent=self)
            return
        messagebox.showinfo("执行完成",
                            f"共生成 {sum(counts.values())} 条待办\n"
                            + "、".join(f"{k} {v}" for k, v in counts.items()),
                            parent=self)
        self.refresh()

    def on_task_toggle(self) -> None:
        row = self.tab_task.selected_or_warn("任务", self)
        if row is None:
            return
        with self.ctx.conn:
            sysm.set_task_active(self.ctx.conn, int(row["id"]), not row["is_active"])
        self.refresh()

    def _build_notices(self) -> None:
        self.tab_notice = DataTab(self.book, (
            ("title", "标题", 240, "w"), ("level", "级别", 80, "center"),
            ("publisher", "发布人", 100, "w"),
            ("published_at", "发布时间", 160, "center"),
            ("state", "状态", 80, "center"), ("body", "内容", 400, "w")),
            actions=(("＋ 新增公告", self.on_notice_add, True),
                     ("启用 / 停用", self.on_notice_toggle),
                     ("刷新", self.refresh)),
            note="启用的公告会显示在仪表板的通知区")
        self.book.add(self.tab_notice, text=" 通知公告 ")

    def on_notice_add(self) -> None:
        ok = ask_form(self, "发布公告", [
            field("title", "标题", TEXT, required=True, width=34),
            field("level", "级别", CHOICE, options=["普通", "重要", "紧急"]),
            field("body", "内容", MULTILINE, width=34),
        ], width=460,
            submit=lambda v: self._save_notice(v))
        if ok:
            self.refresh()

    def _save_notice(self, values: dict) -> int:
        title = str(values.get("title", "")).strip()
        if not title:
            raise ValueError("标题不能为空")
        from core.data import generic
        with self.ctx.conn:
            new_id = generic.insert(self.ctx.conn, "notice", {
                "title": title, "body": values.get("body", ""),
                "level": values.get("level", "普通"),
                "publisher": self.ctx.operator, "is_active": 1})
            sysm.audit(self.ctx.conn, self.ctx.operator, "系统", "发布公告", title, "")
        return new_id

    def on_notice_toggle(self) -> None:
        row = self.tab_notice.selected_or_warn("公告", self)
        if row is None:
            return
        from core.data import generic
        with self.ctx.conn:
            generic.update(self.ctx.conn, "notice", int(row["id"]),
                           {"is_active": 0 if row["is_active"] else 1})
        self.refresh()

    # ---------------------------------------------------------- 刷新
    def refresh(self) -> None:
        conn = self.ctx.conn
        users = conn.execute("""
            SELECT u.*, r.name AS role_name, e.name AS employee_name
            FROM app_user u
            LEFT JOIN role r ON r.id = u.role_id
            LEFT JOIN employee e ON e.id = u.employee_id
            ORDER BY u.id
        """).fetchall()
        self.tab_user.set_rows(
            users,
            values=lambda r: (r["username"], r["display_name"] or "—",
                              r["role_name"] or "未分配", r["employee_name"] or "—",
                              "启用" if r["is_active"] else "停用",
                              r["last_login_at"] or "从未登录", r["created_at"]),
            tag=lambda r, i: ("ok",) if r["is_active"] else ("danger",))

        roles = sysm.list_roles(conn)
        self.tab_role.set_rows(
            roles,
            values=lambda r: (r["name"], r["code"], _perm_text(r["perms"]),
                              r["user_count"], "是" if r["is_system"] else "否",
                              r["note"] or "—"))

        modules = sysm.audit_modules(conn)
        self.audit_module.configure(values=["全部"] + modules)
        if not self.audit_module.get():
            self.audit_module.set("全部")
        module = "" if self.audit_module.get() in ("", "全部") else self.audit_module.get()
        audits = sysm.list_audits(conn, module=module,
                                  keyword=self.audit_keyword.get().strip())
        self.audit_tree.delete(*self.audit_tree.get_children())
        for index, r in enumerate(audits):
            self.audit_tree.insert("", "end", values=(
                r["at"], r["operator"], r["module"], r["action"], r["target"],
                r["detail"]), tags=("odd",) if index % 2 else ())
        self.audit_summary.configure(text=f"共 {len(audits)} 条操作记录")

        self.tab_login.set_rows(
            [dict(r) for r in sysm.list_logins(conn, 300)],
            values=lambda r: (r["at"], r["username"], r["result"], r["note"] or "—"),
            tag=lambda r, i: ("danger",) if r["result"] != "成功"
            else ("odd",) if i % 2 else ())

        self.tab_task.set_rows(
            [dict(r) for r in sysm.list_tasks(conn)],
            values=lambda r: (r["code"], r["name"], r["interval_min"],
                              r["last_run_at"] or "从未执行",
                              r["last_result"] or "—",
                              "启用" if r["is_active"] else "停用"),
            tag=lambda r, i: ("ok",) if r["is_active"] else ("warn",))

        notices = [dict(r) for r in sysm.list_notices(conn)]
        self.tab_notice.set_rows(
            notices,
            values=lambda r: (r["title"], r["level"], r["publisher"] or "—",
                              r["published_at"], "启用" if r["is_active"] else "停用",
                              r["body"] or "—"),
            tag=lambda r, i: ("ok",) if r["is_active"] else ("warn",))


def _perm_text(raw: str) -> str:
    try:
        perms = json.loads(raw or "[]")
    except (json.JSONDecodeError, TypeError):
        return "—"
    if not isinstance(perms, list):
        return "—"
    labels = dict(auth.MODULES)
    out = [labels.get(p, "采购审批" if p == "purchase:approve" else p)
           for p in perms if p != "all"]
    return "、".join(out) or "—"


class RoleDialog(tk.Toplevel):
    """角色与权限：勾选模块即可，保存后立即生效（重新登录后导航变化）。"""

    def __init__(self, parent, ctx, row: dict | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.row = row
        self.title("角色权限" if row is None else f"修改角色 · {row['name']}")
        self.configure(bg=PALETTE["surface"])
        self.transient(parent)

        wrap = ttk.Frame(self, style="Surface.TFrame", padding=(26, 22, 26, 18))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="角色与权限", style="SurfaceH2.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="勾选这个角色可以进入的模块；不勾的页面在导航里不显示",
                  style="SurfaceMuted.TLabel").pack(anchor="w", pady=(3, 12))

        form = ttk.Frame(wrap, style="Surface.TFrame")
        form.pack(fill="x")
        self.name = tk.StringVar(value=row["name"] if row else "")
        self.code = tk.StringVar(value=row["code"] if row else "")
        self.note = tk.StringVar(value=row["note"] if row else "")
        for index, (label, var, state) in enumerate((
                ("角色名称", self.name, "normal"),
                ("角色编码", self.code, "disabled" if row else "normal"),
                ("说明", self.note, "normal"))):
            ttk.Label(form, text=label, style="Surface.TLabel").grid(
                row=index, column=0, sticky="e", padx=(0, 10), pady=5)
            ttk.Entry(form, textvariable=var, width=30,
                      state=state).grid(row=index, column=1, sticky="w", pady=5)

        ttk.Separator(wrap, orient="horizontal").pack(fill="x", pady=(14, 10))
        ttk.Label(wrap, text="模块权限", style="SurfaceH2.TLabel").pack(anchor="w")
        grid = ttk.Frame(wrap, style="Surface.TFrame")
        grid.pack(fill="x", pady=(6, 0))
        current = set(sysm.role_perms(ctx.conn, row["id"]) if row else [])
        self.vars: dict[str, tk.IntVar] = {}
        for index, (code, label) in enumerate(auth.MODULES):
            var = tk.IntVar(value=1 if code in current or "all" in current else 0)
            ttk.Checkbutton(grid, text=label, variable=var,
                            style="TCheckbutton").grid(
                row=index // 4, column=index % 4, sticky="w", padx=(0, 18), pady=3)
            self.vars[code] = var
        approve = tk.IntVar(value=1 if "purchase:approve" in current else 0)
        ttk.Checkbutton(grid, text="采购审批", variable=approve,
                        style="TCheckbutton").grid(
            row=len(auth.MODULES) // 4 + 1, column=0, columnspan=2,
            sticky="w", pady=(6, 0))
        self.vars["purchase:approve"] = approve

        self.error = tk.StringVar()
        ttk.Label(wrap, textvariable=self.error, style="Surface.TLabel",
                  foreground=PALETTE["danger"]).pack(anchor="w", pady=(8, 0))

        bar = ttk.Frame(wrap, style="Surface.TFrame")
        bar.pack(fill="x", pady=(14, 0))
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="保存", style="Accent.TButton",
                   command=self.on_ok).pack(side="right", padx=(0, 10))

        self.update_idletasks()
        self.geometry(f"+{parent.winfo_rootx() + 120}+{parent.winfo_rooty() + 80}")
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def on_ok(self) -> None:
        perms = [code for code, var in self.vars.items() if var.get()]
        try:
            auth.save_role(self.ctx.conn, self.name.get().strip(), perms,
                           self.note.get().strip(),
                           role_id=int(self.row["id"]) if self.row else None,
                           code=self.code.get().strip(), operator=self.ctx.operator)
        except Exception as exc:
            self.error.set(str(exc))
            return
        self.destroy()
