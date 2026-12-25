"""发布预览：确认日期、餐次名称、标题，并逐道预览图片与描述。

日期不在这里"限制"，而是**在这里确定**——草稿阶段随便改，发布时一次定稿。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from core import repo
from core.errors import ServiceError
from core.services import images
from core.services import version as version_service
from ui.theme import FONT, PALETTE, SIZE_BODY, SIZE_SMALL
from ui.widgets import field_label, scroll_frame

try:
    from PIL import Image, ImageTk
    PIL_OK = True
except Exception:      # pragma: no cover
    PIL_OK = False

MEAL = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}


class PublishDialog(tk.Toplevel):
    def __init__(self, master, ctx, menu_id: int, on_done=None) -> None:
        super().__init__(master)
        self.ctx = ctx
        self.menu_id = menu_id
        self.on_done = on_done
        self._photos: list = []

        menu = repo.get_menu(ctx.conn, menu_id)
        items = repo.list_menu_items(ctx.conn, menu_id)
        self.title(f"发布预览 · {MEAL.get(menu['meal_type'], '')}")
        self.geometry("1020x780")
        self.minsize(900, 660)
        self.configure(bg=PALETTE["bg"])
        self.transient(master.winfo_toplevel())

        wrap = ttk.Frame(self, padding=(24, 18, 24, 16))
        wrap.pack(fill="both", expand=True)

        ttk.Label(wrap, text="发布菜单", style="H1.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="发布即固化快照：日期、餐次名称、图片与描述会被完整记录",
                  style="Muted.TLabel").pack(anchor="w", pady=(5, 14))

        # ---------------- 定稿表单 ----------------
        form = ttk.Frame(wrap, style="Surface.TFrame", padding=(18, 14))
        form.pack(fill="x")
        self.date_var = tk.StringVar(value=menu["menu_date"] or "")
        self.label_var = tk.StringVar(
            value=menu["meal_label"] or MEAL.get(menu["meal_type"], ""))
        self.title_var = tk.StringVar(value=menu["title"])

        field_label(form, "供餐日期", 0)
        date_entry = ttk.Entry(form, textvariable=self.date_var, width=16,
                               font=(FONT, SIZE_BODY))
        date_entry.grid(row=0, column=1, sticky="w")
        ttk.Label(form, text="格式 YYYY-MM-DD，发布时确定即可",
                  style="SurfaceMuted.TLabel").grid(row=0, column=2, sticky="w", padx=(10, 0))

        field_label(form, "餐次", 0, 3)
        ttk.Label(form, text=MEAL.get(menu["meal_type"], ""), style="Big.TLabel").grid(
            row=0, column=4, sticky="w")

        field_label(form, "餐次名称", 1)
        ttk.Entry(form, textvariable=self.label_var, width=16,
                  font=(FONT, SIZE_BODY)).grid(row=1, column=1, sticky="w")
        ttk.Label(form, text="可自定义，如「午间套餐」「晚餐（加餐）」",
                  style="SurfaceMuted.TLabel").grid(row=1, column=2, sticky="w", padx=(10, 0))

        field_label(form, "菜单标题", 1, 3)
        ttk.Entry(form, textvariable=self.title_var, width=22,
                  font=(FONT, SIZE_BODY)).grid(row=1, column=4, sticky="w")

        # ---------------- 预览 ----------------
        head = ttk.Frame(wrap)
        head.pack(fill="x", pady=(16, 8))
        ttk.Label(head, text="菜单内容预览", style="H2.TLabel").pack(side="left")
        self.total_label = ttk.Label(head, text="", style="Muted.TLabel")
        self.total_label.pack(side="right")

        outer, inner, _canvas = scroll_frame(wrap)
        outer.pack(fill="both", expand=True)

        total_cost = total_sale = 0.0
        for index, it in enumerate(items, start=1):
            self._preview_row(inner, index, it)
            total_cost += float(it["planned_portions"]) * float(
                repo.dish_cost(self.ctx.conn, int(it["dish_id"])))
            total_sale += float(it["planned_portions"]) * float(it["sale_price"])
        if not items:
            ttk.Label(inner, text="这张菜单还没有菜品", style="SurfaceMuted.TLabel").pack(
                anchor="w", pady=20, padx=6)

        self.total_label.configure(
            text=f"共 {len(items)} 道　·　成本约 {total_cost:,.2f} 元　·　"
                 f"售价合计 {total_sale:,.2f} 元")

        # ---------------- 说明与按钮 ----------------
        foot = ttk.Frame(wrap)
        foot.pack(fill="x", pady=(14, 0))
        ttk.Label(foot, text="变更说明", style="Surface.TLabel").pack(side="left")
        self.note_var = tk.StringVar(value=f"{self.date_var.get()} 发布")
        ttk.Entry(foot, textvariable=self.note_var, font=(FONT, SIZE_BODY)).pack(
            side="left", fill="x", expand=True, padx=(10, 14))
        ttk.Button(foot, text="取消", command=self.destroy).pack(side="right")
        ttk.Button(foot, text="确认发布", style="Accent.TButton",
                   command=self.on_publish).pack(side="right", padx=(0, 8))

    def _preview_row(self, parent, index: int, item) -> None:
        card = ttk.Frame(parent, style="Surface.TFrame", padding=(10, 10))
        card.pack(fill="x", pady=(0, 8), padx=2)

        holder = ttk.Frame(card, style="Surface.TFrame")
        holder.pack(side="left", padx=(0, 16))
        thumb = self._thumbnail(item["image_path"], int(item["dish_id"]))
        pic = tk.Label(holder, bg="#E7F0EC", width=14, height=6,
                       text="" if thumb else "暂无图片",
                       fg=PALETTE["muted"], font=(FONT, SIZE_SMALL))
        if thumb:
            pic.configure(image=thumb, width=118, height=88)
        pic.pack()

        body = ttk.Frame(card, style="Surface.TFrame")
        body.pack(side="left", fill="both", expand=True)
        ttk.Label(body, text=f"{index}. {item['dish_name']}",
                  style="Big.TLabel").pack(anchor="w")
        desc = item["description"] or "（暂无描述）"
        ttk.Label(body, text=desc, style="SurfaceMuted.TLabel",
                  wraplength=560, justify="left").pack(anchor="w", pady=(3, 4))

        meta = (f"计划 {int(item['planned_portions'])} 份    ·    "
                f"售价 {float(item['sale_price']):.2f} 元    ·    ")
        meta += f"过敏原 {item['allergen_tags'] or '无'}"
        if item["remark"]:
            meta += f"    ·    备注 {item['remark']}"
        ttk.Label(body, text=meta, style="SurfaceMuted.TLabel").pack(anchor="w")

    def _thumbnail(self, image_path: str, dish_id: int):
        if not PIL_OK or not image_path:
            return None
        path = images.find_thumbnail(self.ctx.media_dir, dish_id, image_path)
        if path is None:
            return None
        try:
            im = Image.open(path)
            im.thumbnail((118, 88))
            photo = ImageTk.PhotoImage(im)
            self._photos.append(photo)
            return photo
        except Exception:
            return None

    def on_publish(self) -> None:
        try:
            res = version_service.publish(
                self.ctx.conn, self.menu_id, self.note_var.get(),
                serve_date=self.date_var.get(),
                meal_label=self.label_var.get(),
                title=self.title_var.get(),
                operator=self.ctx.operator)
        except ServiceError as exc:
            messagebox.showerror("无法发布", str(exc), parent=self)
            return
        if self.on_done:
            self.on_done()
        self.destroy()
        messagebox.showinfo(
            "发布成功",
            f"{res['menu_date']} {res['meal_label']} 已发布 v{res['version_no']}\n"
            "快照已固化，历史可在「推送历史」中回溯")
