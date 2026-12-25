"""登录窗口：深色食堂背景 + 浮在上面的一张卡片。

参考的是同类的点餐系统：背景负责氛围（暖色吊灯、暗调餐厅），
中间一张浅色卡片负责写字，视线很自然地落到输入框上。

设计要点：
    · 左侧品牌（白字）、右侧卡片（深字），靠明暗分开，不用画分割线
    · 失败提示统一为「账号或密码不正确」，不泄露账号是否存在
    · 记住上次登录名（存 setting 表），换人用不必重打
    · 素材缺失时退回纯色底，不会因为少两张图就打不开
"""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk

from core.data import basis
from core.paths import resource_path
from core.services import auth
from ui import icons
from ui.theme import FONT, PALETTE

ASSETS = resource_path("ui", "assets")
BG_FILE = ASSETS / "login_bg_dark.png"
CARD_FILE = ASSETS / "login_card.png"

WIN_W, WIN_H = 960, 600
CARD_W, CARD_H = 400, 480
CARD_PAD = 40                     # 卡片图四周留给投影的透明边
CARD_X, CARD_Y = 460, 40          # 卡片图左上角
CARD_BG = "#FDF8F1"               # 和卡片图里的填色一致


class LoginDialog(tk.Toplevel):
    def __init__(self, parent, ctx) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.user = None
        self._bg_photo = None         # PhotoImage 必须留引用，否则会被回收
        self._card_photo = None
        self.title("登录 · 食堂管理系统")
        self.configure(bg="#241610")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.on_cancel)

        self._build_backdrop()
        self._build_form()

        self.bind("<Return>", lambda _e: self.on_login())
        self.bind("<Escape>", lambda _e: self.on_cancel())
        self.update_idletasks()
        self._center(parent)
        if self._last_user:
            self.entry_pass.focus_set()
        else:
            self.entry_user.focus_set()
        try:
            self.grab_set()
        except tk.TclError:
            pass

    # ------------------------------------------------------------ 背景与品牌
    def _build_backdrop(self) -> None:
        canvas = tk.Canvas(self, width=WIN_W, height=WIN_H,
                           highlightthickness=0, bd=0, bg="#241610")
        canvas.pack(fill="both", expand=True)
        self.canvas = canvas

        self._paint_photo(canvas, BG_FILE, 0, 0, WIN_W, WIN_H, "_bg_photo")
        # 卡片图自带 40px 投影边，所以左上角要往左上偏移同样的距离
        self._paint_photo(canvas, CARD_FILE, CARD_X, CARD_Y,
                          CARD_W + CARD_PAD * 2, CARD_H + CARD_PAD * 2,
                          "_card_photo")

        # 品牌区：白字压在暗背景上
        ink, soft = "#FFFFFF", "#D9C9B8"
        canvas.create_text(132, 60, anchor="nw", text="食堂管理系统",
                           font=(FONT, 24, "bold"), fill=ink)
        canvas.create_text(134, 108, anchor="nw",
                           text="CANTEEN  MANAGEMENT  SYSTEM",
                           font=(FONT, 7), fill="#A8927A")
        canvas.create_text(64, 232, anchor="nw", text="台账、菜单、成本，",
                           font=(FONT, 16), fill=soft)
        canvas.create_text(64, 266, anchor="nw", text="一处管清楚",
                           font=(FONT, 16), fill=soft)

        points = ("本地单机运行，数据不出这台电脑",
                  "14 个功能页，从进货管到留痕",
                  "一键备份，换台机器拷过去就能用")
        for index, text in enumerate(points):
            y = 372 + index * 42
            canvas.create_oval(66, y - 4, 74, y + 4,
                               fill=PALETTE["accent_soft"], outline="")
            canvas.create_text(88, y, anchor="w", text=text,
                               font=(FONT, 10), fill=soft)

        canvas.create_text(64, WIN_H - 78, anchor="w",
                           text="首次登录请到「系统管理」修改默认口令",
                           font=(FONT, 8), fill="#9A836C")
        canvas.create_text(64, WIN_H - 44, anchor="w",
                           text="v1.0 · schema v8 · 2026",
                           font=(FONT, 8), fill="#7C6A56")

        # 品牌标画在最上层，和标题左端对齐
        badge = tk.Canvas(self, width=56, height=56, bg="#241610",
                          highlightthickness=0, bd=0)
        badge.place(x=64, y=56)
        icons.draw_brand(badge, 56, PALETTE["accent"])

    def _paint_photo(self, canvas, path: Path, x, y, w, h, attr) -> None:
        """贴一张图到画布；图或 Pillow 缺失时静默跳过（底下有纯色兜底）。"""
        try:
            from PIL import Image, ImageTk
            if not path.exists():
                return
            image = Image.open(path).convert("RGBA").resize((w, h), Image.LANCZOS)
            photo = ImageTk.PhotoImage(image)
            setattr(self, attr, photo)
            canvas.create_image(x, y, anchor="nw", image=photo)
        except Exception:
            return

    # ------------------------------------------------------------ 卡片表单
    def _build_form(self) -> None:
        # 卡片有圆角，矩形面板只盖中间那块，四角留给卡片图透出来
        panel = tk.Frame(self, bg=CARD_BG)
        panel.place(x=CARD_X + CARD_PAD + 20, y=CARD_Y + CARD_PAD + 16,
                    width=CARD_W - 40, height=CARD_H - 30)

        body = tk.Frame(panel, bg=CARD_BG)
        body.pack(fill="both", expand=True, padx=26, pady=(18, 12))

        tk.Label(body, text="欢迎回来", bg=CARD_BG, fg=PALETTE["text"],
                 font=(FONT, 19, "bold"), anchor="w").pack(anchor="w")
        tk.Label(body, text="登录后继续处理今天的食堂事务", bg=CARD_BG,
                 fg=PALETTE["muted"], font=(FONT, 9),
                 anchor="w").pack(anchor="w", pady=(5, 16))

        self._last_user = basis.get_setting(self.ctx.conn, "last_user", "admin")
        self.username = tk.StringVar(value=self._last_user)
        self.password = tk.StringVar()
        self.message = tk.StringVar()

        tk.Label(body, text="登录名", bg=CARD_BG, fg=PALETTE["muted"],
                 font=(FONT, 9), anchor="w").pack(anchor="w", pady=(0, 5))
        self.entry_user = ttk.Entry(body, textvariable=self.username,
                                    style="Login.TEntry")
        self.entry_user.pack(fill="x")

        tk.Label(body, text="密码", bg=CARD_BG, fg=PALETTE["muted"],
                 font=(FONT, 9), anchor="w").pack(anchor="w", pady=(12, 5))
        self.entry_pass = ttk.Entry(body, textvariable=self.password, show="•",
                                    style="Login.TEntry")
        self.entry_pass.pack(fill="x")

        # 固定一行高，出错时下面的按钮不会整体往下跳
        self.error = tk.Label(body, textvariable=self.message, bg=CARD_BG,
                              fg=PALETTE["danger"], font=(FONT, 9),
                              anchor="w", justify="left",
                              wraplength=300, height=1)
        self.error.pack(anchor="w", pady=(6, 0))

        self.login_button = ttk.Button(body, text="登 录",
                                       style="LoginAccent.TButton",
                                       command=self.on_login)
        self.login_button.pack(fill="x", pady=(6, 0))

        tk.Frame(body, bg="#EDE2D2", height=1).pack(fill="x", pady=(16, 10))

        footer = tk.Frame(body, bg=CARD_BG)
        footer.pack(fill="x")
        tk.Label(footer, text="初始账号 admin · 密码 admin123", bg=CARD_BG,
                 fg=PALETTE["muted"], font=(FONT, 9),
                 anchor="w").pack(side="left")
        tk.Button(footer, text="退出", command=self.on_cancel, relief="flat",
                  bg=CARD_BG, fg=PALETTE["accent"], bd=0, cursor="hand2",
                  activebackground=CARD_BG,
                  activeforeground=PALETTE["accent_hover"],
                  font=(FONT, 9)).pack(side="right")


    # ------------------------------------------------------------ 位置
    def _center(self, parent) -> None:
        width, height = WIN_W, WIN_H
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        if screen_h < 760 or screen_w < 1060:      # 小屏缩一档
            width, height = 860, 540
        try:
            parent.update_idletasks()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
        except tk.TclError:
            px = py = pw = ph = 0
        x = max(px + (pw - width) // 2, 0) if pw else max((screen_w - width) // 2, 0)
        y = max(py + (ph - height) // 3, 0) if ph else max((screen_h - height) // 3, 0)
        self.geometry(f"{width}x{height}+{x}+{y}")

    # ---------------------------------------------------------- 动作
    def on_login(self) -> None:
        username = self.username.get().strip()
        password = self.password.get()
        if not username:
            self.message.set("请输入登录名")
            return
        if not password:
            self.message.set("请输入密码")
            return
        try:
            user = auth.authenticate(self.ctx.conn, username, password)
        except Exception as exc:
            self.message.set(str(exc))
            self.password.set("")
            return
        self.user = user
        try:
            with self.ctx.conn:
                basis.set_setting(self.ctx.conn, "last_user", username)
        except Exception:
            pass
        self.destroy()

    def on_cancel(self) -> None:
        self.user = None
        self.destroy()

    def show(self):
        self.wait_window(self)
        return self.user


def ask_login(parent, ctx):
    return LoginDialog(parent, ctx).show()


__all__ = ["LoginDialog", "ask_login"]
