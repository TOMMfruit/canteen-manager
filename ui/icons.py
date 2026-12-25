"""导航与品牌图标：用 Canvas 现画，不依赖字体符号。

原来用的是 ▦ ▧ ◈ ▤ 这类 Unicode 字符，问题很实在：
  1. 字体里缺字形时会被替换成方块或问号，换台机器就变样；
  2. 各字符来自不同 Unicode 区块，粗细、留白、视觉重心都不一致，排一列显得乱；
  3. 语义对不上 —— ▤ 到底是台账还是报表，没人看得出来。

现在统一在 24×24 网格里画线条图标。画的时候守三条：
  · 图形占 3~21，四周留一样宽的边，排一列才齐；
  · 线宽按尺寸给比例（约 10%），小尺寸下也不发虚；
  · 能被认出来的细节才画 —— 2px 以下的东西一律省掉，否则糊成一团。
"""
from __future__ import annotations

import math
import tkinter as tk

GRID = 24.0


def _s(value: float, size: float) -> float:
    """把 24 网格坐标换算成实际像素。"""
    return value * size / GRID


def _w(size: float) -> float:
    """线宽跟尺寸走，约 10%；低于 1.6 在高分屏上会发虚。"""
    return max(1.6, size * 0.10)


def _line(canvas, points, color, width, tags=()):
    canvas.create_line(*points, fill=color, width=width, capstyle="round",
                       joinstyle="round", tags=tags)


def _round_rect(canvas, x0, y0, x1, y1, r, color, width, tags=()):
    """真圆角矩形：四条直边 + 四个 90° 圆弧。"""
    _line(canvas, (x0 + r, y0, x1 - r, y0), color, width, tags)
    _line(canvas, (x0 + r, y1, x1 - r, y1), color, width, tags)
    _line(canvas, (x0, y0 + r, x0, y1 - r), color, width, tags)
    _line(canvas, (x1, y0 + r, x1, y1 - r), color, width, tags)
    for box, start in (((x0, y0, x0 + 2 * r, y0 + 2 * r), 90),
                       ((x1 - 2 * r, y0, x1, y0 + 2 * r), 0),
                       ((x0, y1 - 2 * r, x0 + 2 * r, y1), 180),
                       ((x1 - 2 * r, y1 - 2 * r, x1, y1), 270)):
        canvas.create_arc(*box, start=start, extent=90, style="arc",
                          outline=color, width=width, tags=tags)


def _circle(canvas, cx, cy, r, color, width, tags=()):
    canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color,
                       width=width, fill="", tags=tags)


def _icon_dashboard(c, x, y, s, color, w, tags):
    """仪表板：四块拼贴，间隙留 3 单位才分得开。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _round_rect(c, x + q(2.5), y + q(2.5), x + q(10.5), y + q(11), q(1.6),
                color, w, tags)
    _round_rect(c, x + q(13.5), y + q(2.5), x + q(21.5), y + q(8.5), q(1.6),
                color, w, tags)
    _round_rect(c, x + q(13.5), y + q(11.5), x + q(21.5), y + q(21.5), q(1.6),
                color, w, tags)
    _round_rect(c, x + q(2.5), y + q(14), x + q(10.5), y + q(21.5), q(1.6),
                color, w, tags)


def _icon_layout(c, x, y, s, color, w, tags):
    """食堂布局：一间大房 + 下面三个窗口格，底边留口当入口。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _line(c, (x + q(2.5), y + q(21), x + q(2.5), y + q(4.5),
              x + q(4.5), y + q(2.5), x + q(19.5), y + q(2.5),
              x + q(21.5), y + q(4.5), x + q(21.5), y + q(21)),
          color, w, tags)
    _line(c, (x + q(2.5), y + q(9.5), x + q(21.5), y + q(9.5)), color, w, tags)
    _line(c, (x + q(9), y + q(9.5), x + q(9), y + q(21)), color, w, tags)
    _line(c, (x + q(15), y + q(9.5), x + q(15), y + q(21)), color, w, tags)
    # 底边断开一小段 = 门
    _line(c, (x + q(2.5), y + q(21), x + q(8), y + q(21)), color, w, tags)
    _line(c, (x + q(16), y + q(21), x + q(21.5), y + q(21)), color, w, tags)


def _icon_ingredient(c, x, y, s, color, w, tags):
    """食材台账：一片叶子，叶脉只留主脉 —— 支脉在这个尺寸下会糊成脏点。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    c.create_polygon(x + q(19.5), y + q(3), x + q(20.5), y + q(11),
                     x + q(14), y + q(19.5), x + q(6), y + q(21),
                     x + q(3), y + q(14), x + q(7), y + q(5.5),
                     smooth=True, splinesteps=24, fill="", outline=color,
                     width=w, tags=tags)
    _line(c, (x + q(4.6), y + q(19.4), x + q(18.4), y + q(4.6)), color, w, tags)


def _icon_dish(c, x, y, s, color, w, tags):
    """菜品：一只碗加三缕热气。碗要够深，太扁会看成盘子。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _line(c, (x + q(4.5), y + q(9.8), x + q(19.5), y + q(9.8)), color, w, tags)
    # 半圆的圆心要落在碗沿上：bbox 上下各留 7，两端才接得住这条横线
    c.create_arc(x + q(4.5), y + q(2.8), x + q(19.5), y + q(16.8),
                 start=180, extent=180, style="arc", outline=color,
                 width=w, tags=tags)
    for hx, top in ((9, 2.8), (12, 2.2), (15, 2.8)):
        _line(c, (x + q(hx), y + q(top), x + q(hx), y + q(7)), color, w, tags)


def _icon_menu(c, x, y, s, color, w, tags):
    """菜单与版本：一页带横线的单子。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _round_rect(c, x + q(4.5), y + q(2.5), x + q(19.5), y + q(21.5), q(2),
                color, w, tags)
    for ly, right in ((8, 16.5), (12, 16.5), (16, 13.5)):
        _line(c, (x + q(7.5), y + q(ly), x + q(right), y + q(ly)), color, w, tags)


def _icon_purchase(c, x, y, s, color, w, tags):
    """采购与供应商：一只提袋。提手要宽，窄了像挂锁。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _round_rect(c, x + q(3.5), y + q(8), x + q(20.5), y + q(21.5), q(2.4),
                color, w, tags)
    c.create_arc(x + q(7), y + q(2.5), x + q(17), y + q(12.5),
                 start=0, extent=180, style="arc", outline=color,
                 width=w, tags=tags)


def _icon_finance(c, x, y, s, color, w, tags):
    """收支与工资：圆里一个 ¥。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _circle(c, x + q(12), y + q(12), q(9.2), color, w, tags)
    _line(c, (x + q(8), y + q(7), x + q(12), y + q(12.2)), color, w, tags)
    _line(c, (x + q(16), y + q(7), x + q(12), y + q(12.2)), color, w, tags)
    _line(c, (x + q(12), y + q(12.2), x + q(12), y + q(17.2)), color, w, tags)
    _line(c, (x + q(8.6), y + q(13.6), x + q(15.4), y + q(13.6)),
          color, w, tags)


def _icon_staff(c, x, y, s, color, w, tags):
    """员工与健康证：人形轮廓。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _circle(c, x + q(12), y + q(7), q(4), color, w, tags)
    # 肩线两端落在 y=20，顶部到 y=11，正好接住下巴
    c.create_arc(x + q(4), y + q(11), x + q(20), y + q(29),
                 start=0, extent=180, style="arc", outline=color,
                 width=w, tags=tags)


def _icon_food(c, x, y, s, color, w, tags):
    """食品安全：盾牌加勾。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    c.create_polygon(x + q(12), y + q(2.5), x + q(20), y + q(5.5),
                     x + q(20), y + q(12), x + q(12), y + q(21.5),
                     x + q(4), y + q(12), x + q(4), y + q(5.5),
                     smooth=True, splinesteps=24, fill="", outline=color,
                     width=w, tags=tags)
    _line(c, (x + q(8.4), y + q(11.4), x + q(11), y + q(14.4),
              x + q(15.6), y + q(8.4)), color, w, tags)


def _icon_report(c, x, y, s, color, w, tags):
    """报表与预警：三根高低柱 + 一条底线。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _line(c, (x + q(3), y + q(21), x + q(21), y + q(21)), color, w, tags)
    for bx, top in ((6, 12.5), (12, 6.5), (18, 10)):
        _line(c, (x + q(bx), y + q(top), x + q(bx), y + q(21)), color, w, tags)


def _icon_basis(c, x, y, s, color, w, tags):
    """基础数据：数据库圆柱。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    c.create_oval(x + q(3.5), y + q(2.5), x + q(20.5), y + q(7.5), outline=color,
                  width=w, fill="", tags=tags)
    _line(c, (x + q(3.5), y + q(5), x + q(3.5), y + q(18.5)), color, w, tags)
    _line(c, (x + q(20.5), y + q(5), x + q(20.5), y + q(18.5)), color, w, tags)
    c.create_arc(x + q(3.5), y + q(16), x + q(20.5), y + q(21.5),
                 start=180, extent=180, style="arc", outline=color,
                 width=w, tags=tags)
    c.create_arc(x + q(3.5), y + q(8.5), x + q(20.5), y + q(14),
                 start=180, extent=180, style="arc", outline=color,
                 width=w, tags=tags)


def _icon_department(c, x, y, s, color, w, tags):
    """部门管理：一个父节点连两个子节点。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _line(c, (x + q(12), y + q(8), x + q(12), y + q(14.5)), color, w, tags)
    _line(c, (x + q(6.5), y + q(14.5), x + q(17.5), y + q(14.5)),
          color, w, tags)
    _line(c, (x + q(6.5), y + q(14.5), x + q(6.5), y + q(17.5)),
          color, w, tags)
    _line(c, (x + q(17.5), y + q(14.5), x + q(17.5), y + q(17.5)),
          color, w, tags)
    _circle(c, x + q(12), y + q(5.5), q(2.8), color, w, tags)
    _circle(c, x + q(6.5), y + q(20), q(2.8), color, w, tags)
    _circle(c, x + q(17.5), y + q(20), q(2.8), color, w, tags)


def _icon_system(c, x, y, s, color, w, tags):
    """系统管理：齿轮。六个齿，齿长 2.4 —— 再短就看不见了。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    cx, cy = x + q(12), y + q(12)
    r_out, r_in = q(7.2), q(3.2)
    _circle(c, cx, cy, r_out, color, w, tags)
    _circle(c, cx, cy, r_in, color, w, tags)
    for k in range(6):
        angle = math.radians(k * 60 - 90)
        c.create_line(cx + r_out * math.cos(angle), cy + r_out * math.sin(angle),
                      cx + (r_out + q(2.4)) * math.cos(angle),
                      cy + (r_out + q(2.4)) * math.sin(angle),
                      fill=color, width=w, capstyle="round", tags=tags)


def _icon_health(c, x, y, s, color, w, tags):
    """数据自检：心跳折线。"""
    q = lambda v: _s(v, s)                                  # noqa: E731
    _line(c, (x + q(2.5), y + q(12.5), x + q(7), y + q(12.5),
              x + q(9.2), y + q(5), x + q(12.4), y + q(19.5),
              x + q(15.2), y + q(9.5), x + q(17), y + q(12.5),
              x + q(21.5), y + q(12.5)), color, w, tags)


ICONS = {
    "dashboard": _icon_dashboard,
    "layout": _icon_layout,
    "ingredients": _icon_ingredient,
    "dishes": _icon_dish,
    "menus": _icon_menu,
    "purchase": _icon_purchase,
    "finance": _icon_finance,
    "staff": _icon_staff,
    "food": _icon_food,
    "reports": _icon_report,
    "basis": _icon_basis,
    "departments": _icon_department,
    "system": _icon_system,
    "health": _icon_health,
}


def draw(canvas: tk.Canvas, name: str, x: float, y: float, size: float,
         color: str, tags=()) -> None:
    """在 canvas 的 (x, y) 左上角画一个 size×size 的图标。"""
    func = ICONS.get(name)
    if func is None:
        return
    func(canvas, x, y, size, color, _w(size), tags)


# ---------------------------------------------------------------- 品牌标
def _filled_round_rect(canvas, x0, y0, x1, y1, r, color):
    """实心圆角矩形：Tk 没有原生圆角填充，用四段圆弧采样点连多边形。"""
    points = []
    for cx, cy, start in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0),
                          (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
        for step in range(7):
            angle = math.radians(start + step * 15)
            points.extend((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    canvas.create_polygon(*points, smooth=True, fill=color, outline="")


def draw_brand(canvas: tk.Canvas, size: float, accent: str,
               light: str = "#FFF8F2") -> None:
    """品牌标：圆角方块里一只碗 + 三缕热气。

    原来的做法是圆里写个「食」字，像临时占位。碗是食堂最直接的符号，
    加上热气就有「刚出锅」的意思。比例上让碗占下半 60%、热气占上方，
    太扁会看成盘子，太圆会看成杯子。
    """
    q = lambda v: v * size / 34.0                           # noqa: E731
    _filled_round_rect(canvas, 0, 0, size, size, q(8.5), accent)

    # 碗沿：宽 16，两端略收，比通栏更像碗口
    canvas.create_line(q(9), q(15.2), q(25), q(15.2), fill=light,
                       width=q(2.2), capstyle="round")
    # 碗身：圆心落在碗沿上（bbox 上下各 8），两端才接得住，不会断开
    canvas.create_arc(q(9), q(7.2), q(25), q(23.2), start=180, extent=180,
                      style="arc", outline=light, width=q(2.2))
    # 热气：三条，中间略高，长度够才看得出在冒气
    for hx, top in ((12.4, 5.2), (17, 3.8), (21.6, 5.2)):
        canvas.create_line(q(hx), q(top), q(hx), q(12.6), fill=light,
                           width=q(1.9), capstyle="round")
