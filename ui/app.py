"""主窗口：登录 → 左侧导航（按权限过滤）+ 页面栈 + 状态栏。"""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from core import repo
from core.data import sysm
from core.services import auth
from ui.dialogs.ledger import LedgerDialog
from ui.dialogs.login import LoginDialog
from ui.pages.basis import BasisPage
from ui.pages.dashboard import DashboardPage
from ui.pages.departments import DepartmentsPage
from ui.pages.dishes import DishesPage
from ui.pages.finance import FinancePage
from ui.pages.food_safety import FoodSafetyPage
from ui.pages.health import HealthPage
from ui.pages.ingredients import IngredientsPage
from ui.pages.layout import LayoutPage
from ui.pages.menus import MenusPage
from ui.pages.purchase import PurchasePage
from ui.pages.reports import ReportsPage
from ui.pages.staff import StaffPage
from ui.pages.system import SystemPage
from ui import icons
from ui.theme import FONT, PALETTE, apply_styles

# 导航按「概览 / 业务 / 系统」分组：十几个条目平铺容易看花眼，
# 分组标题只影响显示，权限与快捷键仍按扁平顺序走。
NAV_GROUPS = (
    ("概览", ("dashboard", "layout")),
    ("业务", ("ingredients", "dishes", "menus", "purchase", "finance",
              "staff", "food", "reports")),
    ("系统", ("basis", "departments", "system", "health")),
)

# (页面键, 图标, 标题, 权限码)
NAV = (
    ("dashboard", "▦", "仪表板", "dashboard"),
    ("layout", "▧", "食堂布局", "layout"),
    ("ingredients", "▤", "食材台账", "inventory"),
    ("dishes", "◈", "菜品库", "dishes"),
    ("menus", "☰", "菜单与版本", "menus"),
    ("purchase", "⇄", "采购与供应商", "purchase"),
    ("finance", "¥", "收支与工资", "finance"),
    ("staff", "◎", "员工与健康证", "hr"),
    ("food", "✚", "食品安全与追溯", "food"),
    ("reports", "▥", "报表与预警", "reports"),
    ("basis", "▩", "基础数据", "basis"),
    ("departments", "▣", "部门管理", "departments"),
    ("system", "⚙", "系统管理", "system"),
    ("health", "✓", "数据自检", "health"),
)

PAGES = {
    "dashboard": DashboardPage,
    "layout": LayoutPage,
    "ingredients": IngredientsPage,
    "dishes": DishesPage,
    "menus": MenusPage,
    "purchase": PurchasePage,
    "finance": FinancePage,
    "staff": StaffPage,
    "food": FoodSafetyPage,
    "reports": ReportsPage,
    "basis": BasisPage,
    "departments": DepartmentsPage,
    "system": SystemPage,
    "health": HealthPage,
}

# 初始最佳尺寸：以此尺寸实测过全部页面，按钮与信息全部可见
BASE_W, BASE_H = 1340, 866
MIN_W, MIN_H = 1020, 640


class App(tk.Tk):
    def __init__(self, ctx, require_login: bool = True,
                 perms: list[str] | None = None, user=None) -> None:
        super().__init__()
        self.ctx = ctx
        self.cancelled = False
        self.user = user
        self.perms = perms or ["all"]
        self._current: str | None = None
        self.title("校园餐厅食材与菜单管理系统 · 本地版")
        try:                       # 让 1 磅 = 实际 DPI 下的真实物理尺寸，文字才清晰
            dpi = self.winfo_fpixels("1i")
            self.tk.call("tk", "scaling", dpi / 72.0)
        except Exception:
            pass
        self._fit_screen()
        apply_styles(self)

        if require_login:
            self.withdraw()
            logged = LoginDialog(self, ctx).show()
            if logged is None:
                self.cancelled = True
                self.destroy()
                return
            self.user = logged
            self.ctx.operator = str(logged["username"])
            self.perms = auth.perms_of(ctx.conn, logged)
            self.title(f"校园餐厅食材与菜单管理系统 · {logged['display_name'] or logged['username']}")

        self.visible_nav = [(k, i, t) for k, i, t, code in NAV
                            if auth.can(self.perms, code)]
        self._build_status()
        self._build_nav()
        self._build_pages()
        self._bind_shortcuts()
        self.show(self.visible_nav[0][0] if self.visible_nav else "dashboard")
        self.deiconify()

    # ------------------------------------------------------------ 尺寸
    def _fit_screen(self) -> None:
        """按屏幕给初始尺寸：自由缩放，但默认落在最佳尺寸上。"""
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(BASE_W, max(sw - 60, MIN_W))
        height = min(BASE_H, max(sh - 90, MIN_H))
        x = (sw - width) // 2
        y = max((sh - height) // 2 - 18, 8)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(MIN_W, MIN_H)

    # ------------------------------------------------------------ 状态栏
    def _build_status(self) -> None:
        bar = tk.Frame(self, bg=PALETTE["surface"], height=30)
        bar.pack(side="bottom", fill="x")
        ttk.Separator(self, orient="horizontal").pack(side="bottom", fill="x")
        # 右侧的时钟与登录人先排：状态文字很长时（数据文件路径 + 各项计数），
        # 反过来排会把时钟挤出窗口右边缘，只剩半截「11-03 32:」。
        self.clock = tk.StringVar()
        tk.Label(bar, textvariable=self.clock, bg=PALETTE["surface"],
                 fg=PALETTE["muted"], font=(FONT, 9), padx=14).pack(side="right")
        self.who = tk.StringVar()
        if self.user is not None:
            self.who.set(f"{self.user['display_name'] or self.user['username']}"
                         f"（{self.user['role_name'] or '未分配角色'}）")
        tk.Label(bar, textvariable=self.who, bg=PALETTE["surface"],
                 fg=PALETTE["accent"], font=(FONT, 9, "bold"),
                 padx=10).pack(side="right")
        self.status = tk.StringVar()
        tk.Label(bar, textvariable=self.status, bg=PALETTE["surface"],
                 fg=PALETTE["muted"], font=(FONT, 9), anchor="w",
                 padx=14).pack(side="left", fill="x", expand=True)
        self._tick()

    def _tick(self) -> None:
        import datetime
        self.clock.set(datetime.datetime.now().strftime("%Y-%m-%d  %H:%M:%S"))
        self.after(1000, self._tick)

    def _update_status(self) -> None:
        c = repo.counts(self.ctx.conn)
        try:
            pending = sysm.open_alerts(self.ctx.conn)
        except Exception:
            pending = 0
        # 只报文件名：完整路径动辄七八十字符，一行放不下会把时钟顶出屏幕
        name = Path(str(self.ctx.db_path)).name
        self.status.set(
            f"{name}    ·    食材 {c['ingredients']}   菜品 {c['dishes']}   "
            f"菜单 {c['menus']}   流水 {c['tx']}   版本 {c['versions']}   "
            f"待办预警 {pending}")

    # ------------------------------------------------------------ 导航
    def _build_nav(self) -> None:
        nav = tk.Frame(self, bg=PALETTE["nav"], width=214)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        self._nav = nav
        self._nav_items: dict[str, dict] = {}
        self._nav_hover_key: str | None = None

        brand = tk.Frame(nav, bg=PALETTE["nav"])
        brand.pack(fill="x", padx=18, pady=(14, 10))
        mark = tk.Canvas(brand, width=34, height=34, bg=PALETTE["nav"],
                         highlightthickness=0)
        mark.pack(side="left")
        icons.draw_brand(mark, 34, PALETTE["accent"])
        titles = tk.Frame(brand, bg=PALETTE["nav"])
        titles.pack(side="left", padx=(10, 0))
        tk.Label(titles, text="食堂管理", bg=PALETTE["nav"], fg="#FFFFFF",
                 font=(FONT, 14, "bold"), anchor="w").pack(anchor="w")
        tk.Label(titles, text="CANTEEN  MANAGER", bg=PALETTE["nav"],
                 fg=PALETTE["nav_muted"], font=(FONT, 6), anchor="w").pack(anchor="w")

        visible = {key for key, _i, _l in self.visible_nav}
        for group, keys in NAV_GROUPS:
            shown = [k for k in keys if k in visible]
            if not shown:
                continue
            head = tk.Frame(nav, bg=PALETTE["nav"])
            head.pack(fill="x", padx=22, pady=(9, 4))
            tk.Label(head, text=group, bg=PALETTE["nav"],
                     fg=PALETTE["nav_muted"], font=(FONT, 8),
                     anchor="w").pack(side="left")
            tk.Frame(head, bg="#3A2F26", height=1).pack(
                side="left", fill="x", expand=True, padx=(8, 2), pady=(1, 0))
            for key in shown:
                _k, icon, label, _perm = next(row for row in NAV if row[0] == key)
                self._nav_items[key] = self._nav_item(nav, key, icon, label)

        tk.Label(nav, text="本地单机 · 数据不出本机 · Ctrl+1~9 切换",
                 bg=PALETTE["nav"], fg=PALETTE["nav_muted"], font=(FONT, 8),
                 wraplength=182, justify="left").pack(side="bottom", pady=10, padx=18)

        nav.bind("<Motion>", self._nav_motion)
        nav.bind("<Leave>", lambda _e: self._nav_apply_hover(None))

    def _nav_item(self, parent, key: str, icon: str, label: str) -> dict:
        """一条导航：左侧 3px 指示条 + 线条图标 + 文字，选中时整块深咖啡底。"""
        row = tk.Frame(parent, bg=PALETTE["nav"], cursor="hand2")
        row.pack(fill="x", padx=10, pady=0)
        bar = tk.Frame(row, bg=PALETTE["nav"], width=3)
        bar.pack(side="left", fill="y")
        body = tk.Frame(row, bg=PALETTE["nav"])
        body.pack(side="left", fill="both", expand=True)
        # 图标用 Canvas 现画：字体符号（▦ ▧ ◈）粗细不齐，换台机器还可能被替换成方块
        ic = tk.Canvas(body, width=20, height=20, bg=PALETTE["nav"],
                       highlightthickness=0, bd=0, takefocus=0)
        ic.pack(side="left", padx=(9, 9), pady=6)
        icons.draw(ic, key, 0, 0, 20, PALETTE["nav_muted"])
        tx = tk.Label(body, text=label, bg=PALETTE["nav"], fg=PALETTE["nav_text"],
                      font=(FONT, 10), anchor="w")
        tx.pack(side="left", fill="x", expand=True, pady=6)
        item = {"row": row, "bar": bar, "body": body, "icon": ic, "text": tx,
                "key": key}
        for widget in (row, bar, body, ic, tx):
            widget.bind("<Button-1>", lambda _e, k=key: self.show(k))
        return item

    def _paint_icon(self, item: dict, color: str) -> None:
        """换色重画图标 —— 线条图标改不了 fill，只能清掉重来。"""
        canvas = item["icon"]
        canvas.delete("all")
        icons.draw(canvas, item["key"], 0, 0, 20, color)

    def _nav_motion(self, event) -> None:
        """按指针 y 找当前悬停项：比给每个子控件绑 Enter/Leave 稳，不会闪。"""
        hit = None
        for key, item in self._nav_items.items():
            try:
                top = item["row"].winfo_rooty() - self._nav.winfo_rooty()
                bottom = top + item["row"].winfo_height()
            except tk.TclError:
                continue
            if top <= event.y < bottom:
                hit = key
                break
        self._nav_apply_hover(hit)

    def _nav_apply_hover(self, key: str | None) -> None:
        if key == self._nav_hover_key:
            return
        self._nav_hover_key = key
        for item_key, item in self._nav_items.items():
            if item_key == self._current:
                continue
            bg = PALETTE["nav_hover"] if item_key == key else PALETTE["nav"]
            for name in ("row", "body", "icon"):
                item[name].configure(bg=bg)
            item["text"].configure(bg=bg)
            self._paint_icon(item, PALETTE["nav_text"] if item_key == key
                             else PALETTE["nav_muted"])

    def _sync_nav(self) -> None:
        for key, item in self._nav_items.items():
            active = key == self._current
            bg = PALETTE["nav_active"] if active else PALETTE["nav"]
            item["row"].configure(bg=bg)
            item["body"].configure(bg=bg)
            item["icon"].configure(bg=bg)
            self._paint_icon(item, PALETTE["accent_soft"] if active
                             else PALETTE["nav_muted"])
            item["text"].configure(bg=bg, fg="#FFFFFF" if active
                                   else PALETTE["nav_text"],
                                   font=(FONT, 10, "bold") if active else (FONT, 10))
            item["bar"].configure(bg=PALETTE["accent_soft"] if active
                                  else PALETTE["nav"])

    def _build_pages(self) -> None:
        self.content = ttk.Frame(self)
        self.content.pack(side="left", fill="both", expand=True)
        self.pages: dict[str, ttk.Frame] = {}
        self._current: str | None = None
        # 只创建有权限的页面，未显示的页面不参与 resize 重排，缩放才不卡
        for key, _icon, _label in self.visible_nav:
            self.pages[key] = PAGES[key](self.content, self.ctx)

    def _bind_shortcuts(self) -> None:
        for index, (key, _icon, _label) in enumerate(self.visible_nav, start=1):
            if index > 9:
                break
            self.bind_all(f"<Control-Key-{index}>", lambda _e, k=key: self.show(k))
        self.bind_all("<F5>", lambda _e: self._refresh_current())

    # ------------------------------------------------------------ 路由
    def _refresh_current(self) -> None:
        for key, page in self.pages.items():
            if page.winfo_ismapped():
                self.show(key)
                return

    def show(self, key: str) -> None:
        if key not in self.pages:
            return
        page = self.pages[key]
        if self._current and self._current != key:
            self.pages[self._current].pack_forget()
        if not page.winfo_ismapped():
            page.pack(fill="both", expand=True)
        self._current = key
        self._nav_hover_key = None
        self._sync_nav()
        refresh = getattr(page, "refresh", None)
        if callable(refresh):
            try:
                refresh()
            except Exception as exc:      # 单页出错不拖垮整个窗口
                messagebox.showerror("页面刷新失败", str(exc))
        self._update_status()

    def open_ledger(self, ingredient_id: int) -> None:
        LedgerDialog(self, self.ctx, ingredient_id)

    def refresh_all(self) -> None:
        """导入数据等操作后，刷新当前页与状态栏。"""
        for page in self.pages.values():
            refresh = getattr(page, "refresh", None)
            if callable(refresh) and page.winfo_ismapped():
                try:
                    refresh()
                except Exception:
                    pass
        self._update_status()
