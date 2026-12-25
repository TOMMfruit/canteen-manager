"""预警：把散落在各域里的「快到期 / 快没货 / 逾期」汇总成一张待办清单。

需求文档要求「预警用定时任务生成待办或通知」，所以这里既是定时任务的执行体，
也可以由界面上的「立即扫描」触发。幂等：同一条对象重复扫描只更新不叠加。
"""
from __future__ import annotations

import sqlite3

from core.data import sysm

# 阈值集中在这里，改口径只改一处
CERT_DAYS = 30        # 健康证 / 供应商资质提前天数
EXPIRY_DAYS = 3       # 批次临期天数
LOW_STOCK = True      # 是否把「结存 < 安全库存」算预警


def refresh(conn: sqlite3.Connection, operator: str = "system") -> dict[str, int]:
    """全量重算预警池，返回各类型条数。"""
    alive: set[tuple[str, str, int]] = set()
    counts: dict[str, int] = {}

    def bump(kind: str) -> None:
        counts[kind] = counts.get(kind, 0) + 1

    with conn:
        # 1) 健康证
        for row in conn.execute("""
            SELECT c.id, c.cert_no, c.expire_date, e.name, e.emp_no, e.status,
                   CAST(julianday(c.expire_date)
                        - julianday(date('now','localtime')) AS INTEGER) AS days_left
            FROM health_cert c JOIN employee e ON e.id = c.employee_id
            WHERE e.status IN ('在职','调岗','离岗')
        """):
            left = int(row["days_left"])
            if left > CERT_DAYS:
                continue
            state = "已过期" if left < 0 else f"{left} 天后到期"
            sysm.upsert_alert(conn, "健康证",
                              f"{row['emp_no']} {row['name']}",
                              f"健康证（{row['cert_no'] or '无编号'}）{state}，"
                              f"有效期至 {row['expire_date']}",
                              ref_type="health_cert", ref_id=int(row["id"]),
                              due_date=row["expire_date"])
            alive.add(("健康证", "health_cert", int(row["id"])))
            bump("健康证")

        # 2) 供应商资质与合同
        for row in conn.execute("""
            SELECT c.id, c.cert_type, c.cert_no, c.expire_date, s.name,
                   CAST(julianday(c.expire_date)
                        - julianday(date('now','localtime')) AS INTEGER) AS days_left
            FROM supplier_cert c JOIN supplier s ON s.id = c.supplier_id
            WHERE s.is_active = 1
        """):
            left = int(row["days_left"])
            if left > CERT_DAYS:
                continue
            state = "已过期" if left < 0 else f"{left} 天后到期"
            sysm.upsert_alert(conn, "供应商资质",
                              f"{row['name']} · {row['cert_type']}",
                              f"{row['cert_no'] or '无证号'} {state}，"
                              f"有效期至 {row['expire_date']}",
                              ref_type="supplier_cert", ref_id=int(row["id"]),
                              due_date=row["expire_date"])
            alive.add(("供应商资质", "supplier_cert", int(row["id"])))
            bump("供应商资质")

        for row in conn.execute("""
            SELECT id, name, contract_no, contract_end,
                   CAST(julianday(contract_end)
                        - julianday(date('now','localtime')) AS INTEGER) AS days_left
            FROM supplier WHERE is_active = 1 AND contract_end IS NOT NULL
              AND contract_end <> ''
        """):
            left = int(row["days_left"])
            if left > CERT_DAYS:
                continue
            state = "已到期" if left < 0 else f"{left} 天后到期"
            sysm.upsert_alert(conn, "供应商资质",
                              f"{row['name']} · 合同",
                              f"合同 {row['contract_no'] or '（无编号）'} {state}",
                              ref_type="supplier_contract", ref_id=int(row["id"]),
                              due_date=row["contract_end"])
            alive.add(("供应商资质", "supplier_contract", int(row["id"])))
            bump("供应商资质")

        # 3) 批次保质期
        for row in conn.execute("""
            SELECT b.id, b.batch_no, b.remaining, b.expire_date, i.name, i.unit,
                   CAST(julianday(b.expire_date)
                        - julianday(date('now','localtime')) AS INTEGER) AS days_left
            FROM stock_batch b JOIN ingredient i ON i.id = b.ingredient_id
            WHERE b.remaining > 0 AND b.expire_date IS NOT NULL AND b.expire_date <> ''
        """):
            left = int(row["days_left"])
            if left > EXPIRY_DAYS:
                continue
            state = "已过期" if left < 0 else f"{left} 天后到期"
            sysm.upsert_alert(conn, "保质期",
                              f"{row['name']} · {row['batch_no']}",
                              f"批次余量 {row['remaining']}{row['unit']}，{state}，"
                              "请先出库或报损",
                              ref_type="batch", ref_id=int(row["id"]),
                              due_date=row["expire_date"])
            alive.add(("保质期", "batch", int(row["id"])))
            bump("保质期")

        # 4) 低库存
        if LOW_STOCK:
            for row in conn.execute("""
                SELECT i.id, i.name, i.unit, i.safety_stock,
                       ROUND(COALESCE((SELECT SUM(t.quantity) FROM stock_transaction t
                                       WHERE t.ingredient_id = i.id), 0), 3) AS balance
                FROM ingredient i WHERE i.is_active = 1
            """):
                balance = float(row["balance"])
                safety = float(row["safety_stock"])
                if balance >= safety:
                    continue
                sysm.upsert_alert(conn, "低库存", str(row["name"]),
                                  f"结存 {balance}{row['unit']} 低于安全库存 "
                                  f"{safety}{row['unit']}，建议补货",
                                  ref_type="ingredient", ref_id=int(row["id"]))
                alive.add(("低库存", "ingredient", int(row["id"])))
                bump("低库存")

        # 5) 采购订单逾期未收货
        for row in conn.execute("""
            SELECT o.id, o.po_no, o.expect_date, s.name,
                   CAST(julianday(date('now','localtime'))
                        - julianday(o.expect_date) AS INTEGER) AS overdue
            FROM purchase_order o JOIN supplier s ON s.id = o.supplier_id
            WHERE o.status IN ('待收货','部分收货')
              AND o.expect_date IS NOT NULL AND o.expect_date <> ''
        """):
            if int(row["overdue"]) <= 0:
                continue
            sysm.upsert_alert(conn, "采购逾期", f"{row['po_no']} · {row['name']}",
                              f"预计到货 {row['expect_date']}，已逾期 "
                              f"{int(row['overdue'])} 天未收齐",
                              ref_type="order", ref_id=int(row["id"]),
                              due_date=row["expect_date"])
            alive.add(("采购逾期", "order", int(row["id"])))
            bump("采购逾期")

        # 6) 自查整改超期
        for row in conn.execute("""
            SELECT id, check_date, scope, issue, deadline, result,
                   CAST(julianday(date('now','localtime'))
                        - julianday(deadline) AS INTEGER) AS overdue
            FROM food_selfcheck
            WHERE result = '待整改' AND deadline IS NOT NULL AND deadline <> ''
        """):
            if int(row["overdue"]) <= 0:
                continue
            sysm.upsert_alert(conn, "整改超期", f"{row['check_date']} · {row['scope']}",
                              f"{row['issue']}（整改期限 {row['deadline']}，"
                              f"超期 {int(row['overdue'])} 天）",
                              ref_type="selfcheck", ref_id=int(row["id"]),
                              due_date=row["deadline"])
            alive.add(("整改超期", "selfcheck", int(row["id"])))
            bump("整改超期")

        sysm.purge_stale_alerts(conn, alive)
        sysm.touch_task(conn, "alert", f"扫描完成：{sum(counts.values())} 条待处理")
    return counts


def snapshot(conn: sqlite3.Connection) -> dict[str, int]:
    out = {kind: 0 for kind in sysm.ALERT_KINDS}
    for row in sysm.alert_summary(conn):
        out[str(row["kind"])] = int(out.get(str(row["kind"]), 0)) + int(row["total"])
    out["total"] = sum(v for k, v in out.items() if k != "total")
    return out


def open_count(conn: sqlite3.Connection) -> int:
    return sysm.open_alerts(conn)
