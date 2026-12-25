"""通用表单弹窗：一套控件生成逻辑，服务所有新增/修改界面。

表单描述是纯数据（dict），所以：
    · 员工、供应商、采购单、字典项…… 都只是换一份字段清单
    · 子记录（健康证/培训/留样/消毒…）直接由 records.SPECS 生成，不重复写界面
校验交给服务层，弹窗只负责收集与回显错误，规则只有一处。
"""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import ttk
from typing import Any, Callable, Sequence

from ui.theme import FONT, PALETTE, SIZE_SMALL

# 字段类型
TEXT, MULTILINE, INT, NUMBER, DATE, CHOICE, FLAG, PASSWORD, ENTITY, READONLY = (
    "text", "multiline", "int", "number", "date", "choice", "flag", "password",
    "entity", "readonly")


def field(key: str, label: str, kind: str = TEXT, **kw: Any) -> dict[str, Any]:
    """构造一个字段描述，省得每处都写全量字典。"""
    out = {"key": key, "label": label, "kind": kind, "required": False,
           "options": [], "default": "", "hint": "", "width": 30}
    out.update(kw)
    return out


class FormDialog(tk.Toplevel):
    """模态表单窗：submit(values) 抛异常则不关闭，并把异常文本显示在底部。"""

    def __init__(self, parent, title: str, fields: Sequence[dict],
                 initial: dict[str, Any] | None = None,
                 submit: Callable[[dict[str, Any]], Any] | None = None,
                 subtitle: str = "", width: int = 480) -> None:
        super().__init__(parent)
        self.title(title)
        self.configure(bg=PALETTE["surface"])
        self.resizable(False, False)
        self.transient(parent)
        self._fields = list(fields)
        self._submit = submit
        self._vars: dict[str, Any] = {}
        self._widgets: dict[str, tk.Widget] = {}
        self.result: Any = None
        self._initial = dict(initial or {})

        wrap = ttk.Frame(self, style="Surface.TFrame", padding=(26, 22, 26, 18))
        wrap.pack(fill="both", expand=True)
        wrap.columnconfigure(1, weight=1)

        ttk.Label(wrap, text=title, style="SurfaceH2.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w")
        if subtitle:
            ttk.Label(wrap, text=subtitle, style="SurfaceMuted.TLabel",
                      wraplength=width - 60, justify="left").grid(
                row=1, column=0, columnspan=2, sticky="w", pady=(3, 10))
        else:
            ttk.Separator(wrap, orient="horizontal").grid(
                row=1, column=0, columnspan=2, sticky="ew", pady=(8, 10))

        row = 2
        for conf in self._fields:
            self._build_row(wrap, conf, row)
            row += 1

        self._error = tk.StringVar()
        ttk.Label(wrap, textvariable=self._error, style="Surface.TLabel",
                  foreground=PALETTE["danger"], wraplength=width - 60,
                  justify="left").grid(row=row, column=0, columnspan=2,
                                       sticky="w", pady=(8, 0))
        row += 1

        bar = ttk.Frame(wrap, style="Surface.TFrame")
        bar.grid(row=row, column=0, columnspan=2, sticky="e", pady=(14, 0))
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="right")
        self._ok = ttk.Button(bar, text="保存", style="Accent.TButton",
                              command=self.on_ok)
        self._ok.pack(side="right", padx=(0, 10))

        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Control-Return>", lambda _e: self.on_ok())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        self.update_idletasks()
        self._center(parent)
        self._focus_first()
        try:
            self.grab_set()
        except tk.TclError:
            pass

    # ---------------------------------------------------------- 布局
    def _build_row(self, parent, conf: dict, row: int) -> None:
        key, kind = conf["key"], conf["kind"]
        label = conf["label"] + (" *" if conf.get("required") else "")
        ttk.Label(parent, text=label, style="Surface.TLabel").grid(
            row=row, column=0, sticky="ne", padx=(0, 12), pady=6)

        box = ttk.Frame(parent, style="Surface.TFrame")
        box.grid(row=row, column=1, sticky="ew", pady=6)
        box.columnconfigure(0, weight=1)

        value = self._initial.get(key, conf.get("default", ""))

        if kind == READONLY:
            lab = ttk.Label(box, text=str(value or "—"), style="Surface.TLabel")
            lab.grid(row=0, column=0, sticky="w")
            self._vars[key] = tk.StringVar(value=str(value or ""))
            self._widgets[key] = lab
        elif kind == MULTILINE:
            text = tk.Text(box, height=3, width=conf.get("width", 30),
                           font=(FONT, 10), wrap="word", relief="solid", bd=1,
                           highlightthickness=0)
            text.insert("1.0", str(value or ""))
            text.grid(row=0, column=0, sticky="ew")
            self._vars[key] = text
            self._widgets[key] = text
        elif kind == CHOICE:
            var = tk.StringVar(value=str(value or (conf["options"][0]
                                                  if conf["options"] else "")))
            combo = ttk.Combobox(box, textvariable=var, values=list(conf["options"]),
                                 state="readonly", width=conf.get("width", 30))
            combo.grid(row=0, column=0, sticky="ew")
            self._vars[key] = var
            self._widgets[key] = combo
        elif kind == ENTITY:
            labels = [label_ for _id, label_ in conf["options"]]
            current = ""
            for item_id, item_label in conf["options"]:
                if str(item_id) == str(value):
                    current = item_label
            var = tk.StringVar(value=current)
            combo = ttk.Combobox(box, textvariable=var, values=labels,
                                 state="readonly", width=conf.get("width", 30))
            combo.grid(row=0, column=0, sticky="ew")
            self._vars[key] = var
            self._widgets[key] = combo
        elif kind == FLAG:
            var = tk.IntVar(value=1 if value else 0)
            ttk.Checkbutton(box, text=conf.get("hint") or "是", variable=var,
                            style="TCheckbutton").grid(row=0, column=0, sticky="w")
            self._vars[key] = var
            self._widgets[key] = box
        else:
            var = tk.StringVar(value="" if value is None else str(value))
            show = "•" if kind == PASSWORD else ""
            entry = ttk.Entry(box, textvariable=var, width=conf.get("width", 30),
                              show=show)
            entry.grid(row=0, column=0, sticky="ew")
            self._vars[key] = var
            self._widgets[key] = entry
            if kind == DATE:
                ttk.Button(box, text="今天", style="Small.TButton",
                           command=lambda v=var: v.set(date.today().isoformat())
                           ).grid(row=0, column=1, padx=(6, 0))

        hint = conf.get("hint") if kind != FLAG else ""
        if hint:
            ttk.Label(box, text=hint, style="SurfaceMuted.TLabel",
                      font=(FONT, SIZE_SMALL)).grid(
                row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

    def _center(self, parent) -> None:
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
        except tk.TclError:
            return
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = max(px + (pw - w) // 2, 20)
        y = max(py + (ph - h) // 3, 20)
        self.geometry(f"+{x}+{y}")

    def _focus_first(self) -> None:
        for conf in self._fields:
            widget = self._widgets.get(conf["key"])
            if conf["kind"] in (TEXT, NUMBER, INT, DATE, PASSWORD) and widget:
                widget.focus_set()
                return

    # ---------------------------------------------------------- 取值
    def values(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for conf in self._fields:
            key, kind = conf["key"], conf["kind"]
            var = self._vars[key]
            if kind == MULTILINE:
                out[key] = var.get("1.0", "end").strip()
            elif kind == FLAG:
                out[key] = int(var.get())
            elif kind == ENTITY:
                label = str(var.get()).strip()
                matched = [i for i, lab in conf["options"] if lab == label]
                out[key] = matched[0] if matched else (
                    self._initial.get(key) if not label else "")
            elif kind == READONLY:
                out[key] = var.get()
            else:
                out[key] = str(var.get()).strip()
        return out

    def set_error(self, text: str) -> None:
        self._error.set(text)

    def on_ok(self) -> None:
        values = self.values()
        if self._submit is None:
            self.result = values
            self.destroy()
            return
        try:
            self.result = self._submit(values)
        except Exception as exc:                   # 服务层抛的业务错误
            self.set_error(str(exc))
            return
        self.destroy()

    def show(self) -> Any:
        self.wait_window(self)
        return self.result


def ask_form(parent, title: str, fields: Sequence[dict],
             initial: dict | None = None, submit: Callable | None = None,
             subtitle: str = "", width: int = 480) -> Any:
    return FormDialog(parent, title, fields, initial=initial, submit=submit,
                      subtitle=subtitle, width=width).show()


# ---------------------------------------------------------------- 子记录
_SPEC_KIND = {"text": TEXT, "date": DATE, "datetime": TEXT, "number": NUMBER,
              "int": INT, "choice": CHOICE, "flag": FLAG}


def record_fields(key: str, conn=None) -> list[dict]:
    """把 records.SPECS 的字段规格翻译成表单描述。"""
    from core.services import records
    out: list[dict] = []
    for name, kind, label, opt in records.fields(key):
        conf = field(name, label, _SPEC_KIND.get(kind, TEXT),
                     required=bool(opt.get("required")),
                     options=list(opt.get("allowed", [])))
        if kind == "datetime":
            conf["hint"] = "格式 2026-01-31 08:00"
        if name == "ingredient_id":
            conf["kind"] = ENTITY
            conf["options"] = _ingredient_options(conn)
            conf["required"] = True
        if name == "meal_type" and conf["options"]:
            conf["options"] = [_meal_label(x) for x in conf["options"]]
        if name == "keep_hours":
            conf["hint"] = "餐饮规范要求不少于 48 小时"
        if name == "attach" or name == "attachment":
            conf["hint"] = "可填文件路径，用于登记证照扫描件"
        out.append(conf)
    return out


def _meal_label(code: str) -> str:
    return {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐",
            "snack": "加餐"}.get(code, code)


def record_values(key: str, values: dict) -> dict:
    """用餐次中文回填成代码，服务层只认代码。"""
    out = dict(values)
    code_field = None
    from core.services import records
    for name, kind, _label, opt in records.fields(key):
        if name == "meal_type":
            code_field = name
    if code_field and out.get(code_field):
        back = {"早餐": "breakfast", "午餐": "lunch", "晚餐": "dinner",
                "加餐": "snack"}
        out[code_field] = back.get(out[code_field], out[code_field])
    return out


def _ingredient_options(conn) -> list[tuple[int, str]]:
    if conn is None:
        return []
    rows = conn.execute("SELECT id, name, unit FROM ingredient "
                        "WHERE is_active = 1 ORDER BY name").fetchall()
    return [(int(r["id"]), f"{r['name']}（{r['unit']}）") for r in rows]


__all__ = ["FormDialog", "ask_form", "field", "record_fields", "record_values",
           "TEXT", "MULTILINE", "INT", "NUMBER", "DATE", "CHOICE", "FLAG",
           "PASSWORD", "ENTITY", "READONLY"]
