"""输入校验：把所有「用户可能填错的东西」挡在服务层，界面只负责提示。

统一抛 ServiceError，界面拿 str(exc) 直接当提示语。
"""
from __future__ import annotations

import math
from datetime import date
from typing import Any, Iterable

from core.errors import ServiceError


def text(value: Any, label: str, *, required: bool = False, maxlen: int = 120,
         default: str = "") -> str:
    out = "" if value is None else str(value).strip()
    if not out:
        if required:
            raise ServiceError(f"{label}不能为空")
        return default
    if len(out) > maxlen:
        raise ServiceError(f"{label}不能超过 {maxlen} 个字")
    return out


def number(value: Any, label: str, *, required: bool = True, minimum: float = 0.0,
           maximum: float | None = None, default: float = 0.0,
           digits: int = 3) -> float:
    raw = "" if value is None else str(value).strip()
    if not raw:
        if required:
            raise ServiceError(f"{label}不能为空")
        return default
    try:
        num = float(raw)
    except ValueError:
        raise ServiceError(f"{label}必须是数字")
    if not math.isfinite(num):
        raise ServiceError(f"{label}必须是有限数字")
    if maximum is not None and num > maximum:
        raise ServiceError(f"{label}不能大于 {maximum}")
    if num < minimum:
        raise ServiceError(f"{label}不能小于 {minimum}")
    return round(num, digits)


def integer(value: Any, label: str, *, required: bool = True, minimum: int = 0,
            maximum: int | None = None, default: int = 0) -> int:
    num = number(value, label, required=required, minimum=minimum,
                 maximum=maximum, default=default, digits=0)
    return int(num)


def date_str(value: Any, label: str, *, required: bool = False,
             default: str = "") -> str:
    out = "" if value is None else str(value).strip()
    if not out:
        if required:
            raise ServiceError(f"{label}不能为空")
        return default
    try:
        date.fromisoformat(out)
    except ValueError:
        raise ServiceError(f"{label}格式应为 YYYY-MM-DD")
    return out


def datetime_str(value: Any, label: str, *, required: bool = False,
                 default: str = "") -> str:
    """接受 'YYYY-MM-DD HH:MM' / 'YYYY-MM-DD HH:MM:SS' / 'YYYY-MM-DD'。"""
    out = "" if value is None else str(value).strip()
    if not out:
        if required:
            raise ServiceError(f"{label}不能为空")
        return default
    for fmt_len in (10, 16, 19):
        part = out[:fmt_len]
        try:
            if fmt_len == 10:
                date.fromisoformat(part)
            else:
                from datetime import datetime
                datetime.fromisoformat(part)
        except ValueError:
            continue
        return part
    raise ServiceError(f"{label}格式应为 YYYY-MM-DD HH:MM")


def choice(value: Any, label: str, allowed: Iterable[str], *,
           required: bool = True, default: str | None = None) -> str:
    options = list(allowed)
    out = "" if value is None else str(value).strip()
    if not out:
        if default is not None:
            return default
        if required:
            raise ServiceError(f"{label}不能为空")
        return ""
    if out not in options:
        raise ServiceError(f"{label}只能取：{'、'.join(options)}")
    return out


def phone(value: Any, label: str = "联系电话") -> str:
    out = text(value, label, maxlen=30)
    if not out:
        return ""
    digits = "".join(ch for ch in out if ch.isdigit() or ch == "-")
    if len(digits.replace("-", "")) < 6:
        raise ServiceError(f"{label}格式不正确")
    return out


def flag(value: Any) -> int:
    """复选框 / 布尔 / 0-1 都归一成 0 或 1。"""
    if isinstance(value, str):
        return 1 if value.strip() in ("1", "是", "true", "True", "on", "Y", "y") else 0
    return 1 if value else 0
