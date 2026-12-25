"""系统体检：把「数据对不对、生意划不划算、有没有待办堆积」合成一份结论。

这是程序内建能力，三个地方共用同一份判定：
  · 界面「数据自检 → 综合体检」把结果画成一页报告
  · 命令行 ``main.py --checkup`` 把结果打印出来（可进脚本/定时任务）
  · 单元测试直接断言 ``run()`` 的结论

每条检查都返回固定的结构，界面和命令行只负责展示，不再各写一套 SQL：

    {"group": "数据完整性", "label": "批次余量 vs 流水",
     "level": "ok" | "warn" | "error", "detail": "...", "advice": "..."}

level 的含义：
    ok     正常
    warn   能继续用，但建议处理（例如菜品缺配料表）
    error  数据/结构有问题，必须先修（例如余量与流水对不上）
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from core import repo
from core.services import inventory, smart

LEVEL_TEXT = {"ok": "正常", "warn": "注意", "error": "异常"}
GROUPS = ("数据完整性", "业务健康", "运营待办")

# 扣分权重：一条 error 扣 20，一条 warn 扣 5，最低 0 分
PENALTY = {"error": 20, "warn": 5, "ok": 0}


def _item(group: str, label: str, level: str, detail: str,
          advice: str = "") -> dict:
    return {"group": group, "label": label, "level": level,
            "detail": detail, "advice": advice}


# ------------------------------------------------------------------ 数据完整性
def _check_basic(conn) -> list[dict]:
    n_ing = conn.execute(
        "SELECT COUNT(*) FROM ingredient WHERE is_active = 1").fetchone()[0]
    n_dish = conn.execute(
        "SELECT COUNT(*) FROM dish WHERE is_active = 1").fetchone()[0]
    n_menu = conn.execute("SELECT COUNT(*) FROM menu").fetchone()[0]
    ok = n_ing > 0 and n_dish > 0
    return [_item(
        "数据完整性", "基础数据量", "ok" if ok else "error",
        f"食材 {n_ing} 种 · 菜品 {n_dish} 道 · 菜单 {n_menu} 张",
        "" if ok else "空库：正常启动一次系统会自动铺演示数据")]


def _check_consistency(conn) -> list[dict]:
    """批次余量必须等于流水之和，这是全系统最容易出错的地方。"""
    issues = inventory.verify_consistency(conn)
    errors = [i for i in issues if i["level"] == "错误"]
    warns = [i for i in issues if i["level"] != "错误"]
    level = "error" if errors else ("warn" if warns else "ok")
    detail = ("批次余量与流水完全一致" if not issues else
              f"错误 {len(errors)} 项 / 提醒 {len(warns)} 项："
              + "；".join(f"{i['ingredient']}（{i['message']}）" for i in issues[:3]))
    return [_item("数据完整性", "批次余量 vs 流水", level, detail,
                  "点「一键修复」按流水重算批次余量" if issues else "")]


def _check_foreign_key(conn) -> list[dict]:
    rows = conn.execute("PRAGMA foreign_key_check").fetchall()
    return [_item("数据完整性", "外键完整性", "ok" if not rows else "error",
                  "无悬空引用" if not rows else f"{len(rows)} 处引用了不存在的记录",
                  "" if not rows else "建议用最近的备份还原，不要手工改库")]


def _check_triggers(conn) -> list[dict]:
    names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    need = {"trg_tx_no_update", "trg_tx_no_delete"}
    missing = need - names
    return [_item("数据完整性", "流水防改保护", "ok" if not missing else "error",
                  f"{len(names)} 个触发器就位" if not missing
                  else "缺少 " + "、".join(sorted(missing)),
                  "" if not missing else "重启系统会自动补建；仍缺说明库结构被改过")]


# ------------------------------------------------------------------ 业务健康
def _check_margins(conn) -> list[dict]:
    data = smart.dish_margins(conn)
    c = data["counts"]
    loss = c.get("亏本", 0)
    no_recipe = c.get("缺配料表", 0)
    level = "error" if loss else ("warn" if no_recipe else "ok")
    detail = (f"亏本 {loss} 道 · 毛利偏低 {c.get('偏低', 0)} 道 · "
              f"正常 {c.get('正常', 0)} 道 · 缺配料表 {no_recipe} 道")
    if loss:
        names = "、".join(r["name"] for r in data["rows"]
                         if r["status"] == "亏本")[:60]
        detail += f"　（{names}）"
        advice = "打开「菜品库 → 毛利体检」，按建议售价调整或改配方"
    elif no_recipe:
        advice = "缺配料表的菜算不出成本，先补齐配料再定价"
    else:
        advice = ""
    return [_item("业务健康", "菜品成本与毛利", level, detail, advice)]


def _check_stock(conn) -> list[dict]:
    limit = (date.today() + timedelta(days=3)).isoformat()
    out = {"缺货": 0, "偏低": 0, "临期": 0}
    for r in repo.list_ingredients(conn):       # 结存是流水求和，不在 ingredient 表里
        bal, safety = float(r["balance"]), float(r["safety_stock"])
        nearest = r["nearest_expire"]
        state = inventory.status_of(bal, safety, bool(nearest) and nearest <= limit)
        if state == "缺货":
            out["缺货"] += 1
        elif state == "偏低":
            out["偏低"] += 1
        if nearest and nearest <= limit:
            out["临期"] += 1
    level = "warn" if out["缺货"] else "ok"
    return [_item(
        "业务健康", "库存水位", level,
        f"缺货 {out['缺货']} 种 · 低于安全库存 {out['偏低']} 种 · "
        f"3 天内到期 {out['临期']} 批",
        "缺货的先看「采购申请 → 采购建议」，临期的优先排进菜单" if level != "ok" else "")]


# ------------------------------------------------------------------ 运营待办
def _check_alerts(conn) -> list[dict]:
    rows = conn.execute("""
        SELECT kind, COUNT(*) AS n FROM alert WHERE status = '待处理'
        GROUP BY kind ORDER BY n DESC""").fetchall()
    total = sum(r["n"] for r in rows)
    detail = ("没有待处理事项" if not rows else
              f"{total} 条待处理：" + " / ".join(f"{r['kind']} {r['n']}" for r in rows))
    return [_item("运营待办", "待办预警", "ok", detail,
                  "到「预警待办」逐条处理" if rows else "")]


def _check_menus(conn) -> list[dict]:
    """菜单有没有人排、排了有没有发布，是食堂管理最容易被问到的两件事。"""
    today = date.today().isoformat()
    future = conn.execute(
        "SELECT COUNT(*) FROM menu WHERE menu_date >= ?", (today,)).fetchone()[0]
    draft = conn.execute(
        "SELECT COUNT(*) FROM menu WHERE status = '草稿'").fetchone()[0]
    level = "warn" if future == 0 else "ok"
    return [_item(
        "运营待办", "菜单排期", level,
        f"今天及以后 {future} 张 · 其中草稿 {draft} 张",
        "未来没有菜单：用「菜单与版本 → 智能配餐」先生成草案" if not future else
        ("草稿记得发布，发布后才进入留样与追溯" if draft else ""))]


CHECKS = (
    ("数据完整性", (_check_basic, _check_consistency, _check_foreign_key,
                    _check_triggers)),
    ("业务健康", (_check_margins, _check_stock)),
    ("运营待办", (_check_alerts, _check_menus)),
)


# ------------------------------------------------------------------ 对外接口
def run(conn, strict: bool = False) -> dict:
    """跑完全部检查，返回可直接展示的报告。"""
    items: list[dict] = []
    broken: list[str] = []
    for group, fns in CHECKS:
        for fn in fns:
            try:
                items.extend(fn(conn))
            except sqlite3.Error as exc:       # 表结构被改坏也要给结论，不能崩
                broken.append(fn.__name__)
                items.append(_item(group, fn.__name__, "error",
                                   f"检查失败：{exc}", "数据库结构异常，建议还原备份"))

    counts = {"ok": 0, "warn": 0, "error": 0}
    for it in items:
        counts[it["level"]] = counts.get(it["level"], 0) + 1

    score = max(0, 100 - sum(PENALTY[i["level"]] for i in items))
    if counts["error"]:
        verdict, level = "有异常待处理", "error"
    elif counts["warn"]:
        verdict, level = "基本正常，有可优化项", "warn"
    else:
        verdict, level = "全部正常", "ok"

    notes = [i for i in items if i["level"] != "ok"]
    if level == "ok":
        summary = (f"{len(items)} 项检查全部通过，数据自洽，可以放心使用。")
    elif level == "warn":
        summary = (f"{len(items)} 项检查中 {counts['warn']} 项值得关注："
                   + "、".join(i["label"] for i in notes) + "。不影响正常使用。")
    else:
        summary = (f"{counts['error']} 项必须先处理："
                   + "、".join(i["label"] for i in items if i["level"] == "error")
                   + "。处理后重新体检即可。")

    return {
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "items": items, "counts": counts, "score": score,
        "verdict": verdict, "level": level, "summary": summary,
        "passed": counts["error"] == 0 and (not strict or counts["warn"] == 0),
        "broken": broken,
    }


def fix_consistency(conn) -> int:
    """按流水重算全部批次余量，返回修正的批次数。"""
    fixed = 0
    with conn:
        for b in repo.all_(conn, "SELECT id, remaining FROM stock_batch"):
            row = conn.execute(
                "SELECT COALESCE(SUM(quantity), 0) AS s FROM stock_transaction "
                "WHERE batch_id = ?", (b["id"],)).fetchone()
            want = round(float(row["s"]), 3)
            if abs(want - float(b["remaining"])) > 1e-6:
                conn.execute("UPDATE stock_batch SET remaining = ? WHERE id = ?",
                             (want, b["id"]))
                fixed += 1
    return fixed


def render_text(report: dict) -> str:
    """命令行/导出用：等宽对齐的纯文本报告。"""
    def width(text: str) -> int:
        return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)

    def pad(text: str, cols: int) -> str:
        return text + " " * max(1, cols - width(text))

    lines = ["=" * 66,
             "  饭堂管理系统 · 综合体检",
             f"  时间 {report['checked_at']}　得分 {report['score']} 分",
             "=" * 66]
    group = ""
    for it in report["items"]:
        if it["group"] != group:
            group = it["group"]
            lines.append(f"  [{group}]")
        lines.append("   " + pad(it["label"], 18)
                     + pad(LEVEL_TEXT[it["level"]], 6) + it["detail"])
        if it["advice"]:
            lines.append(" " * 5 + "→ " + it["advice"])
    lines.append("-" * 66)
    c = report["counts"]
    lines.append(f"  正常 {c['ok']} · 注意 {c['warn']} · 异常 {c['error']}")
    lines.append(f"  结论：{report['verdict']}　{report['summary']}")
    lines.append("=" * 66)
    return "\n".join(lines)
