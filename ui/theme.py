"""配色与 ttk 样式：整体视觉的唯一定义处。

一版视觉只管三件事：
  1) 层级清楚 —— 页面底色浅、内容面白、边框极淡，信息靠留白分层，不靠粗线条；
  2) 字要看得清 —— 字号按「磅」给（配合 main.py 的 DPI 感知），正文 11pt、表格 11pt；
  3) 交互有反馈 —— 按钮、快捷标签、表格选中都有 hover / 按下态，点了知道点到了。

配色取自常见后台系统的中性灰蓝底 + 青绿品牌色：灰蓝底显干净，青绿在
「食材 / 新鲜」的语境里比蓝更贴合，也比纯黑侧栏不那么压抑。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

FONT = "Microsoft YaHei UI"
MONO = "Consolas"

SIZE_H1 = 21
SIZE_H2 = 12
SIZE_BODY = 11
SIZE_SMALL = 10
ROW_H = 34

PALETTE = {
    # 底色与面：暖砂白，不是冷灰。食堂是「吃」的场景，全冷色会显得像设备后台
    "bg": "#F5F0E8",
    "surface": "#FFFFFF",
    "surface_alt": "#FAF6EF",
    "line": "#E7DDCE",
    "line_strong": "#D9CFC2",
    # 文字：暖黑，比纯黑柔一点，长时间看不刺眼
    "text": "#221E1A",
    "muted": "#7B7166",
    # 品牌：赤陶橙。餐饮食欲色里最沉稳的一档，不刺眼也不土
    "accent": "#BF5B27",
    "accent_soft": "#E08A50",
    "accent_hover": "#9C4419",
    "accent_tint": "#FBEDE2",
    # 导航：深咖啡，比纯黑暖，和米白底配着像木色门框
    "nav": "#1F1A17",
    "nav_text": "#D9CFC4",
    "nav_muted": "#8C8073",
    "nav_active": "#33271E",
    "nav_hover": "#2A211A",
    # 语义色：绿改橄榄、红改砖红，跟暖底同温
    "ok": "#4F7A28",
    "ok_bg": "#F1F6E7",
    "warn": "#A16207",
    "warn_bg": "#FBF3E2",
    "danger": "#B3372C",
    "danger_bg": "#FBEDEA",
    "info": "#1F6E8C",
    "info_bg": "#EAF4F7",
    "zebra": "#FAF5EC",
    "selected": "#F6DFCE",
    # 平面图 / 图表辅助色（餐线类型）——同样收进暖调
    "sky": "#2C7DA0",
    "amber": "#C98A28",
    "violet": "#7A5AA8",
    "rose": "#B04A5A",
    "green": "#4F7A28",
    "slate": "#7B7166",
}


def apply_styles(root: tk.Misc) -> None:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    # ---------------------------------------------------------- 容器
    style.configure("TFrame", background=PALETTE["bg"])
    style.configure("Surface.TFrame", background=PALETTE["surface"])
    style.configure("Card.TFrame", background=PALETTE["surface"])
    style.configure("Toolbar.TFrame", background=PALETTE["bg"])
    style.configure("Divider.TFrame", background=PALETTE["line"])

    # ---------------------------------------------------------- 文本
    style.configure("TLabel", background=PALETTE["bg"], foreground=PALETTE["text"],
                    font=(FONT, SIZE_BODY))
    style.configure("H1.TLabel", background=PALETTE["bg"], foreground=PALETTE["text"],
                    font=(FONT, SIZE_H1, "bold"))
    style.configure("H2.TLabel", background=PALETTE["bg"], foreground=PALETTE["text"],
                    font=(FONT, SIZE_H2, "bold"))
    style.configure("Muted.TLabel", background=PALETTE["bg"], foreground=PALETTE["muted"],
                    font=(FONT, SIZE_SMALL))
    style.configure("Surface.TLabel", background=PALETTE["surface"],
                    foreground=PALETTE["text"], font=(FONT, SIZE_BODY))
    style.configure("SurfaceH2.TLabel", background=PALETTE["surface"],
                    foreground=PALETTE["text"], font=(FONT, SIZE_H2, "bold"))
    style.configure("SurfaceMuted.TLabel", background=PALETTE["surface"],
                    foreground=PALETTE["muted"], font=(FONT, SIZE_SMALL))
    style.configure("Value.TLabel", background=PALETTE["surface"],
                    foreground=PALETTE["text"], font=(FONT, 24, "bold"))
    # 五张卡并排、又是上万级金额时 26 号字会被卡片边缘切掉半个「元」，
    # 这一档给金额型指标卡用：字小三级，钱数一定装得下。
    style.configure("ValueSm.TLabel", background=PALETTE["surface"],
                    foreground=PALETTE["text"], font=(FONT, 18, "bold"))
    style.configure("Metric.TLabel", background=PALETTE["surface"],
                    foreground=PALETTE["muted"], font=(FONT, SIZE_SMALL))
    style.configure("Ok.TLabel", background=PALETTE["bg"], foreground=PALETTE["ok"],
                    font=(FONT, SIZE_BODY, "bold"))
    style.configure("Warn.TLabel", background=PALETTE["bg"], foreground=PALETTE["warn"],
                    font=(FONT, SIZE_BODY, "bold"))
    style.configure("Danger.TLabel", background=PALETTE["bg"],
                    foreground=PALETTE["danger"], font=(FONT, SIZE_BODY, "bold"))
    style.configure("Big.TLabel", background=PALETTE["surface"], foreground=PALETTE["text"],
                    font=(FONT, 13, "bold"))

    # ---------------------------------------------------------- 按钮
    # 统一走「白底 + 细边 + 悬停浅青」，重按钮用实心青绿；不再用系统默认的立体灰块。
    style.configure("TButton", font=(FONT, SIZE_BODY), padding=(14, 7),
                    background=PALETTE["surface"], foreground=PALETTE["text"],
                    bordercolor=PALETTE["line_strong"], focusthickness=0,
                    relief="flat", borderwidth=1)
    style.map("TButton",
              background=[("pressed", PALETTE["accent_tint"]),
                          ("active", PALETTE["surface_alt"]),
                          ("disabled", PALETTE["surface_alt"])],
              foreground=[("disabled", PALETTE["muted"])],
              bordercolor=[("active", PALETTE["accent_soft"])])
    style.configure("Accent.TButton", font=(FONT, SIZE_BODY, "bold"), padding=(14, 7),
                    background=PALETTE["accent"], foreground="#FFFFFF",
                    bordercolor=PALETTE["accent"], relief="flat", borderwidth=1)
    style.map("Accent.TButton",
              background=[("pressed", PALETTE["accent_hover"]),
                          ("active", PALETTE["accent_soft"])],
              bordercolor=[("active", PALETTE["accent_soft"])])
    # 工具栏专用：更紧凑，宽窗口下 12 个按钮仍能放下
    style.configure("Bar.TButton", font=(FONT, SIZE_BODY), padding=(11, 6),
                    background=PALETTE["surface"], foreground=PALETTE["text"],
                    bordercolor=PALETTE["line_strong"], relief="flat", borderwidth=1)
    style.map("Bar.TButton",
              background=[("pressed", PALETTE["accent_tint"]),
                          ("active", PALETTE["surface_alt"])],
              bordercolor=[("active", PALETTE["accent_soft"])])
    style.configure("BarAccent.TButton", font=(FONT, SIZE_BODY, "bold"),
                    padding=(11, 6), background=PALETTE["accent"],
                    foreground="#FFFFFF", bordercolor=PALETTE["accent"],
                    relief="flat", borderwidth=1)
    style.map("BarAccent.TButton",
              background=[("pressed", PALETTE["accent_hover"]),
                          ("active", PALETTE["accent_soft"])])
    style.configure("Small.TButton", font=(FONT, SIZE_SMALL), padding=(10, 4),
                    background=PALETTE["surface"], foreground=PALETTE["text"],
                    bordercolor=PALETTE["line_strong"], relief="flat", borderwidth=1)
    style.map("Small.TButton",
              background=[("pressed", PALETTE["accent_tint"]),
                          ("active", PALETTE["surface_alt"])])

    # 登录页专用：输入框更高更宽，按钮占满一行 —— 登录只有一个动作，
    # 用不着和其它页一样的小按钮
    style.configure("Login.TEntry", font=(FONT, 12), padding=(12, 11),
                    fieldbackground=PALETTE["surface"],
                    bordercolor=PALETTE["line_strong"],
                    lightcolor=PALETTE["line_strong"],
                    darkcolor=PALETTE["line_strong"],
                    insertcolor=PALETTE["text"], relief="flat")
    style.map("Login.TEntry",
              bordercolor=[("focus", PALETTE["accent"])],
              lightcolor=[("focus", PALETTE["accent"])],
              darkcolor=[("focus", PALETTE["accent"])])
    style.configure("LoginAccent.TButton", font=(FONT, 12, "bold"),
                    padding=(0, 13), background=PALETTE["accent"],
                    foreground="#FFFFFF", bordercolor=PALETTE["accent"],
                    relief="flat", borderwidth=0)
    style.map("LoginAccent.TButton",
              background=[("pressed", PALETTE["accent_hover"]),
                          ("active", PALETTE["accent_soft"])],
              bordercolor=[("active", PALETTE["accent_soft"])])

    # 快捷筛选标签（分类 / 状态）：选中实心青绿，未选中白底细边
    style.configure("Chip.TButton", font=(FONT, SIZE_SMALL), padding=(13, 5),
                    background=PALETTE["surface"], foreground=PALETTE["text"],
                    relief="flat", borderwidth=1,
                    bordercolor=PALETTE["line_strong"])
    style.map("Chip.TButton",
              background=[("active", PALETTE["accent_tint"])],
              foreground=[("active", PALETTE["accent"])],
              bordercolor=[("active", PALETTE["accent_soft"])])
    style.configure("ChipOn.TButton", font=(FONT, SIZE_SMALL, "bold"),
                    padding=(13, 5), background=PALETTE["accent"],
                    foreground="#FFFFFF", relief="flat", borderwidth=1,
                    bordercolor=PALETTE["accent"])
    style.map("ChipOn.TButton",
              background=[("active", PALETTE["accent_soft"])])

    # ---------------------------------------------------------- 表格
    style.configure("Treeview", font=(FONT, SIZE_BODY), rowheight=ROW_H,
                    fieldbackground=PALETTE["surface"], background=PALETTE["surface"],
                    foreground=PALETTE["text"], borderwidth=0)
    style.configure("Treeview.Heading", font=(FONT, SIZE_BODY, "bold"),
                    background=PALETTE["surface_alt"], foreground=PALETTE["muted"],
                    padding=(10, 9), relief="flat", borderwidth=0,
                    bordercolor=PALETTE["line"])
    style.map("Treeview.Heading", background=[("active", "#F4EEE6")])
    style.map("Treeview",
              background=[("selected", PALETTE["selected"])],
              foreground=[("selected", PALETTE["accent_hover"])])

    # ---------------------------------------------------------- 页签
    style.configure("TNotebook", background=PALETTE["bg"], borderwidth=0,
                    tabmargins=(0, 6, 0, 0))
    style.configure("TNotebook.Tab", font=(FONT, SIZE_BODY), padding=(18, 8),
                    background=PALETTE["bg"], foreground=PALETTE["muted"],
                    borderwidth=0)
    style.map("TNotebook.Tab",
              background=[("selected", PALETTE["surface"])],
              foreground=[("selected", PALETTE["accent"])],
              expand=[("selected", (0, 0, 0, 0))])

    # ---------------------------------------------------------- 输入
    style.configure("TEntry", font=(FONT, SIZE_BODY), padding=6,
                    fieldbackground=PALETTE["surface"],
                    bordercolor=PALETTE["line_strong"], insertcolor=PALETTE["text"])
    style.map("TEntry", bordercolor=[("focus", PALETTE["accent_soft"])])
    style.configure("TCombobox", font=(FONT, SIZE_BODY), padding=5,
                    fieldbackground=PALETTE["surface"],
                    bordercolor=PALETTE["line_strong"], arrowcolor=PALETTE["muted"])
    style.map("TCombobox", bordercolor=[("focus", PALETTE["accent_soft"])])
    style.configure("TLabelframe", background=PALETTE["bg"], borderwidth=1,
                    relief="solid", bordercolor=PALETTE["line"])
    style.configure("TLabelframe.Label", background=PALETTE["bg"],
                    foreground=PALETTE["accent"], font=(FONT, SIZE_BODY, "bold"))
    style.configure("TSeparator", background=PALETTE["line"])
    style.configure("TCheckbutton", background=PALETTE["surface"],
                    foreground=PALETTE["text"], font=(FONT, SIZE_BODY))
    style.configure("TRadiobutton", background=PALETTE["bg"],
                    foreground=PALETTE["text"], font=(FONT, SIZE_BODY))
    style.configure("Horizontal.TProgressbar", background=PALETTE["accent_soft"],
                    troughcolor=PALETTE["line"], borderwidth=0)
    # 滚动条收细，避免一屏出现两根粗灰条
    for orient in ("Vertical", "Horizontal"):
        style.configure(f"{orient}.TScrollbar", background=PALETTE["line_strong"],
                        troughcolor=PALETTE["bg"], borderwidth=0,
                        arrowcolor=PALETTE["muted"], arrowsize=12)


def enable_dpi_awareness() -> None:
    """在创建 Tk() 之前调用：让 Windows 按真实 DPI 渲染，文字不再被拉伸模糊。"""
    try:
        import ctypes
        try:                     # Windows 8.1+：按显示器感知
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass
