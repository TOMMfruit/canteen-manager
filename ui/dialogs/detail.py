"""只读明细窗：单据行、追溯链、供货来源都用它显示。

窗口尺寸不写死：列宽按内容实测，再倒推窗口该多宽、多高；
副标题与说明按实际宽度折行，列多到放不下时才出横向滚动条。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui.theme import PALETTE, ROW_H      # 行高与主界面同一来源，换主题不会错位
from ui.widgets import autosize, table

MIN_W = 520
PAD_X = 44                 # 左右内边距合计（wrap 的 22+22）
VSB_W = 18                 # 表格右侧竖滚动条，不算进去就会差一截、冒出横滚条
BORDER = 6                 # 表格外框 1px + 取整余量


class DetailDialog(tk.Toplevel):
    def __init__(self, parent, title: str, subtitle: str = "",
                 columns=(), rows=(), note: str = "",
                 width: int = 0, height: int = 0) -> None:
        super().__init__(parent)
        self.title(title)
        self.configure(bg=PALETTE["bg"])
        self.transient(parent)
        self._parent = parent

        columns = list(columns)
        rows = [list(r) for r in rows]
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        max_w = int(screen_w * 0.9)
        max_h = int(screen_h * 0.84)

        wrap = ttk.Frame(self, padding=(22, 18, 22, 14))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text=title, style="H1.TLabel").pack(anchor="w")
        sub_label = None
        if subtitle:
            sub_label = ttk.Label(wrap, text=subtitle, style="Muted.TLabel",
                                  justify="left")
            sub_label.pack(anchor="w", pady=(4, 0))

        # 先把表格建出来（带横滚条），量完真实列宽再决定收不收起来
        _wrap, self.tree = table(wrap, columns, height=len(rows), xscroll=True)
        for index, row in enumerate(rows):
            self.tree.insert("", "end", values=row,
                             tags=("odd",) if index % 2 else ())
        autosize(self.tree, columns, rows)
        col_w = [int(self.tree.column(col[0], "width")) for col in columns]

        # 宽度：列宽之和 + 内边距 + 竖滚动条 + 边框。
        # 少算竖滚动条那 18px，表格就会差几像素放不下，一打开就带横滚条，
        # 用户得自己把窗口拉宽 —— 这正是「供货来源」弹窗之前的问题。
        need_w = sum(col_w) + PAD_X + VSB_W + BORDER
        # width 只当「最小宽度建议」，真正要多大还是看列宽；height 由内容算，忽略
        win_w = max(MIN_W, min(max(need_w, int(width or 0)), max_w))
        if need_w > win_w:
            # 列太多、屏幕放不下：先把列宽整体收窄，争取一屏放下
            from ui.widgets import shrink_columns
            shrink_columns(self.tree, win_w - PAD_X - VSB_W - BORDER)
            col_w = [int(self.tree.column(col[0], "width")) for col in columns]
            need_w = sum(col_w) + PAD_X + VSB_W + BORDER
        if need_w <= win_w and getattr(_wrap, "xsb", None) is not None:
            _wrap.xsb.grid_remove()
        wrap_w = win_w - PAD_X
        if sub_label is not None:
            sub_label.configure(wraplength=wrap_w)

        note_label = None
        if note:
            note_label = ttk.Label(wrap, text=note, style="Muted.TLabel",
                                   wraplength=wrap_w, justify="left")
            note_label.pack(anchor="w", pady=(8, 0))

        bar = ttk.Frame(wrap)
        bar.pack(fill="x", pady=(10, 0))
        ttk.Label(bar, text=f"共 {len(rows)} 行", style="Muted.TLabel").pack(side="left")
        ttk.Button(bar, text="关闭", style="Small.TButton",
                   command=self.destroy).pack(side="right")

        # 高度：直接取内容容器的请求高度（已含标题、说明、按钮与表格），
        # 自己拿「总高 - 表格高」倒推容易漏掉换行后的说明文字，窗口就会矮一截、
        # 表格被压成一条缝 —— 「供货来源」之前就是这样。
        self.update_idletasks()
        # 表格外框关掉了尺寸传播（防止表格自己撑大容器），
        # 所以这里不能用 wrap 的请求高度倒推，得逐块累加：
        # 内边距(上下 32) + 除表格外的子控件 + 表格自身请求高度
        table_outer = _wrap.master
        # 外框关掉了尺寸传播，必须手动告诉它「我要多高」，否则 pack 只给它挤出来的零头
        table_outer.configure(height=self.tree.winfo_reqheight())
        fixed = sum(child.winfo_reqheight() for child in wrap.winfo_children()
                    if child is not table_outer)
        head = max(24, self.tree.winfo_reqheight()
                   - int(self.tree.cget("height")) * ROW_H)
        room = max(2, (max_h - fixed - head - 40) // ROW_H)
        if room < len(rows):
            self.tree.configure(height=room)
            self.update_idletasks()
        real_h = max(240, min(max_h, 32 + fixed + self.tree.winfo_reqheight() + 26))

        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - win_w) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - real_h) // 3)
        x = max(0, min(x, screen_w - win_w))
        y = max(0, min(y, screen_h - real_h - 40))
        self.geometry(f"{win_w}x{real_h}+{x}+{y}")
        self.minsize(MIN_W, 220)
        # 首次布局在部分 DPI 下量不准，等窗口真正画出来再校准一次宽高，
        # 保证「点开就能看全」，不用手动拉
        self._max_w, self._max_h = max_w, max_h
        self.after(60, self._polish)
        self.bind("<Escape>", lambda _e: self.destroy())
        try:
            self.grab_set()
        except tk.TclError:
            pass


    def _polish(self) -> None:
        """窗口真正画出来后校准一次：一屏能放下就不该让用户手动拉。"""
        try:
            if not self.winfo_exists():
                return
            self.update_idletasks()
            cols = sum(int(self.tree.column(c, "width")) for c in self.tree["columns"])
            avail = self.tree.winfo_width()
            width, height = self.winfo_width(), self.winfo_height()
            changed = False

            if avail > 1 and cols + VSB_W > avail + 1:
                target = min(self._max_w, width + (cols + VSB_W - avail))
                if target > width:
                    width = target
                    changed = True
                else:
                    from ui.widgets import shrink_columns
                    shrink_columns(self.tree, avail - VSB_W)

            # 行数没显示完就加高，直到屏幕上限
            rows = len(self.tree.get_children())
            visible = int(self.tree.cget("height"))
            if rows > visible:
                extra = min(rows - visible, max(0, (self._max_h - height) // ROW_H))
                if extra > 0:
                    self.tree.configure(height=visible + extra)
                    height = min(self._max_h, height + extra * ROW_H)
                    changed = True

            if changed:
                self.geometry(f"{width}x{height}+{self.winfo_x()}+{self.winfo_y()}")
        except tk.TclError:
            pass


def show_table(parent, title: str, subtitle: str, columns, rows,
               note: str = "", width: int = 0, height: int = 0) -> None:
    DetailDialog(parent, title, subtitle, columns, rows, note, width, height)


__all__ = ["DetailDialog", "show_table"]
