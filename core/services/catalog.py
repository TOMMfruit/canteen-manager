"""菜品配料与成本：配料表是连接库存域与菜单域的枢纽。

单份成本 = Σ (净用量 ÷ 出成率 × 食材单价)
食材需求 = Σ (计划份数 × 净用量 ÷ 出成率)
"""
from __future__ import annotations

import math

from core import repo
from core.data import sysm
from core.errors import ServiceError


def _yield(value) -> float:
    try:
        y = float(value)
    except (TypeError, ValueError):
        raise ServiceError("出成率必须是数字")
    if not 0 < y <= 1:
        raise ServiceError("出成率应在 0~1 之间，例如 0.85 表示 1kg 毛料出 0.85kg 净料")
    return y


def add_item(conn, dish_id: int, ingredient_id: int, net_weight, yield_rate=1.0) -> float:
    try:
        net = float(net_weight)
    except (TypeError, ValueError):
        raise ServiceError("净用量必须是数字")
    if not math.isfinite(net):
        raise ServiceError("净用量必须是有限数字")
    if net <= 0:
        raise ServiceError("净用量必须大于 0")
    y = _yield(yield_rate)
    ing = repo.get_ingredient(conn, ingredient_id)
    if ing is None:
        raise ServiceError("食材不存在或已停用")
    with conn:
        repo.upsert_recipe(conn, dish_id, ingredient_id, net, y)
        cost = repo.apply_dish_cost(conn, dish_id)
    return cost


def remove_item(conn, recipe_id: int, dish_id: int) -> float:
    with conn:
        repo.delete_recipe(conn, recipe_id)
        cost = repo.apply_dish_cost(conn, dish_id)
    return cost


def recalc(conn, dish_id: int) -> float:
    with conn:
        return repo.apply_dish_cost(conn, dish_id)


def menu_demand(conn, menu_id: int) -> dict:
    """菜单驱动的食材需求：缺口为正表示需要采购。"""
    items = []
    for r in repo.menu_demand(conn, menu_id):
        demand = round(float(r["demand"]), 3)
        balance = round(float(r["balance"]), 3)
        gap = round(demand - balance, 3)
        items.append({
            "ingredient_id": int(r["ingredient_id"]),
            "name": r["name"],
            "unit": r["unit"],
            "demand": demand,
            "balance": balance,
            "gap": gap,
            "status": "缺口" if gap > 0 else ("持平" if abs(gap) < 1e-9 else "充足"),
        })
    missing = repo.dishes_without_recipe(conn, menu_id)
    return {
        "items": items,
        "missing": missing,
        "gap_count": sum(1 for x in items if x["gap"] > 0),
        "total_cost": 0.0,
    }


# ---------------------------------------------------------------- 档案补全
# 规格：按类别给一个能用的默认值，大件（米面油、整箱蛋奶）再单独写清楚。
# 有了规格，采购下单和验收才有「一袋 25kg」这种可对照的口径。
SPEC_BY_CATEGORY = {
    "蔬菜": "散装 · 按筐称重",
    "水果": "散装 · 按箱称重",
    "肉类": "冷鲜 · 分割称重",
    "水产": "冰鲜 · 去内脏",
    "米面粮油": "袋装",
    "调料": "瓶装 / 袋装",
    "干货": "袋装 · 干燥存放",
    "豆制品": "当日鲜制 · 冷藏",
    "蛋奶": "箱装 · 冷藏",
    "其他": "按件",
}
SPEC_OVERRIDE = {
    "大米": "25kg 袋装", "糯米": "25kg 袋装", "面粉": "25kg 袋装",
    "淀粉": "25kg 袋装", "小米": "5kg 袋装", "米粉": "5kg 袋装",
    "大豆油": "5L 桶装", "花生油": "5L 桶装", "调和油": "5L 桶装",
    "香油": "500ml 瓶装", "鸡蛋": "30 枚 / 箱", "鸭蛋": "30 枚 / 箱",
    "牛奶": "1L×12 盒 / 箱", "酸奶": "100g×24 杯 / 箱",
    "挂面": "1kg 袋装", "粉丝": "500g 袋装", "馄饨皮": "500g 袋装",
    "面包糠": "1kg 袋装", "猪肉": "冷鲜 · 分割称重",
    # 干货与鲜货混在同一类别里的，按实际形态单独写
    "虾皮": "袋装 · 干燥存放", "腐竹": "袋装 · 干燥存放",
    "鱼丸": "冷冻 · 500g 袋装",
    "姜": "散装 · 称重", "蒜": "散装 · 称重", "葱": "散装 · 称重",
}

# 过敏原判定：食堂常报的八类，加上面筋与芝麻。
# 只按**主要食材**匹配，酱油、豆瓣酱这类调味料里的微量大豆不标 ——
# 否则几乎每道菜都要挂「大豆」，标签就失去意义了。
ALLERGEN_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("蛋", ("鸡蛋", "鸭蛋", "蛋清", "蛋黄", "咸蛋", "皮蛋")),
    ("乳", ("牛奶", "酸奶", "奶油", "黄油", "奶酪", "炼乳")),
    ("虾", ("虾仁", "虾皮", "基围虾", "虾米")),
    ("蟹", ("蟹",)),
    ("贝类", ("鱿鱼", "墨鱼", "蛤蜊", "扇贝", "海参")),
    ("鱼", ("鱼",)),
    ("大豆", ("黄豆", "豆腐", "豆干", "豆皮", "千张", "腐竹", "豆浆", "豆豉")),
    ("花生", ("花生",)),
    ("坚果", ("核桃", "腰果", "杏仁", "松子")),
    ("芝麻", ("芝麻",)),
    ("面筋", ("面粉", "挂面", "馄饨皮", "面包糠")),
)
ALLERGEN_ORDER = [name for name, _ in ALLERGEN_RULES]


def guess_spec(name: str, category: str) -> str:
    return SPEC_OVERRIDE.get(name) or SPEC_BY_CATEGORY.get(category, "")


def guess_allergens(name: str) -> str:
    """按名字推过敏原标签。返回逗号分隔，空串表示不含常见过敏原。"""
    hits = [tag for tag, keys in ALLERGEN_RULES
            if any(key in name for key in keys)]
    # 鱿鱼、墨鱼名字里带「鱼」但不是鱼：已经判成贝类就不再重复挂「鱼」
    if "鱼" in hits and any(t in hits for t in ("贝类", "虾", "蟹")):
        hits.remove("鱼")
    return ",".join(dict.fromkeys(hits))


def backfill_profiles(conn, operator: str = "admin") -> dict:
    """补全食材档案：规格、过敏原，并据此刷新菜品过敏原标签。

    只填**空着的**字段，已经手工维护过的一律不动；
    菜品标签是「原有标签 ∪ 配料里的过敏原」，不会把人工标注吃掉。
    """
    rows = repo.all_(conn, """
        SELECT id, name, category, spec, allergen_tags FROM ingredient""")
    spec_n = allergen_n = 0
    with conn:
        for row in rows:
            name, category = str(row["name"]), str(row["category"])
            if not str(row["spec"] or "").strip():
                spec = guess_spec(name, category)
                if spec:
                    conn.execute("UPDATE ingredient SET spec = ? WHERE id = ?",
                                 (spec, int(row["id"])))
                    spec_n += 1
            if not str(row["allergen_tags"] or "").strip():
                tags = guess_allergens(name)
                if tags:
                    conn.execute("""
                        UPDATE ingredient SET allergen_tags = ?, is_allergen = 1
                        WHERE id = ?""", (tags, int(row["id"])))
                    allergen_n += 1

        # 菜品过敏原 = 配料表里所有食材的标签并集 + 原有标签
        dish_n = 0
        for row in repo.all_(conn, """
                SELECT d.id, d.allergen_tags,
                       GROUP_CONCAT(DISTINCT i.allergen_tags) AS tags
                FROM dish d
                JOIN recipe_item r ON r.dish_id = d.id
                JOIN ingredient i ON i.id = r.ingredient_id
                GROUP BY d.id"""):
            merged = set(filter(None, str(row["tags"] or "").split(",")))
            merged |= set(filter(None, str(row["allergen_tags"] or "").split(",")))
            if not merged:
                continue
            text = ",".join(sorted(merged, key=_allergen_rank))
            if text != str(row["allergen_tags"] or ""):
                conn.execute("UPDATE dish SET allergen_tags = ? WHERE id = ?",
                             (text, int(row["id"])))
                dish_n += 1
        if spec_n or allergen_n or dish_n:
            sysm.audit(conn, operator, "食材", "补全档案",
                       f"{spec_n + allergen_n} 项食材字段",
                       f"规格 {spec_n} · 过敏原 {allergen_n} · 菜品标签 {dish_n}")
    return {"spec": spec_n, "allergen": allergen_n, "dish": dish_n,
            "total": len(rows)}


def _allergen_rank(tag: str) -> tuple[int, str]:
    """按固定顺序排标签，同样的菜每次生成的字符串一致，便于比对。"""
    try:
        return (ALLERGEN_ORDER.index(tag), tag)
    except ValueError:
        return (len(ALLERGEN_ORDER), tag)
