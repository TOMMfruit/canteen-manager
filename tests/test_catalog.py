"""配料、成本、食材需求与图片处理测试。"""
from __future__ import annotations

import tempfile
import unittest
import sqlite3
from datetime import date
from pathlib import Path

from PIL import Image

from core import db, repo
from core.errors import ServiceError
from core.services import catalog, images


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.conn = db.connect(self.root / "t.db")
        db.migrate(self.conn)
        self.tomato = repo.insert_ingredient(
            self.conn, name="番茄", category="蔬菜", unit="kg", safety_stock=5,
            current_price=5.40, shelf_life_days=10, is_allergen=0)
        self.egg = repo.insert_ingredient(
            self.conn, name="鸡蛋", category="蛋奶", unit="kg", safety_stock=5,
            current_price=9.80, shelf_life_days=20, is_allergen=1)
        self.dish = repo.insert_dish(self.conn, "番茄炒蛋", "素菜", 6.0)
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()


class TestCost(Base):
    def test_cost_formula(self):
        catalog.add_item(self.conn, self.dish, self.tomato, 0.15, 1.0)
        cost = catalog.add_item(self.conn, self.dish, self.egg, 0.12, 0.9)
        expected = round(0.15 * 5.40 + 0.12 / 0.9 * 9.80, 2)
        self.assertAlmostEqual(cost, expected, places=2)
        self.assertAlmostEqual(repo.dish_cost(self.conn, self.dish), expected, places=2)
        # 成本已回写到 dish 表
        self.assertAlmostEqual(float(repo.get_dish(self.conn, self.dish)["cost_price"]),
                               expected, places=2)

    def test_yield_rate_affects_cost(self):
        catalog.add_item(self.conn, self.dish, self.egg, 0.10, 1.0)
        full = repo.dish_cost(self.conn, self.dish)
        catalog.add_item(self.conn, self.dish, self.egg, 0.10, 0.5)
        self.assertAlmostEqual(repo.dish_cost(self.conn, self.dish), full * 2, places=2)

    def test_invalid_inputs(self):
        with self.assertRaises(ServiceError):
            catalog.add_item(self.conn, self.dish, self.tomato, 0, 1.0)
        with self.assertRaises(ServiceError):
            catalog.add_item(self.conn, self.dish, self.tomato, -1, 1.0)
        with self.assertRaises(ServiceError):
            catalog.add_item(self.conn, self.dish, self.tomato, 0.1, 0)
        with self.assertRaises(ServiceError):
            catalog.add_item(self.conn, self.dish, self.tomato, 0.1, 1.5)
        with self.assertRaises(ServiceError):
            catalog.add_item(self.conn, self.dish, 99999, 0.1, 1.0)

    def test_upsert_keeps_single_row(self):
        catalog.add_item(self.conn, self.dish, self.tomato, 0.15, 1.0)
        catalog.add_item(self.conn, self.dish, self.tomato, 0.20, 1.0)
        rows = repo.list_recipe(self.conn, self.dish)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(float(rows[0]["net_weight"]), 0.20, places=3)

    def test_remove_recalculates(self):
        catalog.add_item(self.conn, self.dish, self.tomato, 0.15, 1.0)
        cost = catalog.add_item(self.conn, self.dish, self.egg, 0.12, 0.9)
        rows = repo.list_recipe(self.conn, self.dish)
        tomato_row = [r for r in rows if r["ingredient_name"] == "番茄"][0]
        after = catalog.remove_item(self.conn, int(tomato_row["id"]), self.dish)
        self.assertLess(after, cost)
        self.assertAlmostEqual(after, round(0.12 / 0.9 * 9.80, 2), places=2)
        self.assertEqual(len(repo.list_recipe(self.conn, self.dish)), 1)


class TestDemand(Base):
    def setUp(self) -> None:
        super().setUp()
        catalog.add_item(self.conn, self.dish, self.tomato, 0.15, 1.0)
        catalog.add_item(self.conn, self.dish, self.egg, 0.12, 0.9)
        self.menu = repo.insert_menu(self.conn, "lunch", date.today().isoformat())
        repo.add_menu_item(self.conn, self.menu, self.dish, 300)
        self.conn.commit()

    def test_demand_math(self):
        data = catalog.menu_demand(self.conn, self.menu)
        rows = {x["name"]: x for x in data["items"]}
        self.assertAlmostEqual(rows["番茄"]["demand"], 45.0, places=3)   # 300 × 0.15
        self.assertAlmostEqual(rows["鸡蛋"]["demand"], 40.0, places=3)   # 300 × 0.12 / 0.9
        self.assertAlmostEqual(rows["番茄"]["balance"], 0.0, places=3)
        self.assertEqual(rows["番茄"]["status"], "缺口")
        self.assertEqual(data["gap_count"], 2)

    def test_demand_counts_stock(self):
        from core.services import inventory
        inventory.stock_in(self.conn, self.tomato, 100)
        data = catalog.menu_demand(self.conn, self.menu)
        rows = {x["name"]: x for x in data["items"]}
        self.assertAlmostEqual(rows["番茄"]["balance"], 100.0, places=3)
        self.assertLess(rows["番茄"]["gap"], 0)
        self.assertEqual(rows["番茄"]["status"], "充足")

    def test_missing_recipe_reported(self):
        plain = repo.insert_dish(self.conn, "凉拌黄瓜", "素菜", 4.0)
        repo.add_menu_item(self.conn, self.menu, plain, 100)
        self.conn.commit()
        data = catalog.menu_demand(self.conn, self.menu)
        names = [m["name"] for m in data["missing"]]
        self.assertIn("凉拌黄瓜", names)


class TestCustomIngredient(Base):
    """用户自定义配料：只要名称与单价即可参与成本核算。"""

    def test_custom_ingredient_can_join_recipe(self):
        custom_id = repo.insert_ingredient(
            self.conn, name="自制辣椒油", category="调料", unit="kg",
            safety_stock=0, current_price=32.0, shelf_life_days=90,
            is_allergen=0, is_custom=1)
        self.conn.commit()
        row = repo.get_ingredient(self.conn, custom_id)
        self.assertEqual(row["is_custom"], 1)
        cost = catalog.add_item(self.conn, self.dish, custom_id, 0.01, 1.0)
        self.assertAlmostEqual(cost, 0.32, places=2)

    def test_duplicate_custom_name_rejected(self):
        repo.insert_ingredient(self.conn, name="辣椒面", category="调料", unit="kg",
                               safety_stock=0, current_price=20.0, shelf_life_days=90,
                               is_allergen=0, is_custom=1)
        self.conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            repo.insert_ingredient(self.conn, name="辣椒面", category="调料", unit="kg",
                                   safety_stock=0, current_price=20.0, shelf_life_days=90,
                                   is_allergen=0, is_custom=1)
        self.conn.rollback()


class TestImages(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.src = self.root / "big.png"
        Image.new("RGB", (2400, 1800), (40, 120, 80)).save(self.src, "PNG")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_compresses_and_makes_thumb(self):
        rel, stat = images.save(self.media, 7, str(self.src))
        out = self.media / rel
        self.assertTrue(out.is_file())
        with Image.open(out) as im:
            self.assertLessEqual(max(im.size), 1280)
            self.assertEqual(im.format, "JPEG")
        self.assertTrue((self.media / images.thumb_rel(7)).is_file())
        self.assertGreater(stat["saved_pct"], 0)
        self.assertEqual(stat["size"][0], 1280)

    def test_reject_non_image(self):
        fake = self.root / "fake.jpg"
        fake.write_bytes(b"not an image at all")
        with self.assertRaises(ServiceError) as ctx:
            images.save(self.media, 1, str(fake))
        self.assertIn("文件头", str(ctx.exception))

    def test_reject_oversize(self):
        big = self.root / "huge.png"
        big.write_bytes(b"\x00" * (6 * 1024 * 1024))
        with self.assertRaises(ServiceError) as ctx:
            images.save(self.media, 1, str(big))
        self.assertIn("5 MB", str(ctx.exception))

    def test_missing_file(self):
        with self.assertRaises(ServiceError):
            images.save(self.media, 1, str(self.root / "nope.png"))

    def test_remove_cleans_files(self):
        rel, _ = images.save(self.media, 3, str(self.src))
        images.remove(self.media, 3, rel)
        self.assertFalse((self.media / rel).exists())
        self.assertFalse((self.media / images.thumb_rel(3)).exists())

    def test_thumbnail_fallback(self):
        self.assertIsNone(images.find_thumbnail(self.media, 9, ""))
        rel, _ = images.save(self.media, 9, str(self.src))
        self.assertIsNotNone(images.find_thumbnail(self.media, 9, rel))


class TestProfileBackfill(Base):
    """档案补全：规格按类别给、过敏原按名字判、菜品标签从配料汇总。"""

    def test_guess_rules(self):
        self.assertEqual(catalog.guess_allergens("鸡蛋"), "蛋")
        self.assertEqual(catalog.guess_allergens("虾仁"), "虾")
        # 鱿鱼是贝类，不该再挂「鱼」
        self.assertEqual(catalog.guess_allergens("鱿鱼"), "贝类")
        self.assertEqual(catalog.guess_allergens("带鱼"), "鱼")
        self.assertEqual(catalog.guess_allergens("豆腐"), "大豆")
        self.assertEqual(catalog.guess_allergens("白菜"), "")
        self.assertEqual(catalog.guess_spec("大米", "米面粮油"), "25kg 袋装")
        self.assertEqual(catalog.guess_spec("番茄", "蔬菜"), "散装 · 按筐称重")
        self.assertEqual(catalog.guess_spec("没见过的菜", "蔬菜"), "散装 · 按筐称重")

    def test_backfill_fills_and_keeps_manual(self):
        # 手工写过的规格不能被覆盖
        with self.conn:
            self.conn.execute("UPDATE ingredient SET spec = '自定规格' WHERE id = ?",
                              (self.tomato,))
        catalog.add_item(self.conn, self.dish, self.tomato, 0.15, 1.0)
        catalog.add_item(self.conn, self.dish, self.egg, 0.12, 0.9)
        result = catalog.backfill_profiles(self.conn, "tester")
        self.assertGreaterEqual(result["spec"], 1)
        self.assertGreaterEqual(result["allergen"], 1)
        tomato = repo.get_ingredient(self.conn, self.tomato)
        self.assertEqual(tomato["spec"], "自定规格")
        egg = repo.get_ingredient(self.conn, self.egg)
        self.assertEqual(egg["allergen_tags"], "蛋")
        dish = repo.get_dish(self.conn, self.dish)
        self.assertIn("蛋", dish["allergen_tags"])
        # 再跑一遍不重复写
        again = catalog.backfill_profiles(self.conn, "tester")
        self.assertEqual(again["spec"], 0)
        self.assertEqual(again["allergen"], 0)


if __name__ == "__main__":
    unittest.main()
