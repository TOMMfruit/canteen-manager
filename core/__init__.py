"""业务内核：数据模型、仓储、服务、启动引导。与界面无关，可被任何前端复用。"""
from __future__ import annotations

from . import db, repo
from .paths import Ctx
from .services import seed as seed_service


def bootstrap(ctx: Ctx) -> Ctx:
    """建目录 → 连库 → 迁表 → 灌种子。返回注入了连接的上下文。"""
    conn = db.connect(ctx.db_path)
    created = db.migrate(conn)
    seed_service.seed(conn)
    ctx.conn = conn
    ctx.created = created  # type: ignore[attr-defined]
    return ctx


def shutdown(ctx: Ctx) -> None:
    if ctx.conn is not None:
        ctx.conn.close()
        ctx.conn = None
