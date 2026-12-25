"""智能决策测试：配餐结构、库存约束、采购建议、毛利体检、落库幂等。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

from core import db, repo
from core.errors import ServiceError
from core.services import catalog, inventory, smart


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "smart.db")
        db.migrate(self.conn)
        with self.conn:
            self.conn.execute("INSERT INTO warehouse(id, name, kind) "
                              "VALUES (1, '主仓', '仓库')")
            self.conn.execute("INSERT INTO unit(name, base_unit, factor) "
                              "VALUES ('kg', 'kg', 1)")
        self.conn.commit()

        # 一批便宜配料，用作「库存充足」的对照组
        self.ing = {}
        for name, cat, price, safety in (
                ("大米", "米面粮油", 5.0, 20), ("白菜", "蔬菜", 2.4, 10),
                ("猪肉", "肉类", 24.0, 5), ("豆腐", "豆制品", 4.5, 5),
                ("鸡蛋", "蛋奶", 9.8, 5), ("食盐", "调料", 2.5, 2),
                ("面粉", "米面粮油", 4.6, 10), ("番茄", "蔬菜", 5.4, 5)):
            self.ing[name] = repo.insert_ingredient(
                self.conn, name=name, category=cat, unit="kg", safety_stock=safety,
                current_price=price, shelf_life_days=30, is_allergen=0)
        self.conn.commit()

        self.dishes = {}
        self.dishes["白米饭"] = self._dish("白米饭", "主食", 1.5, [("大米", 0.12, 1.0)])
        self.dishes["馒头"] = self._dish("馒头", "面点", 1.0, [("面粉", 0.09, 1.0)])
        self.dishes["红烧肉"] = self._dish("红烧肉", "荤菜", 14.0, [("猪肉", 0.15, 0.95)])
        self.dishes["青椒肉丝"] = self._dish("青椒肉丝", "荤菜", 9.0,
                                        [("猪肉", 0.08, 0.95), ("食盐", 0.002, 1.0)])
        self.dishes["麻婆豆腐"] = self._dish("麻婆豆腐", "半荤", 7.0,
                                        [("豆腐", 0.18, 1.0), ("猪肉", 0.03, 0.95)])
        self.dishes["番茄炒蛋"] = self._dish("番茄炒蛋", "半荤", 6.0,
                                        [("番茄", 0.15, 0.95), ("鸡蛋", 0.12, 0.9)])
        self.dishes["清炒白菜"] = self._dish("清炒白菜", "素菜", 4.5,
                                        [("白菜", 0.18, 0.8)])
        self.dishes["蛋花汤"] = self._dish("蛋花汤", "汤羹", 3.0,
                                       [("鸡蛋", 0.05, 0.9)])
        self.dishes["紫菜汤"] = self._dish("紫菜汤", "汤羹", 3.5,
                                       [("鸡蛋", 0.03, 0.9)])
        self.dishes["亏本菜"] = self._dish("亏本菜", "素菜", 1.0,
                                       [("猪肉", 0.10, 0.95)])

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _dish(self, name, cat, price, recipe) -> int:
        dish_id = repo.insert_dish(self.conn, name, cat, price)
        for ing, net, rate in recipe:
            catalog.add_item(self.conn, dish_id, self.ing[ing], net, rate)
        self.conn.commit()
        return dish_id

    def _stock(self, name, qty) -> None:
        inventory.stock_in(self.conn, self.ing[name], qty,
                           unit_price=5.0, supplier="测试", operator="tester")
        self.conn.commit()


class TestMargins(Base):
    def test_buckets(self):
        res = smart.dish_margins(self.conn)
        self.assertEqual(res["counts"]["亏本"], 1)          # 亏本菜
        self.assertGreaterEqual(res["counts"]["正常"], 1)
        status = {r["name"]: r["status"] for r in res["rows"]}
        self.assertEqual(status["亏本菜"], "亏本")
        self.assertEqual(status["白米饭"], "正常")

    def test_suggest_price_above_cost(self):
        rows = {r["name"]: r for r in smart.dish_margins(self.conn)["rows"]}
        row = rows["亏本菜"]
        self.assertGreater(row["suggest_price"], row["cost"])
        self.assertEqual(row["margin"], round((1.0 - row["cost"]) / 1.0 * 100, 1))

    def test_missing_recipe_flagged(self):
        repo.insert_dish(self.conn, "没配料表", "素菜", 5.0)
        self.conn.commit()
        rows = {r["name"]: r for r in smart.dish_margins(self.conn)["rows"]}
        self.assertEqual(rows["没配料表"]["status"], "缺配料表")
        self.assertIsNone(rows["没配料表"]["margin"])


class TestSuggestMenu(Base):
    def test_structure_follows_template(self):
        self._stock("大米", 200)
        self._stock("猪肉", 50)
        plan = smart.suggest_menu(self.conn, start="2026-06-01", days=1,
                                  meals=("lunch",))
        meals = plan["days"][0]["meals"]
        self.assertEqual(len(meals), 1)
        cats = [i["category"] for i in meals[0]["items"]]
        for need in ("主食", "荤菜", "半荤", "素菜", "汤羹"):
            self.assertIn(need, cats)
        self.assertEqual(len(meals[0]["items"]), 5)

    def test_no_repeat_except_staple(self):
        for name in ("大米", "猪肉", "豆腐", "鸡蛋", "白菜", "面粉", "番茄", "食盐"):
            self._stock(name, 300)
        plan = smart.suggest_menu(self.conn, start="2026-06-01", days=1,
                                  meals=("lunch", "dinner"))
        picked = [i["dish_id"] for d in plan["days"] for m in d["meals"]
                  for i in m["items"] if i["category"] != "主食"]
        self.assertEqual(len(picked), 8)
        self.assertEqual(len(picked), len(set(picked)),
                         "候选够用时，非主食不应重复")

    def test_days_and_meals_reject_bad_input(self):
        with self.assertRaises(ServiceError):
            smart.suggest_menu(self.conn, days=0)
        with self.assertRaises(ServiceError):
            smart.suggest_menu(self.conn, days=30)
        with self.assertRaises(ServiceError):
            smart.suggest_menu(self.conn, meals=("brunch",))

    def test_cost_cap_pushes_cheaper(self):
        for name in ("大米", "猪肉", "豆腐", "鸡蛋", "白菜", "番茄", "食盐"):
            self._stock(name, 300)
        cheap = smart.suggest_menu(self.conn, start="2026-06-01", days=1,
                                   meals=("lunch",), target_cost=1.5)
        costs = [i["cost"] for m in cheap["days"][0]["meals"] for i in m["items"]]
        self.assertTrue(all(c <= 3.0 for c in costs), f"高成本菜未被压住: {costs}")

    def test_empty_recipe_library_raises(self):
        conn2 = db.connect(Path(self.tmp.name) / "empty.db")
        db.migrate(conn2)
        try:
            with self.assertRaises(ServiceError):
                smart.suggest_menu(conn2, days=1)
        finally:
            conn2.close()


class TestApplyPlan(Base):
    def test_apply_then_idempotent(self):
        for name in ("大米", "猪肉", "豆腐", "鸡蛋", "白菜"):
            self._stock(name, 300)
        plan = smart.suggest_menu(self.conn, start="2026-06-01", days=2,
                                  meals=("lunch", "dinner"))
        first = smart.apply_menu_plan(self.conn, plan, "tester")
        self.assertEqual(len(first["created"]), 4)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM menu").fetchone()[0], 4)
        second = smart.apply_menu_plan(self.conn, plan, "tester")
        self.assertEqual(len(second["created"]), 0)
        self.assertEqual(len(second["skipped"]), 4)

    def test_apply_marks_remark(self):
        self._stock("大米", 300)
        plan = smart.suggest_menu(self.conn, start="2026-06-01", days=1,
                                  meals=("lunch",))
        smart.apply_menu_plan(self.conn, plan, "tester")
        row = self.conn.execute("SELECT remark FROM menu_item LIMIT 1").fetchone()
        self.assertEqual(row["remark"], "智能配餐")


class TestWindowMenu(Base):
    """窗口自选：正餐按档口排菜，菜多量少，档口写进菜单备注。"""

    def setUp(self) -> None:
        super().setUp()
        # 每个档口至少要有得挑，补几道测试菜
        self._dish("咖喱鸡", "荤菜", 12.0, [("猪肉", 0.12, 0.95)])
        self._dish("回锅肉", "荤菜", 11.0, [("猪肉", 0.10, 0.95)])
        self._dish("豆角肉丝", "半荤", 8.0, [("猪肉", 0.05, 0.95)])
        self._dish("醋溜白菜", "素菜", 4.0, [("白菜", 0.20, 0.80)])
        self._dish("冬瓜汤", "汤羹", 2.5, [("食盐", 0.002, 1.0)])
        self._dish("凉拌白菜", "凉菜", 4.0, [("白菜", 0.15, 0.80)])
        self._dish("拌豆腐", "凉菜", 5.0, [("豆腐", 0.12, 1.0)])
        self._dish("蛋炒饭", "主食", 6.0, [("大米", 0.18, 1.0), ("鸡蛋", 0.05, 0.9)])
        for name in ("大米", "白菜", "猪肉", "豆腐", "鸡蛋", "番茄", "面粉", "食盐"):
            self._stock(name, 200)

    def test_windows_cover_all_booths(self):
        plan = smart.suggest_canteen_menu(self.conn, start="2026-06-01", days=1,
                                          meals=("lunch",), diners=300)
        meal = plan["days"][0]["meals"][0]
        names = [w["window"] for w in meal["windows"]]
        for need in ("主食窗口", "大荤窗口", "小炒窗口", "素菜窗口", "汤粥窗口",
                     "凉菜窗口"):
            self.assertIn(need, names)
        # 菜品多：一餐的菜数远多于「一荤一素一汤」的 5 道
        self.assertGreaterEqual(len(meal["items"]), 15)
        self.assertTrue(meal["title"].startswith("午餐·窗口自选"))

    def test_portions_split_by_share(self):
        plan = smart.suggest_canteen_menu(self.conn, start="2026-06-01", days=1,
                                          meals=("lunch",), diners=300)
        meal = plan["days"][0]["meals"][0]
        windows = {w["window"]: w for w in meal["windows"]}
        # 主食一人一份：参与率 1.0 摊到该窗口所有菜上，总数正好是就餐人数
        rice = windows["主食窗口"]
        self.assertAlmostEqual(rice["total_servings"], 300, delta=3)
        self.assertAlmostEqual(
            rice["portions"], 300 / len(rice["items"]), delta=1)
        # 大荤按 0.75 摊到各道菜，一份远少于就餐人数
        meat = windows["大荤窗口"]
        self.assertLess(meat["portions"], 300)
        self.assertAlmostEqual(meat["total_servings"], 300 * 0.75, delta=5)
        # 总量不会超过「人数 × 窗口味数」
        total = sum(i["portions"] for i in meal["items"])
        self.assertLess(total, 300 * 6)

    def test_dinner_lighter_than_lunch(self):
        plan = smart.suggest_canteen_menu(self.conn, start="2026-06-01", days=1,
                                          meals=("lunch", "dinner"), diners=300)
        lunch, dinner = plan["days"][0]["meals"]
        big_lunch = next(w for w in lunch["windows"] if w["window"] == "大荤窗口")
        big_dinner = next(w for w in dinner["windows"] if w["window"] == "大荤窗口")
        self.assertLess(big_dinner["total_servings"], big_lunch["total_servings"])
        self.assertLessEqual(len(big_dinner["items"]), len(big_lunch["items"]))

    def test_more_diners_more_portions(self):
        small = smart.suggest_canteen_menu(self.conn, start="2026-06-01", days=1,
                                           meals=("lunch",), diners=200)
        big = smart.suggest_canteen_menu(self.conn, start="2026-06-01", days=1,
                                         meals=("lunch",), diners=800)
        self.assertLess(small["summary"]["servings"], big["summary"]["servings"])

    def test_reject_bad_diners(self):
        with self.assertRaises(ServiceError):
            smart.suggest_canteen_menu(self.conn, days=1, diners=5)
        with self.assertRaises(ServiceError):
            smart.suggest_canteen_menu(self.conn, days=0)
        with self.assertRaises(ServiceError):
            smart.suggest_canteen_menu(self.conn, meals=("brunch",))

    def test_apply_writes_window_remark(self):
        plan = smart.suggest_canteen_menu(self.conn, start="2026-06-01", days=1,
                                          meals=("lunch",), diners=300)
        result = smart.apply_menu_plan(self.conn, plan, "tester")
        self.assertEqual(len(result["created"]), 1)
        remarks = {r["remark"] for r in self.conn.execute(
            "SELECT remark FROM menu_item")}
        self.assertIn("大荤窗口", remarks)
        title = self.conn.execute("SELECT title FROM menu").fetchone()["title"]
        self.assertIn("窗口自选", title)


class TestPurchase(Base):
    def test_flags_shortage_and_rounds_half(self):
        self._stock("大米", 1)          # 远低于安全库存 20
        rows = {r["name"]: r for r in smart.purchase_suggestions(self.conn)}
        self.assertIn("大米", rows)
        rice = rows["大米"]
        self.assertIn(rice["urgency"], ("低于安全库存", "缺货"))
        self.assertAlmostEqual(rice["suggest_qty"] * 2 % 1, 0.0)   # 0.5 的整数倍
        self.assertGreater(rice["suggest_qty"], 0)

    def test_no_suggestion_when_plenty(self):
        self._stock("大米", 500)
        names = [r["name"] for r in smart.purchase_suggestions(self.conn)]
        self.assertNotIn("大米", names)

    def test_reason_is_readable(self):
        self._stock("猪肉", 0.5)
        row = next(r for r in smart.purchase_suggestions(self.conn)
                   if r["name"] == "猪肉")
        self.assertTrue(row["reason"])
        self.assertGreater(row["amount"], 0)

    def test_create_request_from_suggestions(self):
        self._stock("大米", 1)
        rows = smart.purchase_suggestions(self.conn)[:2]
        before = self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        req_id = smart.create_request_from_suggestions(self.conn, rows, "tester")
        row = self.conn.execute("SELECT status, total_amount FROM purchase_request "
                                "WHERE id = ?", (req_id,)).fetchone()
        self.assertEqual(row["status"], "待审批")
        self.assertGreater(row["total_amount"], 0)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM purchase_request_item "
                              "WHERE request_id = ?", (req_id,)).fetchone()[0],
            len(rows))
        self.assertGreater(
            self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], before)

    def test_reject_empty_selection(self):
        with self.assertRaises(ServiceError):
            smart.create_request_from_suggestions(self.conn, [], "tester")


class TestMenuBalance(Base):
    def test_flags_all_meat_menu(self):
        self._stock("大米", 100)
        self._stock("猪肉", 100)
        menu_id = repo.insert_menu(self.conn, "lunch", date.today().isoformat(),
                                   "午餐", "全荤", "tester")
        for name in ("白米饭", "红烧肉", "青椒肉丝"):
            repo.add_menu_item(self.conn, menu_id, self.dishes[name], 100)
        self.conn.commit()
        res = smart.menu_balance(self.conn, menu_id)
        self.assertTrue(any("素菜" in tip for tip in res["tips"]))
        self.assertTrue(any("汤" in tip for tip in res["tips"]))
        self.assertGreater(res["total_cost"], 0)

    def test_empty_menu_raises(self):
        menu_id = repo.insert_menu(self.conn, "lunch", date.today().isoformat(),
                                   "午餐", "空", "tester")
        with self.assertRaises(ServiceError):
            smart.menu_balance(self.conn, menu_id)


if __name__ == "__main__":
    unittest.main()
