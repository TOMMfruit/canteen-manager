"""数据导出与导入：整库热备份与恢复。

导出用 sqlite3 的在线备份 API（WAL 下也能拿到一致快照）；
导入先校验是不是本系统的库，再把当前库备份一份，最后替换并自动升级表结构。
"""
from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from core import db
from core.errors import ServiceError

REQUIRED_TABLES = {
    "ingredient", "stock_batch", "stock_transaction", "dish",
    "recipe_item", "menu", "menu_item", "menu_version",
}


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def export_database(conn: sqlite3.Connection, dest: Path) -> Path:
    """把当前库热备份到 dest（边用边导，不需要停程序）。"""
    dest = Path(dest)
    if dest.exists():
        raise ServiceError("目标文件已存在，请换个名字")
    dest.parent.mkdir(parents=True, exist_ok=True)
    target = sqlite3.connect(str(dest))
    try:
        conn.backup(target)
    finally:
        target.close()
    return dest


def inspect_database(path: Path) -> dict:
    """校验并读出概要信息，供导入前确认。"""
    path = Path(path)
    if not path.is_file():
        raise ServiceError(f"文件不存在：{path.name}")
    if path.suffix.lower() not in (".db", ".sqlite", ".sqlite3", ".bak"):
        raise ServiceError(f"{path.name} 不是数据库文件（需 .db）")
    try:
        probe = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise ServiceError(f"无法打开数据文件：{exc}")
    try:
        probe.row_factory = sqlite3.Row
        tables = {row[0] for row in probe.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        missing = REQUIRED_TABLES - tables
        if missing:
            raise ServiceError("不是本系统的数据文件（缺少表：" + "、".join(sorted(missing)) + "）")
        version = probe.execute("PRAGMA user_version").fetchone()[0]
        if version > db.SCHEMA_VERSION:
            raise ServiceError(f"该文件版本 v{version} 高于当前程序 v{db.SCHEMA_VERSION}，"
                               "请升级程序后再导入")
        stat = path.stat()
        return {
            "path": path,
            "name": path.name,
            "size": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
            "version": version,
            "ingredients": probe.execute("SELECT COUNT(*) FROM ingredient").fetchone()[0],
            "menus": probe.execute("SELECT COUNT(*) FROM menu").fetchone()[0],
            "transactions": probe.execute(
                "SELECT COUNT(*) FROM stock_transaction").fetchone()[0],
            "versions": probe.execute("SELECT COUNT(*) FROM menu_version").fetchone()[0],
        }
    except sqlite3.DatabaseError as exc:
        raise ServiceError(f"无法读取数据文件：{exc}")
    finally:
        probe.close()


def import_database(ctx, src: Path, make_backup: bool = False) -> dict:
    """用 src 替换当前数据库。

    make_backup=False（默认）时不自动备份当前库，由调用方在界面上让用户自己选。
    """
    src = Path(src)
    info = inspect_database(src)
    if ctx.db_path.exists() and src.resolve() == Path(ctx.db_path).resolve():
        raise ServiceError("源文件就是当前正在使用的数据库")

    backup_path = None
    if make_backup and ctx.db_path.exists():
        ctx.backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = ctx.backup_dir / f"before-import-{stamp()}.db"
        if ctx.conn is not None:
            export_database(ctx.conn, backup_path)
        else:
            shutil.copy2(ctx.db_path, backup_path)

    if ctx.conn is not None:
        ctx.conn.close()
        ctx.conn = None
    for suffix in ("-wal", "-shm"):
        side = Path(str(ctx.db_path) + suffix)
        if side.exists():
            side.unlink()
    shutil.copy2(src, ctx.db_path)

    conn = db.connect(ctx.db_path)
    db.migrate(conn)          # 老版本导出文件会在这里自动升级
    ctx.conn = conn
    return {"info": info, "backup": backup_path}


def list_exports(backup_dir: Path) -> list[dict]:
    """列出 backup/ 下已有的数据文件，供导入时直接挑。"""
    backup_dir = Path(backup_dir)
    if not backup_dir.is_dir():
        return []
    rows = []
    for path in sorted(backup_dir.glob("*.db"), key=lambda p: p.stat().st_mtime,
                       reverse=True):
        try:
            rows.append(inspect_database(path))
        except ServiceError:
            continue
    return rows
