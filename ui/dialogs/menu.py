"""菜单编排、发布提示与版本历史对话框。"""
from __future__ import annotations

import json
import tkinter as tk
from tkinter import messagebox, ttk

from core import repo
from core.services import version as version_service
from ui.theme import FONT, PALETTE
from ui.widgets import SearchCombo

MEAL_LABEL = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}


def menu_display(menu) -> str:
    """统一描述菜单：日期可为空（未定），名称优先用自定义 meal_label。"""
    day = menu["menu_date"] or "未定日期"
    label = menu["meal_label"] or MEAL_LABEL.get(menu["meal_type"], "")
    return f"{day} · {label}"


class PromptDialog(tk.Toplevel):
    """单行文本输入，返回 None 表示取消。"""

    def __init__(self, master, title: str, label: str, hint: str = "") -> None:
        super().__init__(master)
        self.title(title)
        self.resizable(False, False)
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())
        self.value: str | None = None

        wrap = ttk.Frame(self, padding=(20, 16, 20, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=title, style="H1.TLabel").pack(anchor="w")
        if hint:
            ttk.Label(wrap, text=hint, style="Muted.TLabel").pack(anchor="w", pady=(2, 10))
        ttk.Label(wrap, text=label).pack(anchor="w", pady=(8, 4))
        self.var = tk.StringVar()
        entry = ttk.Entry(wrap, textvariable=self.var, width=44, font=(FONT, 10))
        entry.pack(fill="x")
        entry.focus_set()

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(14, 0))
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="确定", style="Accent.TButton",
                   command=self._ok).pack(side="right", padx=(0, 8))
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()

    def _ok(self) -> None:
        self.value = self.var.get().strip()
        self.destroy()

    def ask(self) -> str | None:
        self.wait_window()
        return self.value


class ArrangeDialog(tk.Toplevel):
    """菜单编排：选菜 + 份数 + 排序（骨架用按钮移动，正式版换拖拽）。"""

    COLS = (("sort", "序", 45, "center"), ("dish", "菜品", 200, "w"),
            ("portions", "份数", 80, "e"), ("allergen", "过敏原", 120, "w"))

    def __init__(self, master, ctx, menu_id: int, on_done=None) -> None:
        super().__init__(master)
        self.ctx = ctx
        self.menu_id = menu_id
        self.on_done = on_done
        menu = repo.get_menu(ctx.conn, menu_id)
        self.title(f"菜单编排 · {menu_display(menu)}")
        self.geometry("820x520")
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(18, 14, 18, 12))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="菜单编排", style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="同一日期同一餐次只有一张菜单，发布后修改须走「修订」",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 10))

        add = ttk.Frame(wrap)
        add.pack(fill="x", pady=(0, 10))
        self.dishes = repo.list_dishes(ctx.conn)
        self.dish_map = {d["name"]: int(d["id"]) for d in self.dishes}
        self.dish_combo = SearchCombo(add, width=24)
        self.dish_combo.pack(side="left")
        self.dish_combo.set_items(list(self.dish_map))
        if self.dishes:
            self.dish_combo.select(self.dishes[0]["name"])
        ttk.Label(add, text="可输入筛选", style="Muted.TLabel").pack(
            side="left", padx=(8, 12))
        self.portions_var = tk.StringVar(value="100")
        ttk.Entry(add, textvariable=self.portions_var, width=8).pack(side="left", padx=8)
        ttk.Label(add, text="份").pack(side="left")
        ttk.Button(add, text="加入菜单", command=self.on_add).pack(side="left", padx=12)
        ttk.Button(add, text="移出菜单", command=self.on_remove).pack(side="left")

        table = ttk.Frame(wrap)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=[c[0] for c in self.COLS],
                                 show="headings", selectmode="browse")
        for key, text, width, anchor in self.COLS:
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor)
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        sb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=sb.set)

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="上移", command=lambda: self.on_move(-1)).pack(side="left")
        ttk.Button(bar, text="下移", command=lambda: self.on_move(1)).pack(side="left", padx=8)
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right")
        self.refresh()

    def refresh(self) -> None:
        items = repo.list_menu_items(self.ctx.conn, self.menu_id)
        self.tree.delete(*self.tree.get_children())
        for it in items:
            self.tree.insert("", "end", iid=str(it["id"]), values=(
                it["sort_order"], it["dish_name"], it["planned_portions"],
                it["allergen_tags"] or "-"))
        self._notify()

    def _notify(self) -> None:
        if self.on_done:
            self.on_done()

    def on_add(self) -> None:
        name = self.dish_combo.value()
        if name not in self.dish_map:
            messagebox.showinfo("未选择", "请选择一道菜品", parent=self)
            return
        dish_id = self.dish_map[name]
        if any(int(it["dish_id"]) == dish_id
               for it in repo.list_menu_items(self.ctx.conn, self.menu_id)):
            messagebox.showinfo("已在菜单中",
                                f"「{name}」已经在这张菜单里了，请直接调整份数",
                                parent=self)
            return
        try:
            portions = int(float(self.portions_var.get()))
        except ValueError:
            messagebox.showerror("份数无效", "计划份数必须是整数", parent=self)
            return
        if portions <= 0:
            messagebox.showerror("份数无效", "计划份数必须大于 0", parent=self)
            return
        with self.ctx.conn:
            repo.add_menu_item(self.ctx.conn, self.menu_id, dish_id, portions)
        self.refresh()

    def on_remove(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        with self.ctx.conn:
            repo.delete_menu_item(self.ctx.conn, int(sel[0]))
        self.refresh()

    def on_move(self, delta: int) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        items = repo.list_menu_items(self.ctx.conn, self.menu_id)
        ids = [int(i["id"]) for i in items]
        cur = int(sel[0])
        idx = ids.index(cur)
        new_idx = idx + delta
        if not 0 <= new_idx < len(ids):
            return
        ids[idx], ids[new_idx] = ids[new_idx], ids[idx]
        with self.ctx.conn:
            for order, item_id in enumerate(ids, start=1):
                self.ctx.conn.execute("UPDATE menu_item SET sort_order = ? WHERE id = ?",
                                      (order + 1000, item_id))
            for order, item_id in enumerate(ids, start=1):
                self.ctx.conn.execute("UPDATE menu_item SET sort_order = ? WHERE id = ?",
                                      (order, item_id))
        self.refresh()
        self.tree.selection_set(str(cur))


class VersionsDialog(tk.Toplevel):
    """推送历史：版本时间线 + 快照只读查看。"""

    COLS = (("ver", "版本", 70, "center"), ("status", "状态", 90, "center"),
            ("time", "发布时间", 150, "w"), ("by", "发布人", 90, "center"),
            ("note", "变更说明", 240, "w"))

    STATUS_LABEL = {"draft": "草稿", "published": "生效中", "archived": "已归档"}

    def __init__(self, master, ctx, menu_id: int) -> None:
        super().__init__(master)
        self.ctx = ctx
        self.menu_id = menu_id
        menu = repo.get_menu(ctx.conn, menu_id)
        self.title(f"推送历史 · {menu_display(menu)}")
        self.geometry("900x600")
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(18, 14, 18, 12))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="推送历史（版本快照）", style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="已发布版本不可编辑，历史内容原样可回溯",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 10))

        table = ttk.Frame(wrap)
        table.pack(fill="x")
        self.tree = ttk.Treeview(table, columns=[c[0] for c in self.COLS],
                                 show="headings", height=8, selectmode="browse")
        for key, text, width, anchor in self.COLS:
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor)
        self.tree.pack(side="left", fill="x", expand=True)
        sb = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        sb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self.show_snapshot())

        ttk.Label(wrap, text="快照内容（只读）", style="H2.TLabel").pack(
            anchor="w", pady=(12, 4))
        self.text = tk.Text(wrap, height=12, wrap="word", font=("Consolas", 9),
                            bg="#FBFDFC", fg=PALETTE["text"], relief="flat",
                            highlightthickness=1, highlightbackground=PALETTE["line"])
        self.text.pack(fill="both", expand=True)
        self.refresh()

    def refresh(self) -> None:
        rows = version_service.history(self.ctx.conn, self.menu_id)
        self.tree.delete(*self.tree.get_children())
        for v in rows:
            self.tree.insert("", "end", iid=str(v["version_no"]), values=(
                f"v{v['version_no']}", self.STATUS_LABEL.get(v["status"], v["status"]),
                v["published_at"], v["published_by"], v["change_note"]))
        if rows:
            self.tree.selection_set(str(rows[0]["version_no"]))

    def show_snapshot(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        rows = {str(v["version_no"]): v for v in version_service.history(
            self.ctx.conn, self.menu_id)}
        v = rows.get(sel[0])
        if not v:
            return
        snap = json.loads(v["snapshot"])
        lines = [f"{snap['menu_date']}  {snap['meal_type']}", ""]
        for it in snap["items"]:
            lines.append(f"  {it['sort']}. {it['name']}    {it['portions']} 份   "
                         f"¥{it['price']:.2f}   过敏原：{it['allergens'] or '无'}")
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", "\n".join(lines))
        self.text.configure(state="disabled")
