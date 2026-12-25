"""菜品库：图片、描述、过敏原、配料表与成本回写。

配料表是连接库存域与菜单域的枢纽：
  单份成本 = Σ(净用量 ÷ 出成率 × 食材单价)
"""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core import repo
from core.errors import ServiceError
from core.services import catalog, images
from ui.dialogs.menu import PromptDialog
from ui.theme import FONT, PALETTE
from ui.widgets import (FlowBar, SearchCombo, autofit, button, clear, hline,
                        page_header, row_tags, scroll_container, table, toolbar)

try:                       # 无 Pillow 时降级为无图模式，功能不受影响
    from PIL import Image, ImageTk
    PIL_OK = True
except Exception:          # pragma: no cover
    PIL_OK = False

CATEGORIES = ["荤菜", "素菜", "半荤", "汤羹", "主食", "面点", "早点", "凉菜"]
LEFT_COLS = (("name", "菜品", 126, "w"), ("cost", "成本", 58, "e"),
             ("price", "售价", 58, "e"), ("margin", "毛利", 56, "e"))
RECIPE_COLS = (("ing", "食材", 130, "w"), ("net", "净用量", 80, "e"),
               ("unit", "单位", 55, "center"), ("yield", "出成率", 70, "e"),
               ("price", "单价", 75, "e"), ("line", "小计", 80, "e"))


class DishesPage(ttk.Frame):
    def __init__(self, master, ctx) -> None:
        super().__init__(master, padding=(22, 18, 22, 14))
        self.ctx = ctx
        self.current_id: int | None = None
        self._photo = None

        page_header(self, "菜品库",
                    "维护图片、描述与配料；配料表同时驱动库存扣减与食材需求换算")

        bar = toolbar(self)
        button(bar, "＋ 新建菜品", self.on_new, accent=True)
        button(bar, "保存修改", self.on_save)
        button(bar, "上传图片", self.on_upload)
        button(bar, "移除图片", self.on_remove_image)
        button(bar, "下架菜品", self.on_retire)
        button(bar, "毛利体检", self.on_margin_check)
        button(bar, "刷新", self.refresh)

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        # 左栏宽度固定：宽度若由内容决定，自动列宽每轮微调都会反过来改变左栏宽度，
        # 触发新的 Configure，最后变成死循环（点进菜品页会卡住）
        body.columnconfigure(0, minsize=340)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # ---------------- 左：菜品列表 ----------------
        left = ttk.Frame(body, style="Surface.TFrame", padding=(12, 12))
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        # 关掉「尺寸随内容变」：表格自动列宽每轮都会改请求宽度，
        # 若左栏跟着变就会互相触发 Configure，变成死循环
        left.grid_propagate(False)
        left.configure(width=340)
        ttk.Label(left, text="菜品列表", style="SurfaceH2.TLabel").pack(anchor="w")
        self.search = tk.StringVar()
        entry = ttk.Entry(left, textvariable=self.search, width=24)
        entry.pack(fill="x", pady=(8, 8))
        entry.bind("<KeyRelease>", lambda _e: self.refresh())
        # 走统一的 table()：自带细边框、状态色与「按容器高度定行数」，
        # 裸 Treeview 直接 expand 会把最后一行压掉小半截
        self._list_wrap, self.list = table(left, LEFT_COLS, height=16,
                                           xscroll=False)
        autofit(self._list_wrap, self.list, left)
        self.list.bind("<<TreeviewSelect>>", lambda _e: self.on_select())
        ttk.Label(left, text="成本随配料实时回写", style="SurfaceMuted.TLabel").pack(
            anchor="w", pady=(6, 0))

        # ---------------- 右：详情（可上下滚动，表格不再被压扁） ----------------
        right_outer, right, _rcanvas = scroll_container(
            body, bg=PALETTE["surface"], inner_style="Surface.TFrame")
        right_outer.grid(row=0, column=1, sticky="nsew")
        right.configure(padding=(18, 14))

        top = ttk.Frame(right, style="Surface.TFrame")
        top.pack(fill="x")
        holder = ttk.Frame(top, style="Surface.TFrame")
        holder.pack(side="left", padx=(0, 20))
        self.image_label = tk.Label(holder, text="暂无图片", width=18, height=9,
                                    bg="#EDF4F0", fg=PALETTE["muted"],
                                    font=(FONT, 9), relief="flat")
        self.image_label.pack()
        self.image_hint = ttk.Label(holder, text="建议 4:3，≤5MB",
                                    style="SurfaceMuted.TLabel")
        self.image_hint.pack(anchor="center", pady=(6, 0))

        form = ttk.Frame(top, style="Surface.TFrame")
        form.pack(side="left", fill="x", expand=True)

        self.name_var = tk.StringVar()
        self.category_var = tk.StringVar(value=CATEGORIES[0])
        self.price_var = tk.StringVar(value="0.00")
        self.allergen_var = tk.StringVar()
        self.desc_var = tk.StringVar()

        ttk.Label(form, text="菜名", style="Surface.TLabel").grid(
            row=0, column=0, sticky="e", padx=(0, 10), pady=6)
        ttk.Entry(form, textvariable=self.name_var, width=18).grid(
            row=0, column=1, sticky="w", pady=6)
        ttk.Label(form, text="分类", style="Surface.TLabel").grid(
            row=0, column=2, sticky="e", padx=(24, 10), pady=6)
        ttk.Combobox(form, textvariable=self.category_var, values=CATEGORIES,
                     state="readonly", width=10).grid(row=0, column=3, sticky="w", pady=6)

        ttk.Label(form, text="售价（元）", style="Surface.TLabel").grid(
            row=1, column=0, sticky="e", padx=(0, 10), pady=6)
        ttk.Entry(form, textvariable=self.price_var, width=16).grid(
            row=1, column=1, sticky="w", pady=6)
        ttk.Label(form, text="过敏原", style="Surface.TLabel").grid(
            row=1, column=2, sticky="e", padx=(24, 10), pady=6)
        ttk.Entry(form, textvariable=self.allergen_var, width=10).grid(
            row=1, column=3, sticky="w", pady=6)

        ttk.Label(form, text="描述", style="Surface.TLabel").grid(
            row=2, column=0, sticky="e", padx=(0, 10), pady=6)
        ttk.Entry(form, textvariable=self.desc_var, width=30).grid(
            row=2, column=1, columnspan=3, sticky="w", pady=6)

        # 右栏宽度有限，用 11pt 粗体 + 短文案，别让「毛利 64.4%」被右边缘切掉
        self.cost_banner = ttk.Label(form, text="请选择左侧菜品，或新建一道",
                                     style="Surface.TLabel",
                                     font=(FONT, 11, "bold"))
        self.cost_banner.grid(row=3, column=0, columnspan=4, sticky="w", pady=(10, 0))

        hline(right)

        recipe_head = ttk.Frame(right, style="Surface.TFrame")
        recipe_head.pack(fill="x")
        ttk.Label(recipe_head, text="配料表（单份用量）",
                  style="SurfaceH2.TLabel").pack(side="left")
        ttk.Label(recipe_head, text="单位与食材计量单位一致，如 kg 食材填 0.2",
                  style="SurfaceMuted.TLabel").pack(side="left", padx=10)

        addbar = FlowBar(right, style="Surface.TFrame", gap=8)
        addbar.pack(fill="x", pady=(8, 8))
        self.ing_combo = SearchCombo(addbar, width=20)
        addbar.add(self.ing_combo)
        addbar.add(ttk.Label(addbar, text="可输入关键字筛选",
                             style="SurfaceMuted.TLabel"))
        self.ing_map: dict[str, int] = {}
        addbar.add(ttk.Label(addbar, text="净用量", style="Surface.TLabel"))
        self.net_var = tk.StringVar(value="0.15")
        addbar.add(ttk.Entry(addbar, textvariable=self.net_var, width=8))
        addbar.add(ttk.Label(addbar, text="出成率", style="Surface.TLabel"))
        self.yield_var = tk.StringVar(value="1.0")
        addbar.add(ttk.Entry(addbar, textvariable=self.yield_var, width=6))
        addbar.add(ttk.Button(addbar, text="加入配料", style="Accent.TButton",
                              command=self.on_add_recipe))
        addbar.add(ttk.Button(addbar, text="移出", command=self.on_remove_recipe))

        wrap, self.recipe_tree = table(right, RECIPE_COLS, height=9, expand=False)

        self.recipe_note = ttk.Label(right, text="尚未维护配料，食材需求换算会漏掉这道菜",
                                     style="SurfaceMuted.TLabel")
        self.recipe_note.pack(anchor="w", pady=(6, 0))

        self.refresh()

    # ------------------------------------------------------------ 列表
    def refresh(self) -> None:
        conn = self.ctx.conn
        keyword = self.search.get().strip()
        rows = repo.list_dishes_full(conn)
        clear(self.list)
        for i, d in enumerate(rows):
            if keyword and keyword not in d["name"]:
                continue
            cost = float(d["cost"] or 0)
            price = float(d["sale_price"] or 0)
            if price <= 0:
                margin, tag = "未定价", "warn"
            elif cost >= price:
                margin, tag = "亏本", "danger"
            else:
                rate = (price - cost) / price
                margin = f"{rate * 100:.0f}%"
                tag = "warn" if rate < 0.45 else "ok" if rate >= 0.6 else ""
            self.list.insert("", "end", iid=str(d["id"]), values=(
                d["name"], f"{cost:.2f}", f"{price:.2f}", margin),
                tags=(tag,) if tag else row_tags(i))
        self._refresh_ingredients()
        if self.current_id and self.list.exists(str(self.current_id)):
            self.list.selection_set(str(self.current_id))
            self._show_dish(repo.get_dish(self.ctx.conn, self.current_id))
        elif self.list.get_children():          # 首次进入自动选中第一道菜
            first = self.list.get_children()[0]
            self.current_id = int(first)
            self.list.selection_set(first)
            self._show_dish(repo.get_dish(self.ctx.conn, int(first)))
        else:
            self.current_id = None
            self._show_dish(None)

    def _refresh_ingredients(self) -> None:
        self.ing_map = {}
        labels = []
        for ing in repo.list_ingredients(self.ctx.conn):
            label = f"{ing['name']}（{ing['unit']}）"
            self.ing_map[label] = int(ing["id"])
            labels.append(label)
        self.ing_combo.set_items(labels)
        if labels and self.ing_combo.value() not in self.ing_map:
            self.ing_combo.select(labels[0])

    def on_select(self) -> None:
        sel = self.list.selection()
        if not sel:
            return
        self.current_id = int(sel[0])
        self._show_dish(repo.get_dish(self.ctx.conn, self.current_id))

    # ------------------------------------------------------------ 详情
    def _show_dish(self, dish) -> None:
        if dish is None:
            self.name_var.set("")
            self.price_var.set("0.00")
            self.allergen_var.set("")
            self.desc_var.set("")
            self.cost_banner.configure(text="请选择左侧菜品，或新建一道")
            clear(self.recipe_tree)
            self._draw_image(None)
            return
        self.name_var.set(dish["name"])
        self.category_var.set(dish["category"])
        self.price_var.set(f"{dish['sale_price']:.2f}")
        self.allergen_var.set(dish["allergen_tags"])
        self.desc_var.set(dish["description"])
        self._draw_image(dish)
        self._refresh_recipe(dish)

    def _draw_image(self, dish) -> None:
        if dish is None or not dish["image_path"] or not PIL_OK:
            self._photo = None
            self.image_label.configure(image="", text="暂无图片" if dish is None
                                       else ("未安装 Pillow" if not PIL_OK else "暂无图片"),
                                       width=18, height=9)
            return
        path = images.find_thumbnail(self.ctx.media_dir, int(dish["id"]),
                                     dish["image_path"])
        if path is None:
            self._photo = None
            self.image_label.configure(image="", text="图片文件缺失", width=18, height=9)
            return
        try:
            im = Image.open(path)
            im.thumbnail((240, 180))
            self._photo = ImageTk.PhotoImage(im)
            self.image_label.configure(image=self._photo, text="", width=240, height=180)
        except Exception:
            self._photo = None
            self.image_label.configure(image="", text="图片无法读取", width=18, height=9)

    def _refresh_recipe(self, dish) -> None:
        conn = self.ctx.conn
        items = repo.list_recipe(conn, int(dish["id"]))
        clear(self.recipe_tree)
        for i, r in enumerate(items):
            self.recipe_tree.insert("", "end", iid=str(r["id"]), values=(
                r["ingredient_name"], f"{r['net_weight']:g}", r["unit"],
                f"{r['yield_rate']:g}", f"{r['current_price']:.2f}",
                f"{r['line_cost']:.2f}"), tags=row_tags(i))
        cost = repo.dish_cost(conn, int(dish["id"]))
        sale = float(dish["sale_price"])
        if sale > 0:
            margin = (sale - cost) / sale * 100
            self.cost_banner.configure(
                text=f"成本 {cost:.2f} 元  ·  售价 {sale:.2f} 元  ·  毛利 {margin:.1f}%")
        else:
            self.cost_banner.configure(text=f"成本 {cost:.2f} 元  ·  未设置售价")
        self.recipe_note.configure(
            text="尚未维护配料，食材需求换算会漏掉这道菜" if not items
            else f"共 {len(items)} 项配料，成本自动回写到菜品")

    # ------------------------------------------------------------ 动作
    def on_new(self) -> None:
        name = PromptDialog(self, "新建菜品", "菜品名称",
                            "建档后再补图片与配料").ask()
        if not name:
            return
        with self.ctx.conn:
            dish_id = repo.insert_dish(self.ctx.conn, name, CATEGORIES[0], 0.0)
        self.current_id = dish_id
        self.refresh()
        self.list.selection_set(str(dish_id))
        self.on_select()

    def _require(self):
        if self.current_id is None:
            messagebox.showinfo("未选择", "请先在左侧选择一道菜品", parent=self)
            return None
        dish = repo.get_dish(self.ctx.conn, self.current_id)
        if dish is None:
            messagebox.showerror("数据异常", "该菜品已不存在，请刷新", parent=self)
            return None
        return dish

    def on_save(self) -> None:
        dish = self._require()
        if dish is None:
            return
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("无法保存", "菜名不能为空", parent=self)
            return
        try:
            price = float(self.price_var.get())
            if price < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("无法保存", "售价必须是不小于 0 的数字", parent=self)
            return
        with self.ctx.conn:
            repo.update_dish(self.ctx.conn, int(dish["id"]), name,
                             self.category_var.get(), price,
                             self.allergen_var.get().strip(),
                             self.desc_var.get().strip())
            catalog.recalc(self.ctx.conn, int(dish["id"]))
        self.refresh()
        self._show_dish(repo.get_dish(self.ctx.conn, int(dish["id"])))
        messagebox.showinfo("已保存", "菜品信息与成本已更新", parent=self)

    def on_upload(self) -> None:
        dish = self._require()
        if dish is None:
            return
        if not PIL_OK:
            messagebox.showerror("无法上传", "未安装 Pillow", parent=self)
            return
        path = filedialog.askopenfilename(
            parent=self, title="选择菜品图片",
            filetypes=[("图片", "*.jpg *.jpeg *.png *.webp *.bmp"), ("全部", "*.*")])
        if not path:
            return
        try:
            rel, stat = images.save(self.ctx.media_dir, int(dish["id"]), path)
        except ServiceError as exc:
            messagebox.showerror("无法上传", str(exc), parent=self)
            return
        old = dish["image_path"]
        with self.ctx.conn:
            repo.set_dish_image(self.ctx.conn, int(dish["id"]), rel)
        if old and old != rel:
            images.remove(self.ctx.media_dir, int(dish["id"]), old)
        self._show_dish(repo.get_dish(self.ctx.conn, int(dish["id"])))
        messagebox.showinfo(
            "图片已处理",
            f"原图 {stat['before'] / 1024:.0f} KB → {stat['after'] / 1024:.0f} KB\n"
            f"压缩率 {stat['saved_pct']}%，尺寸 {stat['size'][0]}×{stat['size'][1]}",
            parent=self)

    def on_remove_image(self) -> None:
        dish = self._require()
        if dish is None or not dish["image_path"]:
            return
        if not messagebox.askyesno("确认", "移除这道菜的图片？", parent=self):
            return
        with self.ctx.conn:
            repo.set_dish_image(self.ctx.conn, int(dish["id"]), "")
        images.remove(self.ctx.media_dir, int(dish["id"]), dish["image_path"])
        self._show_dish(repo.get_dish(self.ctx.conn, int(dish["id"])))

    def on_margin_check(self) -> None:
        """毛利体检：亏本和毛利偏低的菜排前面，顺带给个建议售价。"""
        from core.services import smart
        from ui.dialogs.detail import show_table
        res = smart.dish_margins(self.ctx.conn)
        rows = []
        for row in res["rows"]:
            rows.append([
                row["name"], row["category"], f"{row['cost']:.2f}",
                f"{row['price']:.2f}",
                "—" if row["margin"] is None else f"{row['margin']:.1f}%",
                row["status"],
                "—" if not row["suggest_price"] else f"{row['suggest_price']:.2f}",
                f"{row['price'] - row['cost']:.2f}",
            ])
        counts = res["counts"]
        note = (f"目标毛利 {res['target'] * 100:.0f}% · 亏本 {counts.get('亏本', 0)} 道 · "
                f"偏低 {counts.get('偏低', 0)} 道 · 正常 {counts.get('正常', 0)} 道。"
                "建议售价按「成本 ÷ (1 − 目标毛利)」向上取到 0.5 元。")
        show_table(self, "菜品毛利体检", "按毛利率从低到高排，先处理亏本的",
                   [("name", "菜品", 150, "w"), ("cat", "分类", 70, "center"),
                    ("cost", "成本", 80, "e"), ("price", "售价", 80, "e"),
                    ("margin", "毛利率", 88, "e"), ("status", "状态", 80, "center"),
                    ("suggest", "建议售价", 96, "e"), ("profit", "单份毛利", 92, "e")],
                   rows, note=note, width=880)

    def on_retire(self) -> None:
        dish = self._require()
        if dish is None:
            return
        if not messagebox.askyesno("确认下架",
                                   f"下架「{dish['name']}」？历史菜单不受影响",
                                   parent=self):
            return
        with self.ctx.conn:
            repo.deactivate_dish(self.ctx.conn, int(dish["id"]))
        self.current_id = None
        self.refresh()
        self._show_dish(None)

    def on_add_recipe(self) -> None:
        dish = self._require()
        if dish is None:
            return
        label = self.ing_combo.value()
        ingredient_id = self.ing_map.get(label)
        if ingredient_id is None:
            messagebox.showinfo("未选择", "请选择一种食材", parent=self)
            return
        try:
            cost = catalog.add_item(self.ctx.conn, int(dish["id"]), ingredient_id,
                                    self.net_var.get(), self.yield_var.get())
        except ServiceError as exc:
            messagebox.showerror("无法加入", str(exc), parent=self)
            return
        self.refresh()
        self._show_dish(repo.get_dish(self.ctx.conn, int(dish["id"])))
        self.cost_banner.configure(text=f"单份成本 {cost:.2f} 元（已回写）")

    def on_remove_recipe(self) -> None:
        dish = self._require()
        if dish is None:
            return
        sel = self.recipe_tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请选择要移出的配料", parent=self)
            return
        catalog.remove_item(self.ctx.conn, int(sel[0]), int(dish["id"]))
        self.refresh()
        self._show_dish(repo.get_dish(self.ctx.conn, int(dish["id"])))
