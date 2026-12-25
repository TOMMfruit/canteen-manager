"""智能决策：菜单推荐、采购建议、毛利体检。

三条能力都只**读**业务数据算出建议，落库由调用方显式确认（`apply_menu_plan`
/ `create_request_from_suggestions`），避免系统悄悄改业务数据。

算库存时用「虚拟结存」——草案里每排一道菜就扣掉它的用量，
这样同一天连排两道都用五花肉的菜会被自动压低分，不用事后再返工。
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from core import repo
from core.data import finance as fin
from core.errors import ServiceError

# 每餐的品类结构：早餐两样早点 + 一样面点；正餐一主食、一荤、一半荤、一素、一汤
SLOT_TEMPLATE: dict[str, list[tuple[str, int]]] = {
    "breakfast": [("早点", 2), ("面点", 1)],
    "lunch": [("主食", 1), ("荤菜", 1), ("半荤", 1), ("素菜", 1), ("汤羹", 1)],
    "dinner": [("主食", 1), ("荤菜", 1), ("半荤", 1), ("素菜", 1), ("汤羹", 1)],
}

MEAL_LABEL = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}
WEEKDAY = "一二三四五六日"
DEFAULT_PORTIONS = {"breakfast": 320, "lunch": 320, "dinner": 260}

# 毛利体检的分档
MARGIN_TARGET = 0.60          # 食堂常用目标：材料成本占售价 40%
MARGIN_WARN = 0.45            # 低于此线标黄


# ---------------------------------------------------------------- 内部工具
def _rows(conn, sql, params=()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, tuple(params))]


def _stock_map(conn) -> dict[int, float]:
    """配料 -> 当前结存（按批次剩余汇总，和台账口径一致）。"""
    rows = _rows(conn, """
        SELECT ingredient_id, COALESCE(SUM(remaining), 0) AS qty
        FROM stock_batch GROUP BY ingredient_id""")
    return {int(r["ingredient_id"]): float(r["qty"]) for r in rows}


def _expiring_map(conn, days: int = 3) -> dict[int, float]:
    """配料 -> 临期批次剩余量。排菜时优先用掉，减少报损。"""
    rows = _rows(conn, """
        SELECT ingredient_id, COALESCE(SUM(remaining), 0) AS qty
        FROM stock_batch
        WHERE remaining > 0 AND expire_date IS NOT NULL
          AND expire_date <= date('now', ?)
        GROUP BY ingredient_id""", (f"+{days} day",))
    return {int(r["ingredient_id"]): float(r["qty"]) for r in rows}


def _dish_pool(conn) -> dict[str, list[dict]]:
    """在售且有配料表的菜品，按分类分组。没有配料表的菜算不出成本，不参与推荐。"""
    dishes = _rows(conn, """
        SELECT d.id, d.name, d.category, d.sale_price,
               ROUND(COALESCE(d.cost_price, 0), 2) AS cost,
               (SELECT COUNT(*) FROM recipe_item r WHERE r.dish_id = d.id) AS recipe_count
        FROM dish d WHERE d.is_active = 1 ORDER BY d.id""")
    items = _rows(conn, """
        SELECT ri.dish_id, ri.ingredient_id,
               ri.net_weight * 1.0 / MAX(ri.yield_rate, 0.01) AS unit_need
        FROM recipe_item ri""")
    needs: dict[int, dict[int, float]] = {}
    for row in items:
        needs.setdefault(int(row["dish_id"]), {})[int(row["ingredient_id"])] = \
            float(row["unit_need"])

    pool: dict[str, list[dict]] = {}
    for dish in dishes:
        did = int(dish["id"])
        if int(dish["recipe_count"]) <= 0 or did not in needs:
            continue
        dish["id"] = did
        dish["need"] = needs[did]
        pool.setdefault(dish["category"], []).append(dish)
    return pool


def _recent_dishes(conn, days: int) -> set[int]:
    rows = _rows(conn, """
        SELECT DISTINCT mi.dish_id FROM menu_item mi
        JOIN menu m ON m.id = mi.menu_id
        WHERE m.menu_date BETWEEN date('now', ?) AND date('now', ?)""",
                 (f"-{days} day", f"+{days} day"))
    return {int(r["dish_id"]) for r in rows}


def _need_total(dish: dict, portions: int) -> dict[int, float]:
    return {gid: qty * portions for gid, qty in dish["need"].items()}


def _score(dish: dict, stock: dict[int, float], expiring: dict[int, float],
           portions: int, target_cost: float | None,
           slot_category: str | None = None,
           pop: dict[int, float] | None = None) -> float:
    """越高越值得排。库存够、能吃掉临期货、成本贴近目标、售价有毛利的赢。

    pop 是近 30 天各菜的销量热度（0~1），卖得动的菜优先排：
    学生爱吃的排上去才不剩菜，剩下的才是真浪费。
    """
    need = _need_total(dish, portions)
    score = 0.0

    # 配菜场景的主食优先纯主食：炒饭、盖饭这类「一份顶一餐」的留给单点窗口
    if slot_category == "主食" and len(dish["need"]) > 2:
        score -= 25.0

    # 库存满足度：主料按最紧缺那样算（缺一样就整道菜打折），
    # 但 5 克以下的调料（盐、花椒这类）不参与卡脖子判定——
    # 库房偶尔没盐不该让整道菜排不出来。
    ratios = []
    gating = []
    for gid, qty in need.items():
        if qty <= 0:
            continue
        ratio = min(1.0, stock.get(gid, 0.0) / qty)
        ratios.append(ratio)
        if dish["need"].get(gid, 0.0) >= 0.005:
            gating.append(ratio)
    if ratios:
        score += 45.0 * (sum(ratios) / len(ratios))
        score += 20.0 * min(gating or ratios)     # 主料里的短板单独加权
    else:
        score += 30.0

    # 临期利用：这道菜能吃掉多少临期货，按占比给分（最多 15 分）
    if expiring:
        hit = sum(min(qty, expiring.get(gid, 0.0)) for gid, qty in need.items())
        total = sum(need.values()) or 1.0
        score += 15.0 * min(1.0, hit / total)

    # 成本：低于目标成本不惩罚，超了按超出比例扣分
    cost = float(dish["cost"])
    if target_cost and target_cost > 0 and cost > target_cost:
        score -= 40.0 * min(1.0, (cost - target_cost) / target_cost)

    # 毛利太低（卖价撑不住成本）直接降权，避免推荐亏本菜
    price = float(dish["sale_price"])
    if price <= 0:
        score -= 30.0
    elif cost >= price:
        score -= 60.0
    else:
        score += 10.0 * ((price - cost) / price)

    # 人气：近 30 天卖得动的菜加最多 12 分，卖不动的轻扣 4 分（不封杀，留机会）
    if pop:
        heat = pop.get(int(dish["id"]), 0.0)
        if heat > 0:
            score += 12.0 * min(1.0, heat)
        elif pop:                       # 有销量数据但这道菜是零，说明确实没人点
            score -= 4.0

    return score


def _popularity(conn, days: int = 30) -> dict[int, float]:
    """菜品热度：近 N 天销量归一化到 0~1，最高那道菜是 1。"""
    data = fin.dish_popularity(conn, days)
    if not data:
        return {}
    top = max(v["portions"] for v in data.values()) or 1.0
    return {did: min(1.0, v["portions"] / top) for did, v in data.items()}


def _pick(candidates: list[dict], stock, expiring, portions, target_cost,
          slot_category: str | None = None,
          pop: dict[int, float] | None = None) -> dict | None:
    if not candidates:
        return None
    ranked = sorted(candidates,
                    key=lambda d: (-_score(d, stock, expiring, portions,
                                           target_cost, slot_category, pop),
                                   d["id"]))
    return ranked[0]


def _consume(stock: dict[int, float], dish: dict, portions: int) -> None:
    for gid, qty in _need_total(dish, portions).items():
        stock[gid] = max(0.0, stock.get(gid, 0.0) - qty)


# ---------------------------------------------------------------- 菜单推荐
def suggest_menu(conn, start: str | date | None = None, days: int = 3,
                 meals: tuple[str, ...] = ("lunch", "dinner"),
                 portions: dict[str, int] | None = None,
                 target_cost: float | None = None,
                 avoid_days: int = 7) -> dict:
    """按库存、临期、成本、不重样，生成一份可直接落库的菜单草案。

    target_cost 是「单份材料成本上限」，None 表示不限制。
    """
    if days < 1 or days > 14:
        raise ServiceError("配餐天数请填 1 ~ 14 天")
    meals = tuple(m for m in meals if m in SLOT_TEMPLATE)
    if not meals:
        raise ServiceError("至少要选一个餐次")

    start_date = (start if isinstance(start, date)
                  else date.fromisoformat(start) if start else date.today())
    portions = {**DEFAULT_PORTIONS, **(portions or {})}
    pool = _dish_pool(conn)
    if not pool:
        raise ServiceError("菜品库里没有维护配料表的菜品，无法配餐")

    stock = _stock_map(conn)
    expiring = _expiring_map(conn)
    recent = _recent_dishes(conn, avoid_days)
    pop = _popularity(conn, 30)          # 近 30 天销量热度，卖得动的优先排

    used: set[int] = set()           # 本草案内已用过的菜，保证不重样
    plan_days = []
    for offset in range(days):
        day = start_date + timedelta(days=offset)
        day_meals = []
        for meal in meals:
            p = int(portions.get(meal, 300))
            items = []
            for category, count in SLOT_TEMPLATE[meal]:
                for _ in range(count):
                    # 主食（米饭、馒头）餐餐都要，不参与「不重样」轮换；
                    # 其余品类尽量躲开近几天上过的和本草案里已排的。
                    repeatable = category == "主食"
                    if repeatable:
                        fresh = pool.get(category, [])
                    else:
                        fresh = [d for d in pool.get(category, [])
                                 if d["id"] not in used and d["id"] not in recent]
                        if not fresh:                   # 放宽到「本草案没重复」
                            fresh = [d for d in pool.get(category, [])
                                     if d["id"] not in used]
                        if not fresh:                   # 再放宽：允许本餐重复
                            fresh = pool.get(category, [])
                    dish = _pick(fresh, stock, expiring, p, target_cost, category, pop)
                    if dish is None:
                        continue
                    if not repeatable:
                        used.add(dish["id"])
                    _consume(stock, dish, p)
                    items.append({
                        "dish_id": dish["id"], "name": dish["name"],
                        "category": category, "portions": p,
                        "cost": round(float(dish["cost"]), 2),
                        "price": round(float(dish["sale_price"]), 2),
                        "heat": round(pop.get(dish["id"], 0.0), 2),
                    })
            if items:
                day_meals.append({
                    "meal": meal, "label": MEAL_LABEL.get(meal, meal),
                    "items": items,
                    "cost": round(sum(i["cost"] for i in items), 2),
                })
        plan_days.append({
            "date": day.isoformat(),
            "weekday": "周" + WEEKDAY[day.weekday()],
            "meals": day_meals,
        })

    summary = _plan_summary(plan_days, stock)
    return {"start": start_date.isoformat(), "days": plan_days,
            "summary": summary, "target_cost": target_cost}


def _plan_summary(plan_days: list[dict], stock: dict[int, float]) -> dict:
    dish_count = sum(len(m["items"]) for d in plan_days for m in d["meals"])
    by_category: dict[str, int] = {}
    for day in plan_days:
        for meal in day["meals"]:
            for item in meal["items"]:
                by_category[item["category"]] = by_category.get(item["category"], 0) + 1
    meal_costs = [m["cost"] for d in plan_days for m in d["meals"]]
    # 排完之后仍然见底的料，提示采购
    short = [gid for gid, qty in stock.items() if qty <= 0.001]
    return {
        "dish_count": dish_count,
        "meal_count": len(meal_costs),
        "avg_meal_cost": round(sum(meal_costs) / len(meal_costs), 2) if meal_costs else 0,
        "by_category": by_category,
        "shortage_count": len(short),
    }


def apply_menu_plan(conn, plan: dict, operator: str = "admin",
                    overwrite: bool = False) -> dict:
    """把草案落库。已存在同日期同餐次的菜单默认跳过，overwrite=True 时追加。"""
    if not plan or not plan.get("days"):
        raise ServiceError("菜单草案为空")
    created, skipped = [], []
    with conn:
        for day in plan["days"]:
            for meal in day["meals"]:
                existing = repo.one(conn, """
                    SELECT id FROM menu WHERE menu_date = ? AND meal_type = ?""",
                                    (day["date"], meal["meal"]))
                if existing and not overwrite:
                    skipped.append(f"{day['date']} {meal['label']}")
                    continue
                title = meal.get("title") or f"{meal['label']}·智能配餐"
                menu_id = int(existing["id"]) if existing else repo.insert_menu(
                    conn, meal["meal"], day["date"], meal["label"],
                    title, operator)
                for item in meal["items"]:
                    # 窗口自选的方案把档口写进备注，厨房按窗口备料、学生按窗口挑菜
                    repo.add_menu_item(conn, menu_id, int(item["dish_id"]),
                                       int(item["portions"]),
                                       str(item.get("window") or "智能配餐"))
                created.append(f"{day['date']} {meal['label']}")
    return {"created": created, "skipped": skipped}


# ---------------------------------------------------------------- 窗口自选配餐
# 食堂的午餐晚餐不是「一人一份套餐」，而是学生端着餐盘逐个窗口挑：
# 主食、大荤、小炒、素菜、汤粥、凉菜各一个档口，每个档口摆几样，学生自己选。
# 所以配餐要按「窗口」排，而不是按「一荤一素一汤」配死。
#
# share 是该窗口的参与率 —— 有多少学生会走到这个窗口打菜。
# 单道菜份数 = 就餐人数 × 参与率 ÷ 该窗口菜数：
# 菜摆得多、每样量就少，卖完为止，剩菜自然少。这正是学生自选食堂的做法。
WINDOW_TEMPLATE: dict[str, list[dict]] = {
    # 早餐没有「主食窗口」：米饭、炒饭、炒面这类是正餐主食，早上卖不动也没人吃。
    # 早上的主食就是粥、豆浆、包子馒头（都在「早点 / 面点」里），
    # 再加一档汤羹（蛋花汤、豆腐脑），这才是学校食堂早上的样子。
    "breakfast": [
        {"window": "早点窗口", "category": "早点", "count": 5, "share": 0.55},
        {"window": "面点窗口", "category": "面点", "count": 3, "share": 0.40},
        {"window": "汤羹窗口", "category": "汤羹", "count": 2, "share": 0.25},
    ],
    "lunch": [
        {"window": "主食窗口", "category": "主食", "count": 3, "share": 1.00},
        {"window": "大荤窗口", "category": "荤菜", "count": 4, "share": 0.75},
        {"window": "小炒窗口", "category": "半荤", "count": 4, "share": 0.55},
        {"window": "素菜窗口", "category": "素菜", "count": 5, "share": 0.85},
        {"window": "汤粥窗口", "category": "汤羹", "count": 3, "share": 0.55},
        {"window": "凉菜窗口", "category": "凉菜", "count": 2, "share": 0.20},
    ],
    "dinner": [
        {"window": "主食窗口", "category": "主食", "count": 3, "share": 0.95},
        {"window": "大荤窗口", "category": "荤菜", "count": 3, "share": 0.55},
        {"window": "小炒窗口", "category": "半荤", "count": 4, "share": 0.50},
        {"window": "素菜窗口", "category": "素菜", "count": 5, "share": 0.85},
        {"window": "汤粥窗口", "category": "汤羹", "count": 3, "share": 0.60},
        {"window": "凉菜窗口", "category": "凉菜", "count": 2, "share": 0.15},
    ],
}

# 主食窗口天天要有米饭馒头，不参与「不重样」轮换；其余窗口轮着来
STAPLE_CATEGORIES = ("主食",)


def suggest_canteen_menu(conn, start: str | date | None = None, days: int = 3,
                         meals: tuple[str, ...] = ("lunch", "dinner"),
                         diners: int = 320,
                         target_cost: float | None = None,
                         avoid_days: int = 7,
                         min_portions: int = 10) -> dict:
    """多窗口自选配餐：每个档口摆几样，学生自己挑，菜多量少。

    和 `suggest_menu` 的区别：那个按「一荤一素一汤」配套餐，量全压在少数几道菜上；
    这个是食堂真实卖法 —— 六个窗口、二十来道菜，每道只备几十份。
    """
    if days < 1 or days > 14:
        raise ServiceError("配餐天数请填 1 ~ 14 天")
    meals = tuple(m for m in meals if m in WINDOW_TEMPLATE)
    if not meals:
        raise ServiceError("至少要选一个餐次")
    diners = int(diners)
    if diners < 20:
        raise ServiceError("就餐人数请填 20 人以上，人数太少排不出窗口")
    if diners > 20000:
        raise ServiceError("就餐人数请填 20000 人以内")

    start_date = (start if isinstance(start, date)
                  else date.fromisoformat(start) if start else date.today())
    pool = _dish_pool(conn)
    if not pool:
        raise ServiceError("菜品库里没有维护配料表的菜品，无法配餐")

    stock = _stock_map(conn)
    expiring = _expiring_map(conn)
    recent = _recent_dishes(conn, avoid_days)
    pop = _popularity(conn, 30)

    used: set[int] = set()
    plan_days = []
    for offset in range(days):
        day = start_date + timedelta(days=offset)
        day_meals = []
        for meal in meals:
            windows, items_all = [], []
            for spec in WINDOW_TEMPLATE[meal]:
                category = spec["category"]
                candidates = pool.get(category, [])
                if not candidates:
                    continue
                want = min(int(spec["count"]), len(candidates))
                # 每道菜的份数：人数 × 窗口参与率 ÷ 菜数，菜越多每样越少
                portions = max(int(min_portions),
                               int(round(diners * spec["share"] / max(1, want))))
                repeatable = category in STAPLE_CATEGORIES
                if repeatable:
                    fresh = list(candidates)
                else:
                    fresh = [d for d in candidates
                             if d["id"] not in used and d["id"] not in recent]
                    if len(fresh) < want:            # 放宽到「本草案没排过」
                        fresh = [d for d in candidates if d["id"] not in used]
                    if len(fresh) < want:            # 再放宽：允许与近期重复
                        fresh = list(candidates)

                ranked = sorted(
                    fresh,
                    key=lambda d: (-_score(d, stock, expiring, portions,
                                           target_cost, category, pop), d["id"]))
                picked = ranked[:want]
                # 不重样的菜按分数优先拿，主食窗口的米饭馒头不进 used
                if not repeatable:
                    used.update(d["id"] for d in picked)

                items = []
                for dish in picked:
                    _consume(stock, dish, portions)
                    items.append({
                        "dish_id": dish["id"], "name": dish["name"],
                        "category": category, "window": spec["window"],
                        "portions": portions,
                        "cost": round(float(dish["cost"]), 2),
                        "price": round(float(dish["sale_price"]), 2),
                        "heat": round(pop.get(int(dish["id"]), 0.0), 2),
                    })
                if not items:
                    continue
                avg_cost = sum(i["cost"] for i in items) / len(items)
                windows.append({
                    "window": spec["window"], "category": category,
                    "share": spec["share"],
                    "portions": portions,            # 每道菜的份数
                    "total_servings": portions * len(items),
                    "items": items,
                    # 这个窗口人均要花的材料钱 = 参与率 × 该窗口菜价均值
                    "avg_cost": round(avg_cost, 2),
                    "cost_per_diner": round(avg_cost * spec["share"], 2),
                })
                items_all.extend(items)

            if not items_all:
                continue
            per_diner = sum(w["cost_per_diner"] for w in windows)
            day_meals.append({
                "meal": meal, "label": MEAL_LABEL.get(meal, meal),
                "windows": windows, "items": items_all,
                "servings": sum(i["portions"] for i in items_all),
                "cost": round(sum(i["portions"] * i["cost"] for i in items_all), 2),
                "cost_per_diner": round(per_diner, 2),
                "title": f"{MEAL_LABEL.get(meal, meal)}·窗口自选"
                         f"（{len(windows)} 个窗口 · {len(items_all)} 道）",
            })
        plan_days.append({
            "date": day.isoformat(),
            "weekday": "周" + WEEKDAY[day.weekday()],
            "meals": day_meals,
        })

    summary = _window_summary(plan_days, stock, diners)
    return {"start": start_date.isoformat(), "mode": "window", "diners": diners,
            "days": plan_days, "summary": summary, "target_cost": target_cost}


def _window_summary(plan_days: list[dict], stock: dict[int, float],
                    diners: int) -> dict:
    meals = [m for d in plan_days for m in d["meals"]]
    dish_count = sum(len(m["items"]) for m in meals)
    servings = sum(m["servings"] for m in meals)
    by_category: dict[str, int] = {}
    for meal in meals:
        for item in meal["items"]:
            by_category[item["category"]] = by_category.get(item["category"], 0) + 1
    per_diner = [m["cost_per_diner"] for m in meals]
    short = [gid for gid, qty in stock.items() if qty <= 0.001]
    return {
        "dish_count": dish_count,
        "meal_count": len(meals),
        "window_count": sum(len(m["windows"]) for m in meals),
        "servings": servings,
        "avg_cost_per_diner": round(sum(per_diner) / len(per_diner), 2) if per_diner else 0,
        "avg_dishes_per_diner": (round(servings / (diners * len(meals)), 2)
                                 if meals and diners else 0),
        "by_category": by_category,
        "shortage_count": len(short),
    }



# ---------------------------------------------------------------- 采购建议
def _plan_usage(conn, window_days: int = 7) -> dict[int, float]:
    """已排菜单折算出的配料总用量，用于估算消耗速度。

    食堂是「先排菜单再采购」，所以计划用量比历史出库更能代表近期需求；
    两者取大值，哪边有数据都不会低估。
    """
    rows = _rows(conn, """
        SELECT ri.ingredient_id AS gid,
               SUM(ri.net_weight * 1.0 / MAX(ri.yield_rate, 0.01) * mi.planned_portions) AS qty
        FROM menu_item mi
        JOIN menu m ON m.id = mi.menu_id
        JOIN recipe_item ri ON ri.dish_id = mi.dish_id
        WHERE m.menu_date BETWEEN date('now', ?) AND date('now', ?)
        GROUP BY ri.ingredient_id""", (f"-{window_days} day", f"+{window_days} day"))
    return {int(r["gid"]): float(r["qty"] or 0) for r in rows}


def _out_usage(conn, window_days: int = 30) -> dict[int, float]:
    rows = _rows(conn, """
        SELECT ingredient_id AS gid, SUM(quantity) AS qty
        FROM stock_transaction
        WHERE tx_type = 'out' AND occurred_at >= date('now', ?)
        GROUP BY ingredient_id""", (f"-{window_days} day",))
    return {int(r["gid"]): float(r["qty"] or 0) for r in rows}


def _last_supplier(conn) -> dict[int, str]:
    rows = _rows(conn, """
        SELECT ingredient_id AS gid, supplier FROM stock_batch b
        WHERE supplier <> '' AND id = (
            SELECT id FROM stock_batch WHERE ingredient_id = b.ingredient_id
              AND supplier <> '' ORDER BY id DESC LIMIT 1)""")
    return {int(r["gid"]): r["supplier"] for r in rows}


def purchase_suggestions(conn, horizon_days: int = 7,
                         window_days: int = 14) -> list[dict]:
    """按「安全库存 + 预计消耗」推建议采购量，缺口越大越靠前。

    日均消耗取三条口径的最大值，哪边有数据都不会低估：
        菜单计划口径（排了的菜单折算）
        历史出库口径（实际领用）
        销量反推口径（卖了多少份 × 每份用量）—— 出库记粗时这条最准
    """
    if horizon_days < 1 or horizon_days > 60:
        raise ServiceError("备货天数请填 1 ~ 60 天")
    stock = _stock_map(conn)
    plan_use = _plan_usage(conn, max(1, window_days // 2))
    out_use = _out_usage(conn, 30)
    sales_use = fin.ingredient_usage_from_sales(conn, 30)
    suppliers = _last_supplier(conn)

    rows = _rows(conn, """
        SELECT id, name, category, unit, safety_stock, current_price
        FROM ingredient WHERE is_active = 1 ORDER BY name""")
    result = []
    for row in rows:
        gid = int(row["id"])
        balance = stock.get(gid, 0.0)
        safety = float(row["safety_stock"])
        from_plan = plan_use.get(gid, 0.0) / max(1, window_days)
        from_out = out_use.get(gid, 0.0) / 30.0
        from_sales = sales_use.get(gid, 0.0) / 30.0
        daily = max(from_plan, from_out, from_sales)
        target = safety + daily * horizon_days
        gap = target - balance
        if gap <= 0.0001:
            continue
        qty = math.ceil(gap * 2) / 2.0            # 向上取到 0.5
        price = float(row["current_price"] or 0)
        if balance <= 0.0001:
            urgency = "缺货"
        elif balance < safety:
            urgency = "低于安全库存"
        else:
            urgency = "常规补货"
        source = ("销量反推" if from_sales >= max(from_plan, from_out) and from_sales > 0
                  else "菜单计划" if from_plan >= from_out and from_plan > 0
                  else "历史出库")
        result.append({
            "ingredient_id": gid, "name": row["name"], "category": row["category"],
            "unit": row["unit"], "balance": round(balance, 3),
            "safety": round(safety, 3), "daily": round(daily, 3),
            "suggest_qty": round(qty, 1), "unit_price": round(price, 2),
            "amount": round(qty * price, 2),
            "supplier": suppliers.get(gid, ""),
            "urgency": urgency, "source": source,
            "reason": ("当前无库存" if urgency == "缺货" else
                       f"结存 {balance:.1f} 低于安全库存 {safety:.1f}"
                       if urgency == "低于安全库存" else
                       f"按日均 {daily:.1f} 备 {horizon_days} 天")
                      + (f"（依据：{source}）" if daily > 0 else ""),
        })
    order = {"缺货": 0, "低于安全库存": 1, "常规补货": 2}
    result.sort(key=lambda r: (order.get(r["urgency"], 9), -r["amount"]))
    return result


def create_request_from_suggestions(conn, suggestions: list[dict],
                                    operator: str = "admin",
                                    need_days: int = 3,
                                    note: str = "智能补货建议") -> int:
    """把勾选的建议一键转成采购申请（待审批）。"""
    from core.services import supply as supply_service
    picked = [s for s in suggestions if float(s.get("suggest_qty") or 0) > 0]
    if not picked:
        raise ServiceError("没有可生成申请的条目，请先勾选")
    values = {
        "req_date": date.today().isoformat(),
        "need_date": (date.today() + timedelta(days=max(1, need_days))).isoformat(),
        "dept": "食堂库房", "requester": operator,
        "reason": f"{note} · {len(picked)} 项",
    }
    items = [{"ingredient_id": s["ingredient_id"], "qty": s["suggest_qty"],
              "unit_price": s["unit_price"], "note": s.get("urgency", "")}
             for s in picked]
    return supply_service.create_request(conn, values, items, operator, submit=True)


# ---------------------------------------------------------------- 毛利体检
def dish_margins(conn, target: float = MARGIN_TARGET) -> dict:
    """逐道菜体检毛利率，标出亏本与偏低，并给出建议售价。"""
    rows = _rows(conn, """
        SELECT d.id, d.name, d.category, d.sale_price,
               ROUND(COALESCE(d.cost_price, 0), 2) AS cost,
               (SELECT COUNT(*) FROM recipe_item r WHERE r.dish_id = d.id) AS recipe_count
        FROM dish d WHERE d.is_active = 1 ORDER BY d.name""")
    result, counts = [], {"亏本": 0, "偏低": 0, "正常": 0, "未定价": 0, "缺配料表": 0}
    for row in rows:
        cost, price = float(row["cost"]), float(row["sale_price"])
        if int(row["recipe_count"]) <= 0:
            status, margin = "缺配料表", None
        elif price <= 0:
            status, margin = "未定价", None
        else:
            margin = (price - cost) / price
            if cost > price:
                status = "亏本"
            elif margin < MARGIN_WARN:
                status = "偏低"
            else:
                status = "正常"
        counts[status] = counts.get(status, 0) + 1
        suggest = None
        if cost > 0 and target < 1:
            suggest = math.ceil(cost / (1 - target) * 2) / 2.0
        result.append({
            "dish_id": int(row["id"]), "name": row["name"],
            "category": row["category"], "cost": round(cost, 2),
            "price": round(price, 2),
            "margin": None if margin is None else round(margin * 100, 1),
            "status": status, "suggest_price": suggest,
        })
    result.sort(key=lambda r: (r["margin"] if r["margin"] is not None else -999))
    return {"rows": result, "counts": counts, "target": target}


def menu_balance(conn, menu_id: int) -> dict:
    """看一张菜单的荤素结构与成本，提醒「全荤」「没绿叶菜」这类问题。"""
    rows = _rows(conn, """
        SELECT d.category, COUNT(*) AS n,
               ROUND(SUM(COALESCE(d.cost_price, 0)), 2) AS cost
        FROM menu_item mi JOIN dish d ON d.id = mi.dish_id
        WHERE mi.menu_id = ? GROUP BY d.category""", (menu_id,))
    if not rows:
        raise ServiceError("菜单里还没有菜品")
    total = sum(float(r["cost"]) for r in rows)
    cats = {r["category"]: int(r["n"]) for r in rows}
    tips = []
    if cats.get("荤菜", 0) >= 2 and not cats.get("素菜"):
        tips.append("全是荤菜，建议加 1~2 道素菜")
    if cats.get("荤菜", 0) == 0 and cats.get("半荤", 0) == 0:
        tips.append("没有荤菜或半荤，蛋白质可能不足")
    if not cats.get("汤羹"):
        tips.append("缺汤羹，建议补一道")
    if total > 0 and total / max(1, sum(cats.values())) > 10:
        tips.append("单道菜平均成本偏高，注意控制")
    return {"categories": cats, "total_cost": round(total, 2), "tips": tips}
