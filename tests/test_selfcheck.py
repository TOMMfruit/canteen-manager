"""综合体检测试：分组、结论分级、修复与文本报告。

体检是程序内建能力（core/services/selfcheck.py），这里盯住三件事：
  1) 空库/亏本/余量不符能被判成「异常」，不会被静默放过
  2) 结论文案与分数跟明细一致，界面和命令行读同一份数据
  3) 一键修复真的能把余量改回流水之和
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core import db, repo
from core.services import catalog, inventory, selfcheck


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "check.db")
        db.migrate(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _seed(self) -> dict:
        with self.conn:
            self.conn.execute("INSERT INTO warehouse(id, name, kind) "
                              "VALUES (1, '主仓', '仓库')")
            self.conn.execute("INSERT INTO unit(name, base_unit, factor) "
                              "VALUES ('kg', 'kg', 1)")
        self.conn.commit()
        ing = repo.insert_ingredient(
            self.conn, name="土豆", category="蔬菜", unit="kg",
            safety_stock=5, current_price=3.2, shelf_life_days=30, is_allergen=0)
        dish = repo.insert_dish(self.conn, "醋溜土豆丝", "素菜", 6.0)
        catalog.add_item(self.conn, dish, ing, 0.2, 0.9)
        self.conn.commit()
        inventory.stock_in(self.conn, ing, 30, unit_price=3.2,
                           supplier="测试", operator="tester")
        self.conn.commit()
        return {"ing": ing, "dish": dish}

    def _item(self, report: dict, label: str) -> dict:
        return next(i for i in report["items"] if i["label"] == label)


class TestEmpty(Base):
    def test_empty_db_is_error(self):
        report = selfcheck.run(self.conn)
        self.assertFalse(report["passed"])
        self.assertEqual(report["level"], "error")
        self.assertEqual(self._item(report, "基础数据量")["level"], "error")
        self.assertIn("空库", self._item(report, "基础数据量")["advice"])

    def test_render_text_has_verdict(self):
        text = selfcheck.render_text(selfcheck.run(self.conn))
        self.assertIn("综合体检", text)
        self.assertIn("结论：", text)


class TestHealthy(Base):
    def test_clean_data_passes(self):
        self._seed()
        report = selfcheck.run(self.conn)
        self.assertTrue(report["passed"], report["summary"])
        self.assertEqual(report["counts"]["error"], 0)
        # 只剩「未来没排菜单」这一条提醒，扣 5 分是正确的
        self.assertEqual(report["counts"]["warn"], 1)
        self.assertEqual(report["score"], 95)
        labels = {i["label"] for i in report["items"]}
        for need in ("基础数据量", "批次余量 vs 流水", "外键完整性",
                     "流水防改保护", "菜品成本与毛利", "库存水位",
                     "待办预警", "菜单排期"):
            self.assertIn(need, labels)

    def test_groups_cover_every_item(self):
        self._seed()
        report = selfcheck.run(self.conn)
        self.assertEqual({i["group"] for i in report["items"]},
                         set(selfcheck.GROUPS))
        self.assertEqual(sum(report["counts"].values()), len(report["items"]))


class TestProblems(Base):
    def test_loss_dish_blocks(self):
        ctx = self._seed()
        self.conn.execute("UPDATE dish SET sale_price = 0.5 WHERE id = ?",
                          (ctx["dish"],))
        self.conn.commit()
        report = selfcheck.run(self.conn)
        item = self._item(report, "菜品成本与毛利")
        self.assertEqual(item["level"], "error")
        self.assertIn("毛利体检", item["advice"])
        self.assertFalse(report["passed"])
        self.assertLess(report["score"], 100)

    def test_missing_recipe_is_warn_only(self):
        self._seed()
        repo.insert_dish(self.conn, "没配料表", "素菜", 5.0)
        self.conn.commit()
        report = selfcheck.run(self.conn)
        self.assertEqual(self._item(report, "菜品成本与毛利")["level"], "warn")
        self.assertTrue(report["passed"])              # 提醒不挡使用
        self.assertFalse(selfcheck.run(self.conn, strict=True)["passed"])

    def test_no_future_menu_is_warn(self):
        self._seed()
        report = selfcheck.run(self.conn)
        self.assertEqual(self._item(report, "菜单排期")["level"], "warn")
        self.assertIn("智能配餐", self._item(report, "菜单排期")["advice"])

    def test_tampered_batch_detected_and_fixed(self):
        ctx = self._seed()
        inventory.stock_in(self.conn, ctx["ing"], 10, unit_price=3.0,
                           supplier="测试", operator="tester")
        self.conn.commit()
        self.conn.execute("UPDATE stock_batch SET remaining = 99 "
                          "WHERE id = (SELECT MAX(id) FROM stock_batch)")
        self.conn.commit()

        report = selfcheck.run(self.conn)
        self.assertEqual(self._item(report, "批次余量 vs 流水")["level"], "error")
        self.assertEqual(selfcheck.fix_consistency(self.conn), 1)
        self.assertEqual(
            self._item(selfcheck.run(self.conn), "批次余量 vs 流水")["level"], "ok")

    def test_fix_is_noop_on_clean_data(self):
        self._seed()
        inventory.stock_in(self.conn, self._ing_first(), 4, unit_price=3.0,
                           supplier="测试", operator="tester")
        self.conn.commit()
        self.assertEqual(selfcheck.fix_consistency(self.conn), 0)

    def _ing_first(self) -> int:
        return int(self.conn.execute(
            "SELECT id FROM ingredient ORDER BY id LIMIT 1").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
