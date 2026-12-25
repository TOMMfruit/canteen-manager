"""食堂布局：二维平面图 —— 窗口、后厨、就餐区与员工当班位置。

这张图回答三个问题：
  1) 窗口在哪、卖什么（自由选餐 / 套餐 / 面档 / 小吃 / 汤粥 / 清真 / 教师 / 打包）；
  2) 后厨各功能间怎么串（粗加工 → 切配 → 烹饪 → 面点 → 备餐 → 洗消）；
  3) 人站在哪 —— 每名员工的工位直接画在图上，缺人的窗口标红。

坐标写在 core/services/layout_plan.py，这里只负责画和点。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, ttk

from core.data import hr as hr_data
from core.services import layout as layout_service
from core.services.layout_plan import (H, LANES, LINE_TYPES, TABLES, W, WALL_Y,
                                       WINDOWS, WIN_FACE_UP, WIN_H, WIN_ROW_Y,
                                       ZONES, seats_total)
from ui.dialogs.form import CHOICE, ENTITY, TEXT, ask_form
from ui.theme import FONT, PALETTE
from ui.widgets import FlowBar, button, divider, page_header

# (显示名, 菜单餐次键, 起, 止)
MEALS = (("早市", "breakfast", "06:00", "10:00"),
         ("午市", "lunch", "10:00", "14:00"),
         ("晚市", "dinner", "16:00", "20:00"))

# 区域配色：(底色, 边框, 文字)
ZONE_STYLE = {
    "kitchen": ("#FFF7ED", "#FDBA74", "#9A3412"),
    "store":   ("#FAF0E6", "#D9AE8A", "#6B3F22"),
    "support": ("#FAF6EF", "#DFD3C2", "#5E5346"),
    "dining":  ("#F3F7EA", "#A9C46B", "#4A6329"),
    "service": ("#F5EFF3", "#C9B8D6", "#4E3557"),
}
ZONE_KIND_NAME = {"kitchen": "后厨", "store": "库房", "support": "辅助",
                  "dining": "就餐区", "service": "通道"}
DETAIL_H = 116
MIN_SCALE = 0.52        # 平面图最小缩放：再小窗口名就糊了，改用滚动


class LayoutPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(22, 16, 22, 12))
        self.ctx = ctx
        self.stats: dict = {}
        self.sel: tuple[str, str] = ("window", "W01")
        self.meal = MEALS[1]                     # 默认午市
        self._s = 1.0
        self._ox = self._oy = 0.0
        self._font_cache: dict[tuple[int, bool], tkfont.Font] = {}
        self._draw_job = None

        head = page_header(self, "食堂布局",
                           "售卖窗口、后厨动线与就餐区的一张总图：谁在哪个窗口、哪个窗口还缺人")
        self.stamp = tk.Label(head, text="", bg=PALETTE["bg"], fg=PALETTE["muted"],
                              font=(FONT, 9))
        self.stamp.place(relx=1.0, y=0, anchor="ne")

        # ---------------- 工具条 ----------------
        # 不用等宽网格：chip 和按钮宽度差一倍，等宽会把最后一个按钮挤到第二行
        bar = FlowBar(self, uniform=False)
        bar.pack(fill="x", pady=(12, 8))
        self.meal_buttons: dict[str, ttk.Button] = {}
        for label, _key, _a, _b in MEALS:
            btn = ttk.Button(bar, text=label, style="Chip.TButton",
                             command=lambda m=label: self._set_meal(m))
            bar.add(btn)
            self.meal_buttons[label] = btn
        divider(bar)
        button(bar, "安排人员", self.on_assign_current, accent=True)
        button(bar, "修改窗口", self.on_edit_current)
        button(bar, "刷新", self.refresh)
        self._set_meal(self.meal[0], redraw=False)

        # ---------------- 指标条 ----------------
        self.stat_bar = ttk.Frame(self)
        self.stat_bar.pack(fill="x", pady=(0, 10))
        self.stat_values: dict[str, tk.Label] = {}
        for index, (key, label) in enumerate((("windows", "启用窗口"),
                                              ("lines", "餐线类型"),
                                              ("people", "在岗人员"),
                                              ("seats", "就餐座位"),
                                              ("empty", "缺人窗口"))):
            card = tk.Frame(self.stat_bar, bg=PALETTE["line"])
            card.grid(row=0, column=index, sticky="ew", padx=(0, 8))
            self.stat_bar.columnconfigure(index, weight=1, uniform="stat")
            inner = tk.Frame(card, bg=PALETTE["surface"])
            inner.pack(fill="both", expand=True, padx=1, pady=1)
            value = tk.Label(inner, text="—", bg=PALETTE["surface"],
                             fg=PALETTE["text"], font=(FONT, 16, "bold"))
            value.pack(side="left", padx=(14, 6), pady=5)
            tk.Label(inner, text=label, bg=PALETTE["surface"],
                     fg=PALETTE["muted"], font=(FONT, 9)).pack(side="left")
            self.stat_values[key] = value

        # ---------------- 详情条（先占底部，平面图才能吃满剩余高度） ----------------
        shell = tk.Frame(self, bg=PALETTE["line"])
        shell.pack(side="bottom", fill="x", pady=(10, 0))
        self.detail = tk.Frame(shell, bg=PALETTE["surface"], height=DETAIL_H)
        self.detail.pack(fill="both", expand=True, padx=1, pady=1)
        self.detail.pack_propagate(False)

        # ---------------- 平面图 ----------------
        holder = tk.Frame(self, bg=PALETTE["line"])
        holder.pack(fill="both", expand=True)
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(holder, bg="#FDFBF7", highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        # 窗口太矮时平面图按「最小可读缩放」画，超出部分靠滚动看（跟看地图一样）
        self.vsb = ttk.Scrollbar(holder, orient="vertical", command=self.canvas.yview)
        self.hsb = ttk.Scrollbar(holder, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vsb.set, xscrollcommand=self.hsb.set)
        self.canvas.bind("<Configure>", lambda _e: self._schedule_draw())
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<MouseWheel>", self._on_wheel)

        ttk.Label(self, text="上排＝主副食线（自由选餐 / 套餐），下排＝特色线（面档 / 小吃 / "
                             "汤粥 / 清真 / 教师 / 打包）　·　标红＝该窗口还没排人",
                  style="Muted.TLabel").pack(side="bottom", anchor="w", pady=(6, 0))

    # ------------------------------------------------------------ 数据
    def refresh(self) -> None:
        import datetime
        self.stamp.configure(text="更新于 " + datetime.datetime.now().strftime("%H:%M:%S"))
        self.stats = layout_service.overview(self.ctx.conn)
        self._update_stats()
        self._draw()
        self._render_detail()

    def _update_stats(self) -> None:
        self.stat_values["windows"].configure(
            text=str(len(self.stats["active_windows"])))
        self.stat_values["lines"].configure(text=str(len(self.stats["types"])))
        self.stat_values["people"].configure(
            text=f"{self.stats['on_duty']}/{self.stats['active_staff']}")
        self.stat_values["seats"].configure(text=str(seats_total()))
        empty = len(self.stats["empty"])
        self.stat_values["empty"].configure(
            text=str(empty), fg=PALETTE["danger"] if empty else PALETTE["text"])

    def _set_meal(self, label: str, redraw: bool = True) -> None:
        self.meal = next(m for m in MEALS if m[0] == label)
        for name, btn in self.meal_buttons.items():
            btn.configure(style="ChipOn.TButton" if name == label else "Chip.TButton")
        if redraw:
            self._draw()
            self._render_detail()

    def _is_open(self, window: dict) -> bool:
        """窗口营业时段与当前所选市别是否重叠。没填时段视为全天开。"""
        start, end = window.get("open_from") or "", window.get("open_to") or ""
        if not start or not end:
            return True
        _label, _key, meal_from, meal_to = self.meal
        return start < meal_to and end > meal_from

    def _window_by_code(self) -> dict[str, dict]:
        return {str(w["code"]): w for w in self.stats.get("windows", [])}

    # ------------------------------------------------------------ 绘制
    def _schedule_draw(self) -> None:
        if self._draw_job is not None:
            try:
                self.after_cancel(self._draw_job)
            except Exception:
                pass
        self._draw_job = self.after(80, self._draw)

    def _draw(self) -> None:
        self._draw_job = None
        canvas = self.canvas
        canvas.delete("all")
        width = canvas.winfo_width() or 960
        height = canvas.winfo_height() or 420
        fit = min((width - 12) / W, (height - 12) / H)
        # 再小就一个字都看不清了，宁可让图纸溢出、用滚动条拖
        self._s = max(MIN_SCALE, fit)
        content_w, content_h = W * self._s, H * self._s
        self._ox = (width - content_w) / 2 if content_w <= width else 0
        self._oy = (height - content_h) / 2 if content_h <= height else 0
        canvas.configure(scrollregion=(0, 0, max(width, content_w),
                                       max(height, content_h)))
        self._sync_scrollbars(width, height, content_w, content_h)

        # 地面
        self._round(0, 0, W, H, 10, fill="#FDFEFF", outline="#E4D9C9", width=2,
                    tags=("floor",))
        # 后厨与售卖线之间的隔墙
        self._rect(20, WALL_Y, W - 20, WALL_Y + 4, fill="#EDE4D7", outline="")
        self._draw_lanes()

        by_post = self.stats.get("by_post", {})
        for code, name, x, y, w, h, kind, hint in ZONES:
            self._draw_zone(code, name, x, y, w, h, kind, hint,
                            by_post.get(code, []))

        self._draw_windows()
        # 出入口动线
        for x in (704, 884):
            self.canvas.create_text(self._X(x), self._Y(482), text="→",
                                    font=(FONT, self._font(12), "bold"),
                                    fill="#A98FBB")

    def _sync_scrollbars(self, width: float, height: float,
                         content_w: float, content_h: float) -> None:
        if content_h > height + 1 and not self.vsb.winfo_ismapped():
            self.vsb.grid(row=0, column=1, sticky="ns")
        elif content_h <= height + 1 and self.vsb.winfo_ismapped():
            self.vsb.grid_remove()
        if content_w > width + 1 and not self.hsb.winfo_ismapped():
            self.hsb.grid(row=1, column=0, sticky="ew")
        elif content_w <= width + 1 and self.hsb.winfo_ismapped():
            self.hsb.grid_remove()

    def _on_wheel(self, event):
        """滚轮：能上下滚就滚图，按住 Shift 横向滚。"""
        if self.canvas.bbox("all") is None:
            return None
        shift = bool(getattr(event, "state", 0) & 0x0001)
        if shift:
            self.canvas.xview_scroll(int(-event.delta / 120) * 2, "units")
        elif self.vsb.winfo_ismapped():
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    def _draw_lanes(self) -> None:
        """取餐通道画成浅色带 + 虚线中线 + 方向箭头：过道是要看得见的那种。"""
        for name, x, y, w, h, arrow, count in LANES:
            mid = y + h / 2
            self._rect(x, y, x + w, y + h, fill="#F4EDE3", outline="")
            self.canvas.create_line(self._X(x), self._Y(y + 0.5),
                                    self._X(x + w), self._Y(y + 0.5),
                                    fill="#E7DCCD")
            self.canvas.create_line(self._X(x), self._Y(y + h - 0.5),
                                    self._X(x + w), self._Y(y + h - 0.5),
                                    fill="#E7DCCD")
            shown, size = self._fit(name, 190, 7)
            self.canvas.create_text(self._X(x + 12), self._Y(mid), anchor="w",
                                    text=shown, font=(FONT, self._font(size)),
                                    fill="#8A7B65")
            # 中线从文字右侧才开始，别让虚线穿过标题
            self.canvas.create_line(self._X(x + 215), self._Y(mid),
                                    self._X(x + w - 14), self._Y(mid),
                                    fill="#D6C8B6", dash=(6, 6), width=1)
            span = (w - 250) / max(1, count)
            for index in range(count):
                ax = x + 232 + index * span
                if ax > x + w - 20:
                    break
                self.canvas.create_text(self._X(ax), self._Y(mid), text=arrow,
                                        font=(FONT, self._font(8)), fill="#A99A82")

    def _draw_windows(self) -> None:
        windows = self._window_by_code()
        for code, name, kind, x, y, w, note, _am in WINDOWS:
            window = windows.get(code)
            if window is None:
                continue
            label, color = LINE_TYPES.get(kind, ("窗口", PALETTE["slate"]))
            opened = self._is_open(window) and int(window.get("is_active", 1))
            selected = self.sel == ("window", code)
            tags = (f"win:{code}",)

            self._round(x, y, x + w, y + WIN_H, 7,
                        fill=PALETTE["surface"] if opened else "#F7F2EA",
                        outline=PALETTE["accent"] if selected else "#E4D9C9",
                        width=2.6 if selected else 1, tags=tags)
            # 左侧餐线色条：一眼分出自由选餐/套餐/面档
            self._round(x, y, x + 6, y + WIN_H, 5,
                        fill=color if opened else "#D3C6B3", outline="", tags=tags)
            # 取餐面朝通道那侧压一条深色台面：学生从哪边伸手一目了然
            face_y = y if y >= WIN_ROW_Y[1] else y + WIN_H - 3
            self._rect(x + 10, face_y, x + w - 10, face_y + 3,
                       fill=color if opened else "#D3C6B3", outline="", tags=tags)

            ink = PALETTE["text"] if opened else "#A2947E"
            # 卡片只有两行：窗口名（粗）+ 当班人。名字先按剩余宽度缩字号，
            # 还放不下就截断——否则会压到右上角的编号上。
            code_w = self._measure(code, 6) / max(self._s, 0.01) + 10
            full = str(window["name"])
            if len(full) > 8:
                full = full[:8] + "…"
            shown, size = self._fit(full, w - 20 - code_w, 9, True)
            name_row = y + WIN_H * 0.33
            self.canvas.create_text(self._X(x + 12), self._Y(name_row), anchor="w",
                                    text=shown,
                                    font=(FONT, self._font(size), "bold"),
                                    fill=ink, tags=tags)
            self.canvas.create_text(self._X(x + w - 8), self._Y(name_row - 2),
                                    anchor="e", text=code,
                                    font=(FONT, self._font(6)),
                                    fill="#B5A791", tags=tags)

            staff = window.get("staff") or []
            pill_y = y + WIN_H - 19
            pill_w = w - 20
            if not opened:
                shown, size = self._fit("未开餐", pill_w, 7)
                self.canvas.create_text(self._X(x + 14), self._Y(pill_y + 7),
                                        anchor="w", text=shown,
                                        font=(FONT, self._font(size)),
                                        fill="#A2947E", tags=tags)
            elif staff:
                names = "、".join(str(p["employee_name"]) for p in staff[:3])
                if len(staff) > 3:
                    names += f" +{len(staff) - 3}"
                self._round(x + 10, pill_y, x + w - 8, pill_y + 15, 6,
                            fill=PALETTE["accent_tint"], outline="", tags=tags)
                shown, size = self._fit(names, pill_w, 7, True)
                self.canvas.create_text(self._X(x + 16), self._Y(pill_y + 7),
                                        anchor="w", text=shown,
                                        font=(FONT, self._font(size), "bold"),
                                        fill=PALETTE["accent"], tags=tags)
            else:
                self._round(x + 10, pill_y, x + w - 8, pill_y + 15, 6,
                            fill=PALETTE["danger_bg"], outline="", tags=tags)
                shown, size = self._fit("缺人", pill_w - 4, 7, True)
                self.canvas.create_text(self._X(x + 16), self._Y(pill_y + 7),
                                        anchor="w", text=shown,
                                        font=(FONT, self._font(size), "bold"),
                                        fill=PALETTE["danger"], tags=tags)

    def _draw_zone(self, code: str, name: str, x: float, y: float, w: float,
                   h: float, kind: str, hint: str, staff: list) -> None:
        fill, border, ink = ZONE_STYLE[kind]
        selected = self.sel == ("zone", code)
        tags = (f"zone:{code}",)
        self._round(x, y, x + w, y + h, 8, fill=fill,
                    outline=PALETTE["accent"] if selected else border,
                    width=2.6 if selected else 1, tags=tags)
        # 区域名：按宽度收缩，别顶到右上角的说明文字上
        name_shown, name_size = self._fit(name, w - 20, 9, True)
        self.canvas.create_text(self._X(x + 9), self._Y(y + 8), anchor="nw",
                                text=name_shown,
                                font=(FONT, self._font(name_size), "bold"),
                                fill=ink, tags=tags)
        # 区域里的说明文字一律不上图：房间本来就只有 80 单位高，
        # 挤下「标题 + 说明 + 员工名牌」三行必然互相压住。
        # 想看去点它，底部详情条里有完整说明。
        if kind == "dining":
            self._draw_tables(code)

        if not staff:
            return
        shown = staff[:3] if h >= 70 else staff[:2]
        chip_h = 17
        # 名牌紧跟房间名往下排，别贴着底边——中间那片空白会显得房间是空的
        start = y + 25
        for index, person in enumerate(shown):
            cy = start + index * chip_h
            name_text, size = self._fit(str(person["employee_name"]), w - 40, 8)
            chip_w = min(w - 16, 26 + self._measure(name_text, size) / max(self._s, 0.01))
            self._round(x + 8, cy, x + 8 + chip_w, cy + chip_h - 2, 5,
                        fill="#FFFFFF", outline="#E4D9C9", tags=tags)
            self.canvas.create_oval(self._X(x + 12), self._Y(cy + 3.4),
                                    self._X(x + 18), self._Y(cy + 9.4),
                                    fill=PALETTE["accent_soft"], outline="", tags=tags)
            self.canvas.create_text(self._X(x + 23), self._Y(cy + (chip_h - 2) / 2),
                                    anchor="w", text=name_text,
                                    font=(FONT, self._font(size)),
                                    fill=PALETTE["text"], tags=tags)
        if len(staff) > 2:
            self.canvas.create_text(self._X(x + w - 12), self._Y(y + h - 8),
                                    anchor="se", text=f"+{len(staff) - 2}",
                                    font=(FONT, self._font(7)), fill=PALETTE["muted"],
                                    tags=tags)

    def _draw_tables(self, zone: str) -> None:
        for table_zone, x, y, seats in TABLES:
            if table_zone != zone:
                continue
            self._round(x, y, x + 24, y + 13, 4, fill="#EDF2E0", outline="#A9C46B")
            spots = [(5, -4), (15, -4), (5, 14), (15, 14)]
            if seats >= 6:
                spots += [(-4, 4), (25, 4)]
            for cx, cy in spots:
                self.canvas.create_oval(self._X(x + cx), self._Y(y + cy),
                                        self._X(x + cx + 6), self._Y(y + cy + 4),
                                        fill="#CBDDA0", outline="")

    # ------------------------------------------------------------ 绘图小工具
    def _font(self, unit: int) -> int:
        """把「逻辑字号」按缩放折成像素字号，图缩小了字也不至于糊成一团。"""
        return max(6, int(unit * self._s + 0.5))

    def _measure(self, text: str, unit: int, bold: bool = False) -> int:
        """量这段文字在画布上实际占多少像素（中文按字号算不准，必须实测）。"""
        key = (unit, bold)
        font = self._font_cache.get(key)
        if font is None:
            font = tkfont.Font(family=FONT, size=self._font(unit),
                               weight="bold" if bold else "normal")
            self._font_cache[key] = font
        return font.measure(text)

    def _fit(self, text: str, max_units: float, unit: int,
             bold: bool = False) -> tuple[str, int]:
        """把文字塞进 max_units 个逻辑单位里：先降到小字号，再不行就截断加省略号。

        不这么做，窗口名就会压到右上角的编号上、「缺人·待排班」也会溢出到隔壁卡片。
        """
        budget = max(8.0, max_units * self._s)
        for size in range(int(unit), 5, -1):
            if self._measure(text, size, bold) <= budget:
                return text, size
        size = 6
        cut = text
        while cut and self._measure(cut + "…", size, bold) > budget:
            cut = cut[:-1]
        return (cut + "…" if cut else ""), size

    def _X(self, x: float) -> float:
        return self._ox + x * self._s

    def _Y(self, y: float) -> float:
        return self._oy + y * self._s

    def _rect(self, x1, y1, x2, y2, fill="", outline="", width=1, tags=()) -> None:
        self.canvas.create_rectangle(self._X(x1), self._Y(y1), self._X(x2),
                                     self._Y(y2), fill=fill, outline=outline,
                                     width=width, tags=tags)

    def _round(self, x1, y1, x2, y2, radius: float, fill="", outline="",
               width=1, tags=()) -> None:
        """圆角矩形：用外扩的平滑多边形近似，tk 没有现成的圆角。"""
        x1, y1, x2, y2 = self._X(x1), self._Y(y1), self._X(x2), self._Y(y2)
        r = max(2, radius * self._s)
        points = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        self.canvas.create_polygon(points, smooth=True, splinesteps=6,
                                   fill=fill, outline=outline, width=width,
                                   tags=tags)

    # ------------------------------------------------------------ 交互
    def _hit(self, event) -> tuple[str, str] | None:
        # 图纸可能被滚动过：先用 canvasx/canvasy 换成画布坐标，否则点不准
        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)
        items = self.canvas.find_overlapping(x - 1, y - 1, x + 1, y + 1)
        for item in reversed(items):
            for tag in self.canvas.gettags(item):
                if tag.startswith("win:"):
                    return ("window", tag[4:])
                if tag.startswith("zone:"):
                    return ("zone", tag[5:])
        return None

    def _on_click(self, event) -> None:
        hit = self._hit(event)
        if hit is None:
            return
        self.sel = hit
        self._draw()
        self._render_detail()

    def _on_motion(self, event) -> None:
        cursor = "hand2" if self._hit(event) else ""
        if self.canvas.cget("cursor") != cursor:
            self.canvas.configure(cursor=cursor)

    # ------------------------------------------------------------ 底部详情
    def _render_detail(self) -> None:
        for child in self.detail.winfo_children():
            child.destroy()
        kind, code = self.sel
        body = tk.Frame(self.detail, bg=PALETTE["surface"])
        body.pack(fill="both", expand=True, padx=18, pady=12)

        left = tk.Frame(body, bg=PALETTE["surface"], width=300)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        right = tk.Frame(body, bg=PALETTE["surface"])
        right.pack(side="left", fill="both", expand=True, padx=(16, 0))

        if kind == "window":
            window = self._window_by_code().get(code)
            if window is None:
                return
            label, color = LINE_TYPES.get(str(window["line_type"]),
                                          ("窗口", PALETTE["slate"]))
            head = tk.Frame(left, bg=PALETTE["surface"])
            head.pack(anchor="w")
            tk.Label(head, text=str(window["name"]), bg=PALETTE["surface"],
                     fg=PALETTE["text"], font=(FONT, 14, "bold")).pack(side="left")
            tk.Label(head, text=f" {label} ", bg=color, fg="#FFFFFF",
                     font=(FONT, 8, "bold"), padx=4, pady=2).pack(
                side="left", padx=(8, 0))
            meta = (f"{code}　·　{window['open_from'] or '—'} - "
                    f"{window['open_to'] or '—'}　·　"
                    f"{'营业中' if self._is_open(window) else '当前市别未开'}")
            tk.Label(left, text=meta, bg=PALETTE["surface"], fg=PALETTE["muted"],
                     font=(FONT, 9), anchor="w").pack(anchor="w", pady=(5, 0))
            # 早市卖的东西跟午晚市不是一回事：早上是粥点、包子、豆浆，
            # 不能拿"例汤 · 米饭"去描述早餐窗口
            am_note = next((row[7] for row in WINDOWS if row[0] == code), "")
            note_text = str(window.get("note") or "")
            if self.meal[0] == "早市" and am_note:
                note_text = f"早市供应：{am_note}"
            if note_text:
                tk.Label(left, text=note_text, bg=PALETTE["surface"],
                         fg=PALETTE["text"], font=(FONT, 10), anchor="w",
                         justify="left", wraplength=285).pack(anchor="w", pady=(5, 0))
            staff = window.get("staff") or []
            staff_title = "当班人员"
        else:
            zone = next((z for z in ZONES if z[0] == code), None)
            if zone is None:
                return
            _c, name, _x, _y, _w, _h, kind_name, hint = zone
            head = tk.Frame(left, bg=PALETTE["surface"])
            head.pack(anchor="w")
            tk.Label(head, text=name, bg=PALETTE["surface"], fg=PALETTE["text"],
                     font=(FONT, 14, "bold")).pack(side="left")
            tk.Label(head, text=f" {ZONE_KIND_NAME.get(kind_name, '区域')} ",
                     bg=PALETTE["accent_tint"], fg=PALETTE["accent"],
                     font=(FONT, 8, "bold"), padx=4, pady=2).pack(
                side="left", padx=(8, 0))
            tk.Label(left, text=f"{code}　·　{hint}", bg=PALETTE["surface"],
                     fg=PALETTE["muted"], font=(FONT, 9), anchor="w").pack(
                anchor="w", pady=(5, 0))
            staff = self.stats.get("by_post", {}).get(code, [])
            staff_title = "当班人员"

        # 右侧：人员卡片横排 + 操作按钮
        top = tk.Frame(right, bg=PALETTE["surface"])
        top.pack(fill="x")
        tk.Label(top, text=staff_title, bg=PALETTE["surface"], fg=PALETTE["text"],
                 font=(FONT, 10, "bold")).pack(side="left")
        tk.Label(top, text=str(len(staff)), bg=PALETTE["surface"],
                 fg=PALETTE["muted"], font=(FONT, 9)).pack(side="left", padx=(6, 0))

        acts = tk.Frame(top, bg=PALETTE["surface"])
        acts.pack(side="right")
        ttk.Button(acts, text="+ 安排人员", style="Accent.TButton",
                   command=lambda c=code: self.on_assign(c)).pack(side="right")
        if kind == "window":
            ttk.Button(acts, text="修改窗口", style="TButton",
                       command=self.on_edit_current).pack(side="right", padx=(0, 8))

        chips = tk.Frame(right, bg=PALETTE["surface"])
        chips.pack(fill="x", pady=(8, 0))
        if not staff:
            tk.Label(chips, text="这个位置还没排人 —— 点右上「安排人员」补上",
                     bg=PALETTE["danger_bg"], fg=PALETTE["danger"],
                     font=(FONT, 9, "bold"), padx=10, pady=7).pack(side="left")
        for person in staff[:6]:
            self._staff_chip(chips, code, person)
        if len(staff) > 6:
            tk.Label(chips, text=f"+{len(staff) - 6}", bg=PALETTE["surface"],
                     fg=PALETTE["muted"], font=(FONT, 9)).pack(side="left", padx=(6, 0))

    def _staff_chip(self, parent, code: str, person: dict) -> None:
        card = tk.Frame(parent, bg=PALETTE["surface_alt"], padx=10, pady=6)
        card.pack(side="left", padx=(0, 8))
        line = tk.Frame(card, bg=PALETTE["surface_alt"])
        line.pack(fill="x")
        tk.Label(line, text=str(person["employee_name"]), bg=PALETTE["surface_alt"],
                 fg=PALETTE["text"], font=(FONT, 10, "bold")).pack(side="left")
        sub = f"{person.get('position') or '—'} · {person.get('shift') or '全部'}"
        tk.Label(line, text=sub, bg=PALETTE["surface_alt"], fg=PALETTE["muted"],
                 font=(FONT, 8)).pack(side="left", padx=(8, 10))
        remove = tk.Label(line, text="撤下", bg=PALETTE["surface_alt"],
                          fg=PALETTE["danger"], font=(FONT, 8, "underline"),
                          cursor="hand2")
        remove.pack(side="left")
        remove.bind("<Button-1>", lambda _e, e=int(person["employee_id"]),
                    c=code: self.on_remove(e, c))

    # ------------------------------------------------------------ 动作
    def on_assign_current(self) -> None:
        self.on_assign(self.sel[1])

    def on_assign(self, code: str) -> None:
        options = layout_service.post_options(self.ctx.conn)
        people = hr_data.employee_options(self.ctx.conn)
        if not code:
            return
        ask_form(
            self, "安排人员",
            [dict(key="post", label="工位", kind=CHOICE,
                  options=[label for _c, label in options], required=True,
                  default=dict(options).get(code, code)),
             dict(key="employee", label="员工", kind=ENTITY, options=people,
                  required=True),
             dict(key="shift", label="班次", kind=CHOICE,
                  options=["全部", "早班", "中班", "晚班"], default="全部")],
            initial={"post": dict(options).get(code, code)},
            subtitle=f"把员工排到「{layout_service.post_label(self.ctx.conn, code)}」，"
                     "一人可兼多岗",
            submit=lambda values: self._submit_assign(values, code),
            width=470,
        )
        self.refresh()

    def _submit_assign(self, values: dict, code: str) -> None:
        label_to_code = {label: c for c, label in
                         layout_service.post_options(self.ctx.conn)}
        target = label_to_code.get(str(values.get("post")), code)
        employee = values.get("employee")
        if not employee:
            raise ValueError("请选择员工")
        layout_service.assign(self.ctx.conn, int(employee), target,
                              str(values.get("shift") or "全部"),
                              self._operator())

    def on_remove(self, employee_id: int, code: str) -> None:
        try:
            layout_service.unassign(self.ctx.conn, employee_id, code,
                                    self._operator())
        except Exception as exc:
            messagebox.showerror("撤下失败", str(exc), parent=self)
            return
        self.refresh()

    def on_edit_current(self) -> None:
        if self.sel[0] != "window":
            messagebox.showinfo("请先选窗口", "先在平面图上点一个售卖窗口，再改它的档案。",
                                parent=self)
            return
        code = self.sel[1]
        window = self._window_by_code().get(code)
        if window is None:
            return
        options = [(key, val[0]) for key, val in LINE_TYPES.items()]
        # ENTITY 字段的初值要传 id（这里是类型 key），传成显示名会回显成空白
        current = str(window["line_type"])
        ask_form(
            self, f"修改窗口 {code}",
            [dict(key="name", label="窗口名称", kind=TEXT, required=True,
                  default=str(window["name"])),
             dict(key="line_type", label="餐线类型", kind=ENTITY, options=options,
                  required=True),
             dict(key="open_from", label="开餐时间", kind=TEXT,
                  default=str(window["open_from"]), hint="HH:MM，例如 10:30"),
             dict(key="open_to", label="收餐时间", kind=TEXT,
                  default=str(window["open_to"]), hint="HH:MM，例如 19:00"),
             dict(key="is_active", label="状态", kind=CHOICE,
                  options=["启用", "停用"],
                  default="启用" if int(window["is_active"]) else "停用"),
             dict(key="note", label="供应说明", kind=TEXT,
                  default=str(window["note"]))],
            initial={"line_type": current},
            subtitle="餐线类型决定图上色条：自由选餐 / 套餐 / 面档 / 小吃 / "
                     "汤粥 / 清真 / 教师 / 打包",
            submit=lambda values: self._submit_window(code, values, options),
            width=470,
        )
        self.refresh()

    def _submit_window(self, code: str, values: dict, options) -> None:
        label_to_key = {label: key for key, label in options}
        layout_service.save_window(self.ctx.conn, code, {
            "name": values.get("name"),
            "line_type": label_to_key.get(str(values.get("line_type")), "free"),
            "open_from": values.get("open_from"),
            "open_to": values.get("open_to"),
            "is_active": 1 if values.get("is_active") == "启用" else 0,
            "note": values.get("note"),
        }, self._operator())

    def _operator(self) -> str:
        return getattr(self.ctx, "operator", "admin") or "admin"
