"""启动入口。

用法：
    python main.py              # 正常启动
    python main.py --selftest   # 构建界面、刷新全部页面后自动退出（用于自检）
    python main.py --checkup    # 不开界面，直接做一次数据体检并打印结论
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback

from core import bootstrap, shutdown
from core.paths import Ctx, data_root
from core.services import selfcheck
from ui.app import App
from ui.theme import enable_dpi_awareness


def _ensure_streams() -> bool:
    """窗口模式的 exe 没有控制台，sys.stdout / sys.stderr 是 None，print 会直接
    抛 AttributeError。这里补一个日志文件兜底，顺便返回「是否真的没有控制台」。
    """
    if sys.stdout is not None and sys.stderr is not None:
        return False
    log_dir = data_root() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stream = open(log_dir / "run.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream
    return True


def _show_text(title: str, text: str) -> None:
    """没有控制台时，把体检结论弹出来，别让它只落在日志里。"""
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(title, text[:3000])
        root.destroy()
    except Exception:
        pass


def _excepthook(exc_type, exc, tb) -> None:
    traceback.print_exception(exc_type, exc, tb)
    try:
        from tkinter import messagebox
        messagebox.showerror("未处理的错误",
                             f"{exc_type.__name__}: {exc}\n\n详情见 data/logs/run.log")
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    silent = _ensure_streams()
    parser = argparse.ArgumentParser(description="校园餐厅食材与菜单管理系统（本地版）")
    parser.add_argument("--selftest", action="store_true",
                        help="构建界面并刷新全部页面后退出，不显示窗口")
    parser.add_argument("--checkup", action="store_true",
                        help="不开界面，跑一次综合体检并打印结论")
    parser.add_argument("--strict", action="store_true",
                        help="配合 --checkup：有「注意」项也按未通过返回")
    parser.add_argument("--page", default="dashboard",
                        help="启动时打开的页面，如 purchase/staff/food/reports")
    parser.add_argument("--no-login", action="store_true",
                        help="跳过登录直接进入（仅调试用，按管理员权限）")
    args = parser.parse_args(argv)

    sys.excepthook = _excepthook
    enable_dpi_awareness()          # 必须在创建 Tk() 之前，否则文字会被系统拉伸发虚

    ctx = Ctx()
    bootstrap(ctx)

    if args.checkup:                # 体检不需要界面，给脚本和定时任务用
        report = selfcheck.run(ctx.conn, strict=args.strict)
        text = selfcheck.render_text(report)
        print(text)
        print(f"[checkup] 数据库 {ctx.db_path}")
        if silent and not os.environ.get("CANTEEN_NO_DIALOG"):
            _show_text("数据体检", text)   # 双击 exe 带参数跑时，结论得看得见
        shutdown(ctx)
        return 0 if report["passed"] else 1

    print(f"[boot] 数据目录 {ctx.root}")
    print(f"[boot] 数据库   {ctx.db_path}")

    skip_login = args.selftest or args.no_login
    app = App(ctx, require_login=not skip_login)
    if app.cancelled:
        print("[boot] 用户取消登录")
        shutdown(ctx)
        return 0
    if args.page in app.pages and args.page != "dashboard":
        app.show(args.page)

    if args.selftest:
        app.withdraw()                      # 不弹窗，仅验证控件树可构建
        for key in list(app.pages):
            app.show(key)
        app.update_idletasks()
        app.update()
        print(f"[selftest] {len(app.pages)} 个页面刷新通过：" +
              "、".join(app.pages))
        app.destroy()
        shutdown(ctx)
        print("[selftest] OK")
        return 0

    try:
        app.mainloop()
    finally:
        shutdown(ctx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
