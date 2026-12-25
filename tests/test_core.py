"""服务层回归测试：不依赖界面，纯 stdlib unittest。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import sqlite3
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from core import db, repo
from core.errors import ServiceError
from core.services import inventory, seed, version


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "test.db")
        db.migrate(self.conn)
        self.iid = repo.insert_ingredient(
            self.conn, name="西红柿", category="蔬菜", unit="kg", safety_stock=8,
            current_price=5.0, shelf_life_days=10, is_allergen=0)
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _menu(self) -> int:
        did = repo.insert_dish(self.conn, "西红柿炒蛋", "素菜", 6.0)
        mid = repo.insert_menu(self.conn, "lunch", date.today().isoformat())
        repo.add_menu_item(self.conn, mid, did, 300)
        self.conn.commit()
        return mid


class TestInventory(Base):
    def test_stock_in_creates_batch_and_tx(self):
        res = inventory.stock_in(self.conn, self.iid, 10, unit_price=5.2,
                                 production_date=date.today().isoformat())
        self.assertEqual(res["balance"], 10.0)
        self.assertEqual(len(repo.list_batches(self.conn, self.iid)), 1)
        # 到期日按保质期自动推算
        self.assertEqual(res["expire_date"],
                         (date.today() + timedelta(days=10)).isoformat())

    def test_fefo_uses_earliest_expiry_first(self):
        today = date.today()
        first = inventory.stock_in(
            self.conn, self.iid, 5,
            expire_date=(today + timedelta(days=30)).isoformat(),
        )
        second = inventory.stock_in(
            self.conn, self.iid, 5,
            expire_date=(today + timedelta(days=10)).isoformat(),
        )
        res = inventory.stock_out(self.conn, self.iid, 6)
        plan = dict(res["plan"])
        self.assertEqual(plan[second["batch_no"]], 5.0)   # 先到期的先扣
        self.assertEqual(plan[first["batch_no"]], 1.0)
        self.assertEqual(res["balance"], 4.0)

    def test_over_issue_rejected(self):
        inventory.stock_in(self.conn, self.iid, 3)
        with self.assertRaises(ServiceError) as ctx:
            inventory.stock_out(self.conn, self.iid, 5)
        self.assertIn("超过可出结存", str(ctx.exception))

    def test_zero_or_negative_quantity_rejected(self):
        with self.assertRaises(ServiceError):
            inventory.stock_in(self.conn, self.iid, 0)
        with self.assertRaises(ServiceError):
            inventory.stock_out(self.conn, self.iid, -1)

    def test_ledger_is_immutable_by_trigger(self):
        res = inventory.stock_in(self.conn, self.iid, 10)
        tx_id = self.conn.execute(
            "SELECT id FROM stock_transaction WHERE batch_id = ?",
            (res["batch_id"],)).fetchone()["id"]
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE stock_transaction SET quantity = 99 WHERE id = ?",
                              (tx_id,))
        self.conn.rollback()
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM stock_transaction WHERE id = ?", (tx_id,))
        self.conn.rollback()

    def test_sign_matches_type_constraint(self):
        res = inventory.stock_in(self.conn, self.iid, 5)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("""
                INSERT INTO stock_transaction(ingredient_id, batch_id, tx_type, quantity)
                VALUES (?, ?, 'in', -3)
            """, (self.iid, res["batch_id"]))
        self.conn.rollback()

    def test_waste_requires_reason_and_checks_remaining(self):
        res = inventory.stock_in(self.conn, self.iid, 5)
        with self.assertRaises(ServiceError):
            inventory.waste(self.conn, self.iid, res["batch_id"], 2, "  ")
        with self.assertRaises(ServiceError):
            inventory.waste(self.conn, self.iid, res["batch_id"], 99, "变质")
        out = inventory.waste(self.conn, self.iid, res["batch_id"], 2, "冷链断供")
        self.assertEqual(out["balance"], 3.0)

    def test_stocktake_deficit_stays_consistent(self):
        inventory.stock_in(self.conn, self.iid, 10)
        res = inventory.stocktake(self.conn, self.iid, 7.5, "盘点少 2.5kg")
        self.assertEqual(res["diff"], -2.5)
        self.assertEqual(res["balance"], 7.5)
        self.assertEqual(inventory.verify_consistency(self.conn), [])

    def test_stocktake_surplus_stays_consistent(self):
        inventory.stock_in(self.conn, self.iid, 10)
        res = inventory.stocktake(self.conn, self.iid, 12, "入库漏记")
        self.assertEqual(res["diff"], 2.0)
        self.assertEqual(inventory.verify_consistency(self.conn), [])

    def test_stocktake_same_value_no_tx(self):
        inventory.stock_in(self.conn, self.iid, 10)
        before = repo.counts(self.conn)["tx"]
        res = inventory.stocktake(self.conn, self.iid, 10, "")
        self.assertEqual(res["diff"], 0.0)
        self.assertEqual(repo.counts(self.conn)["tx"], before)

    def test_reverse_restores_balance(self):
        res = inventory.stock_in(self.conn, self.iid, 5)
        out = inventory.stock_out(self.conn, self.iid, 2)
        tx_id = self.conn.execute("""
            SELECT id FROM stock_transaction WHERE tx_type = 'out' LIMIT 1
        """).fetchone()["id"]
        after = inventory.reverse(self.conn, tx_id, "重复录入")
        self.assertEqual(after["balance"], 5.0)
        self.assertEqual(inventory.verify_consistency(self.conn), [])
        with self.assertRaises(ServiceError):
            inventory.reverse(self.conn, tx_id, "再冲一次")

    def test_restock_makes_separate_batch_and_old_goes_first(self):
        """临期旧货 + 新进货：两批独立，出库先扣旧批。"""
        today = date.today()
        old = inventory.stock_in(self.conn, self.iid, 5,
                                 expire_date=(today + timedelta(days=2)).isoformat())
        new = inventory.stock_in(self.conn, self.iid, 10,
                                 expire_date=(today + timedelta(days=60)).isoformat())
        self.assertNotEqual(old["batch_no"], new["batch_no"])
        self.assertEqual(len(repo.list_batches(self.conn, self.iid)), 2)

        res = inventory.stock_out(self.conn, self.iid, 3)
        self.assertEqual(res["plan"], [[old["batch_no"], 3.0]])

        remain = {b["batch_no"]: float(b["remaining"])
                  for b in repo.list_batches(self.conn, self.iid)}
        self.assertAlmostEqual(remain[old["batch_no"]], 2.0, places=3)
        self.assertAlmostEqual(remain[new["batch_no"]], 10.0, places=3)
        self.assertEqual(inventory.verify_consistency(self.conn), [])

    def test_batch_status_labels(self):
        today = date.today()
        soon = inventory.stock_in(self.conn, self.iid, 2,
                                  expire_date=(today + timedelta(days=1)).isoformat())
        past = inventory.stock_in(self.conn, self.iid, 2,
                                  expire_date=(today - timedelta(days=1)).isoformat())
        far = inventory.stock_in(self.conn, self.iid, 2,
                                 expire_date=(today + timedelta(days=90)).isoformat())
        by_no = {b["batch_no"]: b for b in repo.list_batches(self.conn, self.iid)}
        self.assertEqual(inventory.batch_status(by_no[soon["batch_no"]]), "临期")
        self.assertEqual(inventory.batch_status(by_no[past["batch_no"]]), "已过期")
        self.assertEqual(inventory.batch_status(by_no[far["batch_no"]]), "正常")

        expiring = inventory.expiring_batches(self.conn, self.iid)
        self.assertEqual({b["batch_no"] for b in expiring},
                         {soon["batch_no"], past["batch_no"]})

    def test_used_up_batch_status(self):
        res = inventory.stock_in(self.conn, self.iid, 3,
                                 expire_date=(date.today() + timedelta(days=30)).isoformat())
        inventory.stock_out(self.conn, self.iid, 3)
        batch = [b for b in repo.list_batches(self.conn, self.iid)
                 if b["batch_no"] == res["batch_no"]][0]
        self.assertEqual(inventory.batch_status(batch), "已用完")

    def test_expired_batch_not_issued(self):
        today = date.today()
        past = inventory.stock_in(self.conn, self.iid, 4,
                                  expire_date=(today - timedelta(days=2)).isoformat())
        with self.assertRaises(ServiceError):
            inventory.stock_out(self.conn, self.iid, 1)   # 过期批次不计入可出
        self.assertAlmostEqual(
            float([b for b in repo.list_batches(self.conn, self.iid)
                   if b["batch_no"] == past["batch_no"]][0]["remaining"]), 4.0, places=3)

    def test_nan_and_inf_rejected(self):
        """NaN/inf 会被 SQLite 存成 NULL 或无穷，必须在入口挡掉。"""
        for bad in ("nan", "inf", "-inf", "1e309", float("nan")):
            with self.assertRaises(ServiceError):
                inventory.stock_in(self.conn, self.iid, bad)
            with self.assertRaises(ServiceError):
                inventory.stock_out(self.conn, self.iid, bad)
        inventory.stock_in(self.conn, self.iid, 1)
        with self.assertRaises(ServiceError):
            inventory.stock_in(self.conn, self.iid, 1, unit_price="nan")
        with self.assertRaises(ServiceError):
            inventory.stock_in(self.conn, self.iid, 1, unit_price="abc")

    def test_waste_rejects_foreign_batch(self):
        other = repo.insert_ingredient(
            self.conn, name="白菜", category="蔬菜", unit="kg", safety_stock=1,
            current_price=2.0, shelf_life_days=5, is_allergen=0)
        self.conn.commit()
        res = inventory.stock_in(self.conn, other, 5)
        with self.assertRaises(ServiceError) as ctx:
            inventory.waste(self.conn, self.iid, res["batch_id"], 1, "错批")
        self.assertIn("不属于该食材", str(ctx.exception))
        # 没有产生脏流水
        self.assertEqual(repo.balance(self.conn, other), 5.0)
        self.assertEqual(repo.balance(self.conn, self.iid), 0.0)

    def test_reverse_blocked_when_batch_insufficient(self):
        res = inventory.stock_in(self.conn, self.iid, 4)
        inventory.stock_out(self.conn, self.iid, 4)
        tx_id = self.conn.execute("""
            SELECT id FROM stock_transaction WHERE ingredient_id = ? AND tx_type = 'in'
            ORDER BY id DESC LIMIT 1
        """, (self.iid,)).fetchone()["id"]
        with self.assertRaises(ServiceError) as ctx:
            inventory.reverse(self.conn, tx_id, "货已出库")
        self.assertIn("余量不足", str(ctx.exception))
        self.assertGreaterEqual(
            float([b for b in repo.list_batches(self.conn, self.iid)
                   if b["id"] == res["batch_id"]][0]["remaining"]), 0)

    def test_ledger_returns_full_history(self):
        """明细必须取全量，否则滚动余额会从中间开始算。"""
        for _ in range(5):
            inventory.stock_in(self.conn, self.iid, 2)
        rows = repo.list_tx(self.conn, self.iid)
        self.assertEqual(len(rows), 5)
        total = sum(float(r["quantity"]) for r in rows)
        self.assertAlmostEqual(total, repo.balance(self.conn, self.iid), places=3)
        self.assertEqual(len(repo.list_tx(self.conn, self.iid, limit=3)), 3)

    def test_expire_before_production_rejected(self):
        with self.assertRaises(ServiceError) as ctx:
            inventory.stock_in(self.conn, self.iid, 1,
                               production_date="2026-12-10",
                               expire_date="2026-12-01")
        self.assertIn("早于生产日期", str(ctx.exception))

    def test_status_enum(self):
        self.assertEqual(inventory.status_of(0, 8), "缺货")
        self.assertEqual(inventory.status_of(3, 8), "偏低")
        self.assertEqual(inventory.status_of(20, 8), "正常")
        self.assertEqual(inventory.status_of(20, 8, expiring=True), "临期")


class TestVersion(Base):
    def test_publish_and_history(self):
        mid = self._menu()
        res = version.publish(self.conn, mid, "首次发布")
        self.assertEqual(res["version_no"], 1)
        self.assertEqual(len(version.history(self.conn, mid)), 1)
        self.assertEqual(version.current(self.conn, mid)["items"][0]["name"],
                         "西红柿炒蛋")

    def test_publish_requires_note_and_items(self):
        mid = self._menu()
        with self.assertRaises(ServiceError):
            version.publish(self.conn, mid, "   ")
        empty = repo.insert_menu(self.conn, "dinner", "2026-12-31")
        self.conn.commit()
        with self.assertRaises(ServiceError):
            version.publish(self.conn, empty, "空菜单")

    def test_second_publish_archives_first(self):
        mid = self._menu()
        version.publish(self.conn, mid, "v1")
        version.publish(self.conn, mid, "v2")
        rows = version.history(self.conn, mid)
        statuses = {r["version_no"]: r["status"] for r in rows}
        self.assertEqual(statuses, {1: "archived", 2: "published"})

    def test_revise_creates_draft_based_on_latest(self):
        mid = self._menu()
        version.publish(self.conn, mid, "v1")
        res = version.revise(self.conn, mid, "缺货改菜")
        self.assertEqual(res["version_no"], 2)
        self.assertEqual(res["based_on"], 1)
        drafts = [r for r in version.history(self.conn, mid) if r["status"] == "draft"]
        self.assertEqual(len(drafts), 1)
        self.assertEqual(version.current(self.conn, mid)["items"][0]["name"],
                         "西红柿炒蛋")   # 生效版本仍是 v1

    def test_partial_unique_index_blocks_two_published(self):
        mid = self._menu()
        version.publish(self.conn, mid, "v1")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("""
                INSERT INTO menu_version(menu_id, version_no, snapshot, status)
                VALUES (?, 99, '{}', 'published')
            """, (mid,))
        self.conn.rollback()


class TestMenuSchedule(Base):
    """发布时确定日期与餐次名称；草稿不限时间。"""

    def _draft(self, meal: str = "lunch", day: str | None = None) -> int:
        did = repo.insert_dish(self.conn, "西红柿炒蛋", "素菜", 6.0)
        mid = repo.insert_menu(self.conn, meal, day)
        repo.add_menu_item(self.conn, mid, did, 100)
        self.conn.commit()
        return mid

    def test_multiple_drafts_without_date(self):
        a = self._draft("lunch")
        b = self._draft("lunch")
        self.assertNotEqual(a, b)
        self.assertIsNone(repo.get_menu(self.conn, a)["menu_date"])
        self.assertEqual(len(repo.list_menus(self.conn)), 2)

    def test_publish_sets_schedule(self):
        mid = self._draft("lunch")
        res = version.publish(self.conn, mid, "首次发布", serve_date="2026-12-01",
                              meal_label="午间套餐", title="A 套餐")
        self.assertEqual(res["menu_date"], "2026-12-01")
        menu = repo.get_menu(self.conn, mid)
        self.assertEqual(menu["menu_date"], "2026-12-01")
        self.assertEqual(menu["meal_label"], "午间套餐")
        self.assertEqual(menu["title"], "A 套餐")
        self.assertEqual(menu["status"], "published")

    def test_snapshot_contains_schedule_and_details(self):
        mid = self._draft("dinner")
        version.publish(self.conn, mid, "发布", serve_date="2026-12-02",
                        meal_label="晚餐（加餐）", title="B 套餐")
        snap = json.loads(version.history(self.conn, mid)[0]["snapshot"])
        self.assertEqual(snap["meal_label"], "晚餐（加餐）")
        self.assertEqual(snap["title"], "B 套餐")
        item = snap["items"][0]
        for key in ("name", "image", "description", "allergens", "portions", "price"):
            self.assertIn(key, item)

    def test_publish_requires_date(self):
        mid = self._draft("lunch")
        with self.assertRaises(ServiceError) as ctx:
            version.publish(self.conn, mid, "没有日期")
        self.assertIn("供餐日期", str(ctx.exception))

    def test_publish_rejects_duplicate_slot(self):
        first = self._draft("lunch")
        second = self._draft("lunch")
        version.publish(self.conn, first, "先发", serve_date="2026-12-03")
        with self.assertRaises(ServiceError) as ctx:
            version.publish(self.conn, second, "再发", serve_date="2026-12-03")
        self.assertIn("已存在", str(ctx.exception))

    def test_filter_by_meal_type(self):
        self._draft("breakfast")
        self._draft("lunch")
        self._draft("dinner")
        self.assertEqual(len(repo.list_menus(self.conn)), 3)
        self.assertEqual(len(repo.list_menus(self.conn, "lunch")), 1)
        self.assertEqual(repo.list_menus(self.conn, "lunch")[0]["meal_type"], "lunch")

    def test_delete_published_menu_cascades(self):
        """批量删除允许删已发布菜单：版本快照一并删除，账不留孤儿。"""
        mid = self._draft("lunch")
        version.publish(self.conn, mid, "发布", serve_date="2026-12-09")
        self.assertEqual(len(version.history(self.conn, mid)), 1)
        with self.conn:
            repo.delete_menu(self.conn, mid)
        self.assertIsNone(repo.get_menu(self.conn, mid))
        self.assertEqual(repo.one(
            self.conn, "SELECT COUNT(*) AS c FROM menu_version WHERE menu_id = ?",
            (mid,))["c"], 0)
        self.assertEqual(repo.one(
            self.conn, "SELECT COUNT(*) AS c FROM menu_item WHERE menu_id = ?",
            (mid,))["c"], 0)
        self.assertEqual(inventory.verify_consistency(self.conn), [])

    def test_filter_by_keyword(self):
        mid = self._draft("lunch")
        version.publish(self.conn, mid, "发布", serve_date="2026-12-04",
                        meal_label="午间套餐")
        self.assertEqual(len(repo.list_menus(self.conn, None, "午间")), 1)
        self.assertEqual(len(repo.list_menus(self.conn, None, "2026-12-04")), 1)
        self.assertEqual(len(repo.list_menus(self.conn, None, "不存在")), 0)


class TestBatchOut(Base):
    """批量出库：单事务、任一条失败全量回滚。"""

    def _second(self) -> int:
        iid = repo.insert_ingredient(
            self.conn, name="大豆油", category="米面粮油", unit="kg",
            safety_stock=5, current_price=10.8, shelf_life_days=240,
            is_allergen=0)
        self.conn.commit()
        return iid

    def test_batch_out_success(self):
        oil = self._second()
        inventory.stock_in(self.conn, self.iid, 10)
        inventory.stock_in(self.conn, oil, 8)
        res = inventory.stock_out_many(
            self.conn, [(self.iid, 3), (oil, 2.5)], "tester", "后厨二班")
        self.assertEqual(res["count"], 2)
        self.assertAlmostEqual(res["total"], 5.5, places=3)
        self.assertAlmostEqual(repo.balance(self.conn, self.iid), 7.0, places=3)
        self.assertAlmostEqual(repo.balance(self.conn, oil), 5.5, places=3)
        self.assertEqual(inventory.verify_consistency(self.conn), [])

    def test_batch_out_rolls_back_on_failure(self):
        oil = self._second()
        inventory.stock_in(self.conn, self.iid, 10)
        inventory.stock_in(self.conn, oil, 2)
        before = repo.balance(self.conn, self.iid)
        with self.assertRaises(ServiceError):
            inventory.stock_out_many(self.conn, [(self.iid, 3), (oil, 99)])
        # 第一条也不能落下
        self.assertAlmostEqual(repo.balance(self.conn, self.iid), before, places=3)
        self.assertEqual(inventory.verify_consistency(self.conn), [])

    def test_batch_out_merges_duplicate_lines(self):
        inventory.stock_in(self.conn, self.iid, 10)
        res = inventory.stock_out_many(self.conn, [(self.iid, 1), (self.iid, 2)])
        self.assertEqual(res["count"], 1)
        self.assertAlmostEqual(repo.balance(self.conn, self.iid), 7.0, places=3)

    def test_batch_out_rejects_empty(self):
        with self.assertRaises(ServiceError):
            inventory.stock_out_many(self.conn, [])

    def test_single_out_error_mentions_name(self):
        inventory.stock_in(self.conn, self.iid, 1)
        with self.assertRaises(ServiceError) as ctx:
            inventory.stock_out(self.conn, self.iid, 5)
        self.assertIn("西红柿", str(ctx.exception))


class TestSeed(unittest.TestCase):
    def test_seed_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "s.db")
            db.migrate(conn)
            self.assertTrue(seed.seed(conn))
            self.assertFalse(seed.seed(conn))
            self.assertEqual(inventory.verify_consistency(conn), [])
            counts = repo.counts(conn)
            self.assertGreaterEqual(counts["ingredients"], 40)   # 常见配料齐备
            self.assertGreaterEqual(counts["dishes"], 6)
            self.assertGreater(counts["menus"], 0)
            conn.close()

    def test_seed_includes_market_staples(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "s2.db")
            db.migrate(conn)
            seed.seed(conn)
            names = {r["name"] for r in repo.list_ingredients(conn)}
            for expected in ("大豆油", "虾仁", "食盐", "酱油", "鸡胸肉", "豆腐"):
                self.assertIn(expected, names)
            # 演示菜品的成本已由配料回写
            for dish in repo.list_dishes_full(conn):
                self.assertGreater(float(dish["cost"]), 0)
            conn.close()


class TestDepartments(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "dept.db")
        db.migrate(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_seed_creates_default_departments(self):
        seed.seed(self.conn)
        names = repo.department_names(self.conn)
        self.assertGreaterEqual(len(names), 5)
        self.assertIn("后厨一班", names)

    def test_add_rename_and_deactivate(self):
        with self.conn:
            dept_id = repo.insert_department(self.conn, "夜宵档", "22:00-24:00")
        self.assertIn("夜宵档", repo.department_names(self.conn))

        with self.conn:
            repo.update_department(self.conn, dept_id, "夜宵组", "22:00-24:00")
        self.assertIn("夜宵组", repo.department_names(self.conn))
        self.assertNotIn("夜宵档", repo.department_names(self.conn))

        with self.conn:
            repo.set_department_active(self.conn, dept_id, False)
        self.assertNotIn("夜宵组", repo.department_names(self.conn))
        self.assertEqual(len(repo.list_departments(self.conn)), 1)   # 停用的仍可查

    def test_duplicate_name_rejected(self):
        with self.conn:
            repo.insert_department(self.conn, "面点间")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                repo.insert_department(self.conn, "面点间")

    def test_stock_out_accepts_department_name(self):
        seed.seed(self.conn)
        iid = repo.find_ingredient_by_name(self.conn, "番茄")["id"]
        res = inventory.stock_out(self.conn, int(iid), 1, "tester", "后厨二班")
        self.assertIn("balance", res)
        row = self.conn.execute("""
            SELECT note FROM stock_transaction WHERE tx_type = 'out'
            ORDER BY id DESC LIMIT 1
        """).fetchone()
        self.assertEqual(row["note"], "后厨二班")


if __name__ == "__main__":
    unittest.main()
