"""数据访问层（按业务域拆分）：只写 SQL，不含业务判断。

`core/repo.py` 继续承担库存与菜单域的老 SQL；本包承载需求文档新增的
员工、供应商采购、食品安全、系统管理各域，以及一批结构相近的子表。

分层约定：
    core/db.py        表结构与迁移
    core/data/*.py    SQL
    core/services/*   业务规则（校验、事务、审计）
    ui/*              界面
"""
from __future__ import annotations

from . import basis, food, generic, hr, supply, sysm

__all__ = ["basis", "food", "generic", "hr", "supply", "sysm"]
