"""可复用的界面零件：页头、工具栏、表格、指标卡、滚动区。

所有页面用同一套零件，视觉与间距才不会各写各的。
"""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk

from ui import icons
from ui.theme import FONT, PALETTE, ROW_H, SIZE_BODY, SIZE_SMALL

# 只给「需要处理」的状态上底色；正常/充足/已发布一律白底走斑马纹 ——
# 整张表都染绿反而看不出重点。
STATUS_TAG = {"偏低": "warn", "临期": "warn", "持平": "warn", "草稿": "warn",
              "缺货": "danger", "缺口": "danger", "已过期": "danger"}


def page_header(parent, title: str, subtitle: str = "") -> ttk.Frame:
    head = ttk.Frame(parent)
    head.pack(fill="x")
    ttk.Label(head, text=title, style="H1.TLabel").pack(anchor="w")
    if subtitle:
        ttk.Label(head, text=subtitle, style="Muted.TLabel").pack(anchor="w", pady=(5, 0))
    # 标题下压一小段品牌色短线，页面起点更清楚，也不占地方
    tk.Frame(head, bg=PALETTE["accent_soft"], height=2, width=46).pack(
        anchor="w", pady=(9, 0))
    return head


def toolbar(parent, pady=(18, 12)) -> "FlowBar":
    bar = FlowBar(parent, uniform=True)
    bar.pack(fill="x", pady=pady)
    return bar


class FlowBar(ttk.Frame):
    """工具栏容器：窗口变窄时自动换行，按钮不会被裁掉。

    uniform=True 时按等宽网格排布（列宽取最宽按钮），多行也整齐对齐。
    """

    def __init__(self, master, gap: int = 9, style: str = "Toolbar.TFrame",
                 uniform: bool = False) -> None:
        super().__init__(master, style=style)
        self._items: list[tk.Widget] = []
        self._gap = gap
        self._uniform = uniform
        self._cols = 0
        self._job: str | None = None
        self.bind("<Configure>", self._on_configure)

    # ---------------------------------------------------------- 添加
    def add(self, widget: tk.Widget) -> tk.Widget:
        self._items.append(widget)
        # 刚建出来的控件宽度还是 1，立刻排会全部挤成一列；等布局算完再排一次
        self.after_idle(self._place_all)
        return widget

    def items(self) -> list[tk.Widget]:
        return list(self._items)

    def clear(self) -> None:
        for w in self._items:
            w.destroy()
        self._items.clear()

    # ---------------------------------------------------------- 布局
    def _on_configure(self, _event=None) -> None:
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
        self._job = self.after(60, self._place_all)

    def _place_all(self) -> None:
        self._job = None
        if not self._items:
            return
        # 控件刚建好时自身宽度是 1，用父容器宽度兜底，
        # 否则整排按钮会被排成「一根竖条」，把卡片顶出屏幕
        width = self.winfo_width()
        if width <= 1:
            width = self.master.winfo_width()
        width = max(width, 240)

        if self._uniform:
            cell = max(w.winfo_reqwidth() for w in self._items) + self._gap
            cols = max(1, int((width + self._gap) // cell))
            for col in range(max(self._cols, cols)):
                self.grid_columnconfigure(
                    col, minsize=(cell - self._gap) if col < cols else 0)
            self._cols = cols
            for index, widget in enumerate(self._items):
                row, col = divmod(index, cols)
                widget.grid(row=row, column=col, sticky="ew",
                            padx=(0, self._gap), pady=(0, 6))
            return

        widths = [w.winfo_reqwidth() + self._gap for w in self._items]

        # 1) 贪心算需要几行
        rows, cursor = 1, 0
        for wd in widths:
            if cursor + wd > width and cursor > 0:
                rows += 1
                cursor = 0
            cursor += wd

        # 2) 均分到各行，避免出现「8+2」这种残行
        per_row = math.ceil(len(widths) / rows) if rows else len(widths)
        plan: list[list[int]] = []
        current: list[int] = []
        for index, wd in enumerate(widths):
            current.append(index)
            if len(current) >= per_row:
                plan.append(current)
                current = []
        if current:
            plan.append(current)

        # 3) 均分后若某行仍超宽，退回贪心排布
        if any(sum(widths[i] for i in row) > width for row in plan):
            plan, current = [], []
            cursor = 0
            for index, wd in enumerate(widths):
                if cursor + wd > width and current:
                    plan.append(current)
                    current = []
                    cursor = 0
                current.append(index)
                cursor += wd
            if current:
                plan.append(current)

        for row_index, row in enumerate(plan):
            for col_index, item_index in enumerate(row):
                widget = self._items[item_index]
                widget.grid(row=row_index, column=col_index, sticky="w",
                            padx=(0, self._gap), pady=(0, 6))
                if widget.winfo_class() == "TSeparator":   # 竖分隔线随行高拉伸
                    widget.grid_configure(sticky="ns", pady=(2, 8))


def divider(bar) -> None:
    sep = ttk.Separator(bar, orient="vertical")
    if isinstance(bar, FlowBar):
        bar.add(sep)
    else:
        sep.pack(side="left", fill="y", padx=11, pady=1)


def button(bar, text: str, command, accent: bool = False, side: str = "left",
           pad: int = 9) -> ttk.Button:
    if isinstance(bar, FlowBar):
        style = "BarAccent.TButton" if accent else "Bar.TButton"
        btn = ttk.Button(bar, text=text, command=command, style=style)
        bar.add(btn)
        return btn
    style = "Accent.TButton" if accent else "TButton"
    btn = ttk.Button(bar, text=text, command=command, style=style)
    btn.pack(side=side, padx=(0, pad) if side == "left" else (pad, 0))
    return btn


def table(parent, cols, height: int = 14, selectmode: str = "browse",
          expand: bool = True,
          xscroll: bool = True) -> tuple[ttk.Frame, ttk.Treeview]:
    """cols: [(key, 标题, 宽度, anchor)]，自带纵横滚动条与状态色标签。

    有横向滚动时只让最后一列 stretch：窗口变宽时由它吃多余空间。
    xscroll=False 用于列宽确定不会超宽的窄表（总量统计这类），此时
    **所有列都参与拉伸**：多余宽度平均摊给每一列，而不是全塞进最右一列
    —— 否则 8 列的收支表里「毛利率」会独自宽出三百像素，看着像画错了。
    """
    # 表格外面套 1px 细边，整块内容才像一张「表」，而不是浮在灰底上
    outer = tk.Frame(parent, bg=PALETTE["line"])
    outer.pack(fill="both", expand=expand)
    # 只有「行数跟着容器走」的表格（expand=True）才锁死外框尺寸：
    # 否则「改行数 → 请求变高 → 容器变高 → 再算行数」会互相顶着，事件循环被占满。
    # 固定行数的表格（expand=False）必须允许按内容撑开，
    # 锁死会让它的高度变成 0 —— 收支页那两个明细表就是这么消失的。
    if expand:
        outer.pack_propagate(False)
    wrap = tk.Frame(outer, bg=PALETTE["surface"])
    wrap.pack(fill="both", expand=True, padx=1, pady=1)
    tree = ttk.Treeview(wrap, columns=[c[0] for c in cols], show="headings",
                        height=height, selectmode=selectmode)
    for index, (key, title, width, anchor) in enumerate(cols):
        tree.heading(key, text=title)
        stretch = True if not xscroll else index == len(cols) - 1
        tree.column(key, width=width, anchor=anchor,
                    stretch=stretch, minwidth=55)
    tree.tag_configure("odd", background=PALETTE["zebra"])
    tree.tag_configure("ok", background=PALETTE["ok_bg"], foreground=PALETTE["ok"])
    tree.tag_configure("warn", background=PALETTE["warn_bg"], foreground=PALETTE["warn"])
    tree.tag_configure("danger", background=PALETTE["danger_bg"],
                       foreground=PALETTE["danger"])
    ysb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=ysb.set)
    tree.grid(row=0, column=0, sticky="nsew")
    ysb.grid(row=0, column=1, sticky="ns")
    if xscroll:
        xsb = ttk.Scrollbar(wrap, orient="horizontal", command=tree.xview)
        tree.configure(xscrollcommand=xsb.set)
        xsb.grid(row=1, column=0, sticky="ew")
    wrap.rowconfigure(0, weight=1)
    wrap.columnconfigure(0, weight=1)
    wrap.xsb = xsb if xscroll else None      # 列宽够放时由 DataTab 收起来省 17px
    return wrap, tree


def fit_rows_to_data(tree, min_rows: int = 3, max_rows: int = 9) -> None:
    """行数跟着数据走：数据少时不留一大片空白，数据多时到上限就内部滚动。"""
    try:
        n = len(tree.get_children())
        tree.configure(height=max(min_rows, min(max_rows, n)))
    except Exception:
        return


def shrink_columns(tree, room: int, min_width: int = 56) -> None:
    """列宽总和超出可视宽度时，从最宽的列开刀收窄，尽量不劳烦用户拖横滚条。

    只在「放不下」时生效：先削最宽的列，削到和平均值为止，再往下一列走，
    这样宽度分配接近均匀，不会把某一列压得只剩几个字。
    """
    try:
        cols = list(tree["columns"])
        widths = [int(tree.column(col, "width")) for col in cols]
        total = sum(widths)
        if total <= room or room < 240:      # 布局还没算完时别动，否则会把列全压到最小
            return
        excess = total - room
        slack = [w - min_width for w in widths]
        budget = sum(slack)
        if budget <= 0:
            return
        if budget <= excess:                 # 全压到最小还是放不下，只能横向滚动
            for index, col in enumerate(cols):
                tree.column(col, width=min_width)
            return
        # 按各列「可让出的余量」等比收窄，宽列让得多、窄列几乎不动
        new = [max(min_width, widths[index] - int(excess * slack[index] / budget))
               for index in range(len(widths))]
        # 取整会剩几个像素，逐列扣到刚好放得下，避免又冒出横滚条
        while sum(new) > room:
            pick = max(range(len(new)), key=lambda i: new[i])
            if new[pick] <= min_width:
                break
            new[pick] -= 1
        for index, col in enumerate(cols):
            tree.column(col, width=new[index])
    except tk.TclError:
        return


def fit_tree(wrap, tree) -> int:
    """按表格容器的实际分配高度设置行数，返回最终行数。

    表头高 = 表格请求高 - 行数×行高，横滚条高直接量控件——
    这两个值随 DPI 变化，硬编码必然差半行，最后一行就被压成半截。
    预算取 wrap 的**已分配**高度：被父容器挤压时它就是真实可用空间。
    """
    try:
        if not wrap.winfo_ismapped() or wrap.winfo_height() <= 1:
            return int(tree.cget("height"))
        rows_now = int(tree.cget("height"))
        head = max(24, tree.winfo_reqheight() - rows_now * ROW_H)
        # 先保证宽度放得下，再决定要不要横滚条、能放几行。
        # 用表格自身已分配宽度最准：wrap 还没布局完时它是 1，会白跑一趟。
        avail = tree.winfo_width()
        if avail <= 80:
            avail = wrap.winfo_width()
        shrink_columns(tree, avail - 2)
        xsb = getattr(wrap, "xsb", None)
        hbar = 0
        if xsb is not None:
            total = sum(int(tree.column(col, "width")) for col in tree["columns"])
            if total > wrap.winfo_width() - 4:
                if not xsb.winfo_ismapped():
                    xsb.grid()
                hbar = xsb.winfo_reqheight()
            elif xsb.winfo_ismapped():
                xsb.grid_remove()
        room = wrap.winfo_height() - head - hbar
        if room < ROW_H:
            return rows_now
        rows = max(3, int(room // ROW_H))
        if rows != rows_now:
            tree.configure(height=rows)
        return rows
    except tk.TclError:
        return int(tree.cget("height"))


def autofit(wrap, tree, host):
    """给 table() 产出的表格接上「按容器高度自动定行数」，返回可手动触发的回调。

    表格不能纵向拉伸：一旦拉伸，Treeview 会把剩下的零头像素也画出来，
    最后一行永远是半截。改为只横向撑满，行数由 fit_tree 算准。
    """
    busy = {"on": False}

    def run(_event=None):
        if busy["on"]:
            return
        busy["on"] = True
        try:
            if not host.winfo_ismapped():
                return
            tree.grid_configure(sticky="ew")
            fit_tree(wrap, tree)
        except tk.TclError:
            pass
        finally:
            busy["on"] = False

    wrap.bind("<Configure>", run, add="+")
    host.bind("<Configure>", run, add="+")
    # 页签里的表格创建时还没映射，Configure 不会来；切到该页签时 <Map> 才触发
    for target in (wrap, host, tree):
        target.bind("<Map>", run, add="+")
    host.after_idle(run)
    # 初始化时上方卡片/说明的文字是填进去之后才定高的，布局会再抖一次；
    # 补几次延迟重算，等几何稳定下来再定行数。
    for delay in (60, 200, 600):
        host.after(delay, run)
    return run


def autosize(tree: ttk.Treeview, cols, rows, min_width: int = 56,
             max_width: int = 250, sample: int = 90) -> None:
    """按实际文字宽度调列宽：日期、证号这类定长字段不会被截断。

    Tk 的列宽是像素，而字号是按 DPI 放大的，写死宽度在不同机器上必然错位；
    这里用字体度量算一遍，再夹在合理区间内，超宽时横向滚动查看。
    """
    try:
        from tkinter import font as tkfont
        measured = tkfont.Font(font=(FONT, SIZE_BODY))
    except Exception:
        return
    for index, (key, title, _width, _anchor) in enumerate(cols):
        # 表头有内边距、单元格也有内边距，留足余量才不会把日期截成「2027-10-」
        width = measured.measure(str(title)) + 34
        for row in rows[:sample]:
            try:
                text = row[index]
            except (IndexError, TypeError):
                break
            if text is None:
                continue
            width = max(width, measured.measure(str(text)) + 26)
        tree.column(key, width=max(min_width, min(max_width, width)),
                    minwidth=min_width)


def row_tags(index: int, status: str | None = None) -> tuple[str, ...]:
    if status and status in STATUS_TAG:
        return (STATUS_TAG[status],)
    return ("odd",) if index % 2 else ()


def clear(tree: ttk.Treeview) -> None:
    tree.delete(*tree.get_children())


def metric_card(parent, title: str, hint: str = "",
                compact: bool = False,
                hint_slot: bool = False,
                icon: str = "") -> tuple:
    """指标卡：白面 + 极淡描边 + 顶部一条品牌色细条。

    compact=True 用于并排的金额卡：内边距收窄、数值字号降一级，
    上万级的「21,262 元」才不会被卡片右边缘切掉半个字。
    hint_slot=True 时多返回一行说明的 Label，便于把「8 人未发」这类
    会变的补充信息放到小字上，而不是硬塞进大号金额里。
    icon 给了就在左侧画一个圆角图标块 —— 一排卡片光看数字分不出谁是谁，
    有个图形当锚点，扫一眼就知道哪张是库存、哪张是订单。"""
    pad_x, pad_y = (12, 11) if compact else (15, 13)
    # 外层 1px 深色 + 内层白面 = 细描边，比 relief 立体边框干净
    shell = tk.Frame(parent, bg=PALETTE["line"], bd=0, highlightthickness=0)
    body = tk.Frame(shell, bg=PALETTE["surface"], bd=0, highlightthickness=0)
    body.pack(fill="both", expand=True, padx=1, pady=1)
    tk.Frame(body, bg=PALETTE["accent_soft"], height=3).pack(fill="x")
    inner = tk.Frame(body, bg=PALETTE["surface"])
    inner.pack(fill="both", expand=True, padx=pad_x, pady=pad_y)

    # 图标块和文字并排；没有图标时文字直接占满
    row = tk.Frame(inner, bg=PALETTE["surface"])
    row.pack(fill="x")
    if icon:
        size = 34 if compact else 40
        badge = tk.Canvas(row, width=size, height=size,
                          bg=PALETTE["surface"], highlightthickness=0, bd=0)
        badge.pack(side="left", padx=(0, 9), pady=(1, 0))
        icons._filled_round_rect(badge, 0, 0, size, size, size * 0.30,
                                 PALETTE["accent_tint"])
        pad = size * 0.17
        icons.draw(badge, icon, pad, pad, size - pad * 2, PALETTE["accent"])
    text_box = tk.Frame(row, bg=PALETTE["surface"])
    text_box.pack(side="left", fill="both", expand=True)

    title_label = ttk.Label(text_box, text=title, style="Metric.TLabel")
    title_label.pack(anchor="w")
    # 标题会跟着筛选条件变（「本月收入」→「近 7 天收入」），
    # 把 Label 挂在卡片上，调用方不用再单独存一份引用。
    shell.title_label = title_label
    value = ttk.Label(text_box, text="—",
                      style="ValueSm.TLabel" if compact else "Value.TLabel")
    value.pack(anchor="w", pady=(2, 0))
    hint_label = None
    if hint or hint_slot:
        # 说明文字带日期区间这类会变长的内容，写死宽度会超出卡片被切半个字；
        # 给个折行宽度，宁可两行也不要「含各渠…」。
        hint_label = ttk.Label(inner, text=hint, style="SurfaceMuted.TLabel",
                               wraplength=150 if compact else 240,
                               justify="left")
        hint_label.pack(anchor="w")
    shell.value_label = value
    shell.hint_label = hint_label
    if hint_slot:
        return shell, value, hint_label
    return shell, value


def hline(parent, pady=(14, 14)) -> None:
    f = ttk.Frame(parent, height=1, style="Divider.TFrame")
    f.pack(fill="x", pady=pady)


def scroll_container(parent, bg: str | None = None,
                     inner_style: str = "TFrame"
                     ) -> tuple[ttk.Frame, ttk.Frame, tk.Canvas]:
    """整页可上下滚动的容器：内容超高才显示滚动条，内容不超高自动隐藏。

    内容比可视区宽时（窗口没拖够、表单控件写死宽度）会出现横向滚动条，
    而不是把右边的控件直接裁掉——裁掉会让人以为界面画错了。
    """
    bg = bg or PALETTE["bg"]
    outer = ttk.Frame(parent)
    outer.rowconfigure(0, weight=1)
    outer.columnconfigure(0, weight=1)
    canvas = tk.Canvas(outer, bg=bg, highlightthickness=0, bd=0)
    vsb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    hsb = ttk.Scrollbar(outer, orient="horizontal", command=canvas.xview)
    inner = ttk.Frame(canvas, style=inner_style)
    window = canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
    canvas.grid(row=0, column=0, sticky="nsew")
    vsb.grid(row=0, column=1, sticky="ns")

    state = {"v": False, "h": False, "busy": False}

    def _sync(_event=None) -> None:
        if state["busy"]:
            return
        state["busy"] = True
        try:
            avail_w = canvas.winfo_width()
            need_w = inner.winfo_reqwidth() > avail_w + 2
            # 需要横向滚动时让内容保持自然宽度，否则铺满可视宽度
            width = inner.winfo_reqwidth() if need_w else avail_w
            canvas.itemconfigure(window, width=max(1, width))
            canvas.configure(scrollregion=canvas.bbox("all"))

            need_h = inner.winfo_reqheight() > canvas.winfo_height() + 2
            if need_h != state["v"]:
                if need_h:
                    vsb.grid()
                else:
                    vsb.grid_remove()
                state["v"] = need_h
            if need_w != state["h"]:
                if need_w:
                    hsb.grid(row=1, column=0, sticky="ew")
                else:
                    hsb.grid_remove()
                state["h"] = need_w
        finally:
            state["busy"] = False

    inner.bind("<Configure>", _sync)
    canvas.bind("<Configure>", _sync)

    def _on_wheel(event):
        canvas.yview_scroll(int(-event.delta / 120), "units")
        return None

    def _bind(_e):
        canvas.bind_all("<MouseWheel>", _on_wheel)

    def _unbind(_e):
        canvas.unbind_all("<MouseWheel>")

    canvas.bind("<Enter>", _bind)
    canvas.bind("<Leave>", _unbind)
    return outer, inner, canvas


def scroll_frame(parent, bg: str | None = None) -> tuple[ttk.Frame, ttk.Frame, tk.Canvas]:
    """返回 (外框, 内容容器, 画布)。内容超高时出现竖滚动条，并支持鼠标滚轮。"""
    bg = bg or PALETTE["surface"]
    outer = ttk.Frame(parent)
    canvas = tk.Canvas(outer, bg=bg, highlightthickness=0, bd=0)
    vsb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    inner = ttk.Frame(canvas, style="Surface.TFrame")
    window = canvas.create_window((0, 0), window=inner, anchor="nw")
    inner.bind("<Configure>",
               lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))

    _job: list[str | None] = [None]

    def _resize(_event=None):
        # 合并连续 Configure，拖动窗口时只改一次宽度，避免级联重排卡顿
        if _job[0] is not None:
            try:
                canvas.after_cancel(_job[0])
            except Exception:
                pass
        _job[0] = canvas.after(
            60, lambda: canvas.itemconfigure(window, width=canvas.winfo_width()))

    canvas.bind("<Configure>", _resize)
    canvas.configure(yscrollcommand=vsb.set)
    canvas.pack(side="left", fill="both", expand=True)
    vsb.pack(side="right", fill="y")

    def _on_wheel(event):
        canvas.yview_scroll(int(-event.delta / 120), "units")

    def _bind(_e):
        canvas.bind_all("<MouseWheel>", _on_wheel)

    def _unbind(_e):
        canvas.unbind_all("<MouseWheel>")

    canvas.bind("<Enter>", _bind)
    canvas.bind("<Leave>", _unbind)
    return outer, inner, canvas


def field_label(parent, text: str, row: int, column: int = 0) -> ttk.Label:
    lab = ttk.Label(parent, text=text, style="Surface.TLabel")
    lab.grid(row=row, column=column, sticky="e", padx=(0, 10), pady=7)
    return lab


def hint(text: str = "", fg: str | None = None) -> ttk.Label:
    style = "SurfaceMuted.TLabel"
    lab = ttk.Label(text=text, style=style, font=("Microsoft YaHei UI", SIZE_SMALL))
    if fg:
        lab.configure(foreground=fg)
    return lab


class SearchCombo(ttk.Combobox):
    """可输入关键字过滤的下来框：边打字边收窄候选，点击选择。"""

    def __init__(self, master, width: int = 24, **kwargs) -> None:
        self._text = tk.StringVar()
        super().__init__(master, textvariable=self._text, width=width, **kwargs)
        self._items: list[str] = []
        self.bind("<KeyRelease>", self._on_key)
        self.bind("<<ComboboxSelected>>", lambda _e: self.selection_clear())

    # ---------------------------------------------------------- 数据
    def set_items(self, items) -> None:
        self._items = list(items)
        self.configure(values=self._items)

    def items(self) -> list[str]:
        return list(self._items)

    def value(self) -> str:
        return self._text.get().strip()

    def select(self, value: str) -> None:
        self._text.set(value)
        self.configure(values=self._items)

    # ---------------------------------------------------------- 过滤
    def _on_key(self, event) -> None:
        if event.keysym in ("Up", "Down", "Return", "Escape", "Tab",
                            "Shift_L", "Shift_R", "Control_L", "Control_R"):
            return
        keyword = self._text.get().strip().lower()
        if not keyword:
            self.configure(values=self._items)
            return
        hits = [i for i in self._items if keyword in i.lower()]
        self.configure(values=hits or self._items)


class DataTab(ttk.Frame):
    """页签里的标准「工具栏 + 表格」组合。

    新业务域有十几个台账，交互都是「列表 + 增删改 + 双击查看」，
    统一收在这里，页面代码只写取数与动作。
    """

    def __init__(self, master, columns, actions=(), height: int = 12,
                 note: str = "", selectmode: str = "browse") -> None:
        super().__init__(master, padding=(2, 10, 2, 4))
        self._columns = list(columns)
        self.bar = FlowBar(self, uniform=True)
        self.bar.pack(fill="x", pady=(0, 9))
        for item in actions:
            label, command = item[0], item[1]
            accent = bool(item[2]) if len(item) > 2 else False
            button(self.bar, label, command, accent)

        self.summary = ttk.Label(self, text="", style="Muted.TLabel")
        self.summary.pack(anchor="w", pady=(0, 6))

        # 说明先占住底部：表格是 expand 的，先放表格会把最后一行压出可视区
        self.note_label = ttk.Label(self, text=note, style="Muted.TLabel",
                                    wraplength=900, justify="left")
        if note:
            self.note_label.pack(side="bottom", anchor="w", pady=(7, 0))

        wrap, self.tree = table(self, columns, height=height, selectmode=selectmode)
        self._wrap = wrap
        self.rows: list[dict] = []
        self.on_activate = None
        self.tree.bind("<Double-1>", lambda _e: self.activate())
        self.tree.bind("<Return>", lambda _e: self.activate())
        # 页签高度是固定的：行数按剩余空间算，窗口小一点也不会把最后一行藏起来
        self._refit = autofit(self._wrap, self.tree, self)

    # ---------------------------------------------------------- 数据
    def set_rows(self, rows, values=None, tag=None, iid_key: str = "id") -> None:
        self.rows = [dict(r) for r in rows]
        clear(self.tree)
        drawn: list[list] = []
        for index, row in enumerate(self.rows):
            cells = list(values(row)) if values else list(row.values())
            drawn.append(cells)
            self.tree.insert("", "end", iid=str(row.get(iid_key, index)),
                             values=cells,
                             tags=tag(row, index) if tag else row_tags(index))
        autosize(self.tree, self._columns, drawn)
        self.set_summary(f"共 {len(self.rows)} 条记录")
        # 列宽变了，横滚条要不要留、能放几行都跟着变
        self.after_idle(self._refit)

    def set_summary(self, text: str) -> None:
        self.summary.configure(text=text)

    def selected(self) -> dict | None:
        sel = self.tree.selection()
        if not sel:
            return None
        iid = str(sel[0])
        for row in self.rows:
            if str(row.get("id")) == iid:
                return row
        return None

    def activate(self) -> None:
        row = self.selected()
        if row is not None and callable(self.on_activate):
            self.on_activate(row)

    def selected_or_warn(self, what: str = "记录", parent=None) -> dict | None:
        from tkinter import messagebox
        row = self.selected()
        if row is None:
            messagebox.showinfo("未选择", f"请先选择一条{what}",
                                parent=parent or self)
        return row


__all__ = [
    "SIZE_BODY", "SIZE_SMALL", "STATUS_TAG", "DataTab", "FlowBar", "SearchCombo",
    "autosize", "button", "clear", "divider", "field_label", "hline", "hint",
    "metric_card", "page_header", "row_tags", "scroll_container", "scroll_frame",
    "table", "toolbar",
]
