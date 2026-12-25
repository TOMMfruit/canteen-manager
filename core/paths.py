"""数据目录解析：便携优先（exe 同级 data/），可用 CANTEEN_HOME 覆盖。

打包成 exe 之后 __file__ 指向 PyInstaller 的解包目录（_MEIPASS，只读，每次启动
重建），数据库放进去，关一次程序数据就没了。所以先判断有没有被冻进 exe：
是的话，一切以 exe 所在目录为根。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "CanteenManager"


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打出来的 exe 里。"""
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """程序所在目录：exe 同级（打包后）或工程根（源码运行）。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def project_root() -> Path:
    """工程根目录。保留这个名字，源码里的老调用不用改。"""
    return app_dir()


def data_root() -> Path:
    """数据根目录。CANTEEN_HOME > 程序同级 data/（便携模式）。

    程序被放到 Program Files 这类只读目录时，同级 data/ 写不进去（UAC 虚拟化也
    会让文件莫名消失），这时退到 %LOCALAPPDATA%\\CanteenManager\\data，保证能存。
    """
    env = os.environ.get("CANTEEN_HOME")
    if env:
        return Path(env)
    portable = app_dir() / "data"
    try:
        portable.mkdir(parents=True, exist_ok=True)
        probe = portable / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return portable
    except OSError:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        fallback = base / APP_NAME / "data"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def resource_path(*parts: str) -> Path:
    """只读资源（界面素材等）的路径，兼容源码运行与 exe 解包目录。"""
    base = Path(getattr(sys, "_MEIPASS", app_dir()))
    return base.joinpath(*parts)


class Ctx:
    """运行上下文：一处集中所有路径与连接，界面层只读。"""

    def __init__(self) -> None:
        root = data_root()
        self.root = root
        self.db_path = root / "canteen.db"
        self.media_dir = root / "media"
        self.backup_dir = root / "backup"
        self.log_dir = root / "logs"
        for d in (root, self.media_dir, self.backup_dir, self.log_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.conn = None  # 由 bootstrap 注入
        self.operator = "admin"

    def __repr__(self):  # 方便状态栏显示
        return f"<Ctx {self.db_path}>"
