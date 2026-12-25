"""收支、工资与经营分析测试：口径、事务、防重复发放、报表取数。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from core import db, repo
from core.data import finance as fin
from core.errors import ServiceError
from core.services import analytics, catalog, finance, inventory, reports, smart

TODAY = date.today()
MONTH = TODAY.strftime("%Y-%m")
LAST_MONTH = (TODAY.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "fin.db")
        db.migrate(self.conn)
        with self.conn:
            self.conn.execute("INSERT INTO warehouse(id, name, kind) "
                              "VALUES (1, '主仓', '仓库')")
            self.conn.execute("INSERT INTO unit(name, base_unit, factor) "
                              "VALUES ('kg', 'kg', 1)")

        self.ing = {}
        for name, cat, price in (("大米", "米面粮油", 5.0), ("猪肉", "肉类", 24.0),
                                 ("豆腐", "豆制品", 4.5), ("土豆", "蔬菜", 3.2)):
            self.ing[name] = repo.insert_ingredient(
                self.conn, name=name, category=cat, unit="kg", safety_stock=10,
                current_price=price, shelf_life_days=30, is_allergen=0)
        self.conn.commit()

        self.dish = {}
        self.dish["白米饭"] = self._dish("白米饭", "主食", 1.5, [("大米", 0.12, 1.0)])
        self.dish["红烧肉"] = self._dish("红烧肉", "荤菜", 14.0, [("猪肉", 0.15, 0.95)])
        self.dish["麻婆豆腐"] = self._dish("麻婆豆腐", "半荤", 7.0,
                                          [("豆腐", 0.18, 1.0), ("猪肉", 0.03, 0.95)])
        self.dish["土豆丝"] = self._dish("醋溜土豆丝", "素菜", 4.0,
                                        [("土豆", 0.2, 0.85)])

        self.emp = {}
        for idx, (name, base, allow, ins) in enumerate((
                ("张伟", 6000, 800, 600), ("李娜", 4800, 500, 480),
                ("王强", 0, 0, 0)), start=1):
            cur = self.conn.execute("""
                INSERT INTO employee(emp_no, name, gender, dept, position,
                                     hire_date, status, base_salary, post_allow, insurance)
                VALUES (?, ?, '男', '后厨', '厨师', '2025-01-01', '在职', ?, ?, ?)
            """, (f"EMP{idx:04d}", name, base, allow, ins))
            self.emp[name] = int(cur.lastrowid)
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    # ---------------------------------------------------------- 助手
    def _dish(self, name, cat, price, recipe) -> int:
        dish_id = repo.insert_dish(self.conn, name, cat, price)
        for ing, net, rate in recipe:
            catalog.add_item(self.conn, dish_id, self.ing[ing], net, rate)
        self.conn.commit()
        return dish_id

    def _sale(self, dish_name: str, portions: int, day: str | None = None,
              meal: str = "lunch") -> int:
        return finance.record_sale(self.conn, {
            "sale_date": day or TODAY.isoformat(),
            "meal_type": meal, "dish_id": self.dish[dish_name],
            "portions": portions, "channel": "刷卡",
        }, "tester")

    def _expense(self, amount: float, category: str = "水电燃气",
                 day: str | None = None) -> int:
        return finance.record_expense(self.conn, {
            "expense_date": day or TODAY.isoformat(),
            "category": category, "amount": amount, "payee": "测试",
        }, "tester")


class TestSchema(Base):
    def test_version_and_tables(self):
        # 版本号是「等于当前 SCHEMA_VERSION」而不是写死数字：加表就该跟着往上走
        from core.db import SCHEMA_VERSION
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone()[0],
                         SCHEMA_VERSION)
        for table in ("sale_record", "expense_record", "payroll_record",
                      "canteen_window", "work_post"):
            row = self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
            self.assertIsNotNone(row, f"缺表 {table}")

    def test_employee_salary_columns(self):
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(employee)")}
        self.assertTrue({"base_salary", "post_allow", "insurance"} <= cols)


class TestSales(Base):
    def test_amount_from_portions(self):
        sale_id = self._sale("红烧肉", 20)
        row = fin.get_sale(self.conn, sale_id)
        self.assertAlmostEqual(float(row["amount"]), 280.0)   # 20 × 14
        self.assertEqual(row["dish_name"], "红烧肉")
        self.assertEqual(row["category"], "荤菜")
        self.assertAlmostEqual(float(row["unit_price"]), 14.0)

    def test_amount_only(self):
        sale_id = finance.record_sale(self.conn, {
            "sale_date": TODAY.isoformat(), "meal_type": "dinner",
            "amount": "1234.5", "channel": "现金"}, "tester")
        row = fin.get_sale(self.conn, sale_id)
        self.assertAlmostEqual(float(row["amount"]), 1234.5)
        self.assertIsNone(row["dish_id"])

    def test_requires_portions_or_amount(self):
        with self.assertRaises(ServiceError):
            finance.record_sale(self.conn, {
                "sale_date": TODAY.isoformat(), "meal_type": "lunch",
                "dish_id": self.dish["红烧肉"]}, "tester")

    def test_dish_without_recipe_rejected(self):
        dish_id = repo.insert_dish(self.conn, "无配料菜", "素菜", 5.0)
        self.conn.commit()
        with self.assertRaises(ServiceError):
            finance.record_sale(self.conn, {
                "sale_date": TODAY.isoformat(), "meal_type": "lunch",
                "dish_id": dish_id, "portions": 5}, "tester")

    def test_delete_sale(self):
        sale_id = self._sale("白米饭", 10)
        finance.delete_sale(self.conn, sale_id, "tester")
        self.assertIsNone(fin.get_sale(self.conn, sale_id))
        with self.assertRaises(ServiceError):
            finance.delete_sale(self.conn, sale_id, "tester")

    def test_quick_sale_skips_dishes_without_recipe(self):
        empty = repo.insert_dish(self.conn, "无配料菜", "素菜", 5.0)
        self.conn.commit()
        res = finance.quick_sale(self.conn, [self.dish["白米饭"], empty],
                                 TODAY.isoformat(), "lunch", "tester")
        self.assertEqual(res["done"], 1)
        self.assertEqual(len(res["skipped"]), 1)

    def test_invalid_meal_type(self):
        with self.assertRaises(ServiceError):
            finance.record_sale(self.conn, {
                "sale_date": TODAY.isoformat(), "meal_type": "宵夜",
                "amount": 10}, "tester")


class TestExpense(Base):
    def test_record_and_delete(self):
        expense_id = self._expense(120.5)
        rows = fin.list_expenses(self.conn, TODAY.isoformat(), TODAY.isoformat())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "手工")
        finance.delete_expense(self.conn, expense_id, "tester")
        self.assertEqual(len(fin.list_expenses(self.conn)), 0)

    def test_amount_must_be_positive(self):
        with self.assertRaises(ServiceError):
            self._expense(0)

    def test_auto_source_locked(self):
        with self.conn:
            expense_id = fin.insert_expense(self.conn, {
                "expense_date": TODAY.isoformat(), "category": "食材采购",
                "amount": 300, "payee": "供应商", "method": "转账",
                "note": "", "source": "采购自动", "ref_type": "receiving",
                "ref_id": 1, "operator": "tester"})
        with self.assertRaises(ServiceError):
            finance.delete_expense(self.conn, expense_id, "tester")

    def test_purchase_expense_idempotent(self):
        first = finance.add_purchase_expense(self.conn, TODAY.isoformat(), 500,
                                             "供应商", 99)
        again = finance.add_purchase_expense(self.conn, TODAY.isoformat(), 500,
                                             "供应商", 99)
        self.assertIsNotNone(first)
        self.assertIsNone(again)          # 同一张收货单不会记两次


class TestPayroll(Base):
    def test_generate_uses_salary_and_skips_zero(self):
        res = finance.generate_payroll(self.conn, MONTH, "tester", std_days=22)
        self.assertEqual(res["made"], 2)            # 王强薪资为 0，跳过
        self.assertEqual(len(res["skipped"]), 1)
        row = fin.get_payroll(self.conn, MONTH, self.emp["张伟"])
        self.assertAlmostEqual(float(row["gross"]), 6800.0)   # 6000 + 800
        self.assertAlmostEqual(float(row["net"]), 6200.0)     # 6800 − 600

    def test_attendance_deduction(self):
        # 缺勤 2 天、请假 2 天：扣 (6000/22) × (2 + 2×0.5)
        for day_no, status in ((1, "缺勤"), (2, "缺勤"), (3, "请假"), (4, "请假")):
            with self.conn:
                self.conn.execute("""
                    INSERT INTO attendance_record(employee_id, work_date, status)
                    VALUES (?, ?, ?)
                """, (self.emp["张伟"], f"{MONTH}-{day_no:02d}", status))
        finance.generate_payroll(self.conn, MONTH, "tester", std_days=22)
        row = fin.get_payroll(self.conn, MONTH, self.emp["张伟"])
        self.assertAlmostEqual(float(row["attendance_deduct"]),
                               round(6000 / 22 * 3, 2))
        self.assertAlmostEqual(float(row["gross"]),
                               round(6000 + 800 - 6000 / 22 * 3, 2))

    def test_regenerate_does_not_overwrite_paid(self):
        finance.generate_payroll(self.conn, MONTH, "tester")
        row = fin.get_payroll(self.conn, MONTH, self.emp["张伟"])
        finance.pay_payroll(self.conn, int(row["id"]), "tester")
        res = finance.generate_payroll(self.conn, MONTH, "tester")
        self.assertEqual(res["made"], 0)
        self.assertGreaterEqual(res["kept"], 2)

    def test_pay_writes_expense_and_locks(self):
        finance.generate_payroll(self.conn, MONTH, "tester")
        row = fin.get_payroll(self.conn, MONTH, self.emp["张伟"])
        res = finance.pay_payroll(self.conn, int(row["id"]), "tester")
        self.assertAlmostEqual(res["amount"], 6200.0)
        expenses = fin.list_expenses(self.conn, category="人工工资")
        self.assertEqual(len(expenses), 1)
        self.assertEqual(expenses[0]["source"], "工资发放")
        with self.assertRaises(ServiceError):        # 不能重复发放
            finance.pay_payroll(self.conn, int(row["id"]), "tester")
        with self.assertRaises(ServiceError):        # 已发不能改
            finance.update_payroll(self.conn, int(row["id"]), {"bonus": 100}, "tester")

    def test_pay_month_and_revoke(self):
        finance.generate_payroll(self.conn, MONTH, "tester")
        res = finance.pay_month(self.conn, MONTH, "tester")
        self.assertEqual(res["paid"], 2)
        self.assertAlmostEqual(res["amount"], 6200.0 + 4820.0)
        rows = fin.list_payroll(self.conn, MONTH)
        self.assertTrue(all(r["status"] == "已发" for r in rows))

        first = rows[0]
        finance.revoke_payroll(self.conn, int(first["id"]), "tester")
        back = fin.get_payroll_by_id(self.conn, int(first["id"]))
        self.assertEqual(back["status"], "待发")
        self.assertEqual(len(fin.list_expenses(self.conn, category="人工工资")), 1)

    def test_update_recomputes(self):
        finance.generate_payroll(self.conn, MONTH, "tester")
        row = fin.get_payroll(self.conn, MONTH, self.emp["李娜"])
        finance.update_payroll(self.conn, int(row["id"]),
                               {"overtime_pay": 200, "bonus": 100,
                                "other_deduct": 50}, "tester")
        new = fin.get_payroll_by_id(self.conn, int(row["id"]))
        self.assertAlmostEqual(float(new["gross"]), 4800 + 500 + 200 + 100)
        self.assertAlmostEqual(float(new["net"]), 4800 + 500 + 300 - 480 - 50)

    def test_bad_month(self):
        with self.assertRaises(ServiceError):
            finance.generate_payroll(self.conn, "2026-13", "tester")


class TestSummary(Base):
    def test_daily_and_monthly(self):
        day = TODAY.isoformat()
        self._sale("红烧肉", 10)           # 140
        self._sale("白米饭", 20)           # 30
        self._expense(50, "水电燃气")
        stat = finance.summary(self.conn, day, day)
        self.assertAlmostEqual(stat["income"], 170.0)
        self.assertAlmostEqual(stat["expense"], 50.0)
        self.assertAlmostEqual(stat["profit"], 120.0)
        self.assertAlmostEqual(stat["margin"], round(120 / 170 * 100, 1))

        day_row = finance.daily_rows(self.conn, day, day)[0]
        self.assertAlmostEqual(float(day_row["income"]), 170.0)
        self.assertAlmostEqual(float(day_row["profit"]), 120.0)

        month_row = finance.monthly_rows(self.conn, 3)[0]
        self.assertEqual(month_row["ym"], MONTH)
        self.assertAlmostEqual(float(month_row["income"]), 170.0)
        self.assertEqual(int(month_row["portions"]), 30)

    def test_payroll_counts_as_expense(self):
        finance.generate_payroll(self.conn, MONTH, "tester")
        finance.pay_month(self.conn, MONTH, "tester")
        stat = finance.summary(self.conn, f"{MONTH}-01",
                              f"{MONTH}-28")
        self.assertAlmostEqual(stat["payroll"], 11020.0)
        self.assertLess(stat["profit"], 0)

    def test_breakdown(self):
        self._sale("红烧肉", 5, meal="lunch")
        self._sale("白米饭", 5, meal="dinner")
        self._expense(80, "清洁消杀")
        data = finance.breakdown(self.conn, TODAY.isoformat(), TODAY.isoformat())
        meals = {m["name"]: m["amount"] for m in data["meal"]}
        self.assertIn("午餐", meals)
        self.assertIn("晚餐", meals)
        cats = {c["name"]: c["amount"] for c in data["expense"]}
        self.assertAlmostEqual(cats["清洁消杀"], 80.0)

    def test_overview(self):
        self._sale("红烧肉", 10)
        data = finance.overview(self.conn)
        self.assertAlmostEqual(data["today"]["income"], 140.0)
        self.assertEqual(data["month_label"], MONTH)

    @unittest.skipUnless(TODAY.month > 1, "1 月份没法比较「上月」与「今年」")
    def test_year_equals_sum_of_months(self):
        """「今年」必须等于各月之和，且不小于「上月」。

        这条是为了钉住口径：全年不是「月均 × 12」，而是从 1 月 1 日累计的
        实有流水；日表、月表、指标卡三处必须互相对得上。
        """
        first = TODAY.replace(day=1)
        prev_last = first - timedelta(days=1)
        prev_first = prev_last.replace(day=1)
        self._sale("红烧肉", 10, day=prev_first.isoformat())    # 140
        self._sale("红烧肉", 5, day=prev_last.isoformat())      # 70
        self._sale("白米饭", 20, day=TODAY.isoformat())         # 30
        self._expense(60, "水电燃气", day=prev_last.isoformat())

        year_start = TODAY.replace(month=1, day=1).isoformat()
        year = finance.summary(self.conn, year_start, TODAY.isoformat())
        self.assertAlmostEqual(year["income"], 240.0)
        self.assertAlmostEqual(year["expense"], 60.0)

        months = {row["ym"]: float(row["income"])
                  for row in finance.monthly_rows(self.conn, 12)}
        self.assertAlmostEqual(sum(months.values()), year["income"], places=2)

        last = finance.summary(self.conn, prev_first.isoformat(),
                               prev_last.isoformat())
        self.assertAlmostEqual(last["income"], 210.0)
        self.assertGreaterEqual(year["income"], last["income"])

        days = finance.daily_rows(self.conn, year_start, TODAY.isoformat())
        self.assertAlmostEqual(sum(float(r["income"]) for r in days),
                               year["income"], places=2)
        self.assertAlmostEqual(sum(float(r["expense"]) for r in days),
                               year["expense"], places=2)


class TestAnalytics(Base):
    def setUp(self) -> None:
        super().setUp()
        for _ in range(6):
            self._sale("红烧肉", 30)
            self._sale("麻婆豆腐", 40)
        self._sale("土豆丝", 2)

    def test_sales_rank(self):
        rows = analytics.sales_rank(self.conn, limit=10)
        self.assertEqual(rows[0]["name"], "麻婆豆腐")     # 240 份 > 180 份
        self.assertGreater(rows[0]["margin"], 0)
        self.assertAlmostEqual(rows[0]["per_day"], round(240 / 30, 1))

    def test_category_sales(self):
        rows = {r["category"]: r for r in analytics.category_sales(self.conn)}
        self.assertIn("荤菜", rows)
        self.assertAlmostEqual(sum(r["share"] for r in rows.values()), 100.0, places=0)

    def test_usage_from_sales(self):
        usage = fin.ingredient_usage_from_sales(self.conn, 30)
        # 红烧肉 180 份 × 0.15 / 0.95 ≈ 28.4 kg 猪肉；麻婆豆腐另加 240×0.03/0.95
        pork = usage.get(self.ing["猪肉"], 0)
        self.assertGreater(pork, 30)
        tofu = usage.get(self.ing["豆腐"], 0)
        self.assertGreater(tofu, 40)         # 麻婆豆腐 240 份 × 0.18

    def test_usage_compare_flags(self):
        rows = analytics.usage_compare(self.conn, 30)
        self.assertTrue(rows)
        pork = next(r for r in rows if r["name"] == "猪肉")
        self.assertEqual(pork["by_sales"] > 0, True)
        self.assertEqual(pork["out"], 0.0)

    def test_restock_advice(self):
        advice = analytics.restock_advice(self.conn, 7, 30)
        self.assertTrue(advice)
        self.assertGreater(advice[0]["suggest_qty"], 0)
        self.assertIn("日均", advice[0]["reason"])

    def test_slow_movers(self):
        rows = analytics.slow_movers(self.conn, 30, min_portions=10)
        names = [r["name"] for r in rows]
        self.assertIn("醋溜土豆丝", names)
        self.assertNotIn("红烧肉", names)

    def test_purchase_stats(self):
        inventory.stock_in(self.conn, self.ing["猪肉"], 30, unit_price=24,
                           supplier="测试", operator="tester")
        self.conn.commit()
        rows = analytics.purchase_stats(self.conn)
        pork = next(r for r in rows if r["name"] == "猪肉")
        self.assertAlmostEqual(float(pork["amount"]), 720.0)

    def test_insights_and_summary(self):
        tips = analytics.insights(self.conn, 30)
        self.assertTrue(any(t["title"] == "畅销第一" for t in tips))
        stat = analytics.summary(self.conn, 30)
        self.assertGreater(stat["income"], 0)
        self.assertGreater(stat["sold_dishes"], 0)

    def test_smart_purchase_uses_sales(self):
        rows = smart.purchase_suggestions(self.conn, 7)
        self.assertTrue(rows)
        self.assertIn(rows[0]["source"], ("销量反推", "菜单计划", "历史出库"))

    def test_smart_menu_heat(self):
        plan = smart.suggest_menu(self.conn, days=1, meals=("lunch",))
        items = [i for m in plan["days"][0]["meals"] for i in m["items"]]
        self.assertTrue(items)
        self.assertTrue(all("heat" in i for i in items))


class TestReports(Base):
    def test_new_groups_and_reports(self):
        groups = reports.groups()
        self.assertIn("收支与利润", groups)
        self.assertIn("经营分析", groups)
        for code in ("daily_profit", "monthly_profit", "expense_ledger",
                     "payroll_ledger", "dish_sales", "ingredient_purchase",
                     "slow_dish", "restock_plan"):
            self.assertIn(code, reports.REPORTS)

    def test_report_rows(self):
        self._sale("红烧肉", 12)
        self._expense(66, "清洁消杀")
        finance.generate_payroll(self.conn, MONTH, "tester")
        start = (TODAY - timedelta(days=5)).isoformat()
        daily = reports.run(self.conn, "daily_profit", start=start,
                            end=TODAY.isoformat())
        self.assertGreaterEqual(daily["count"], 1)
        self.assertAlmostEqual(daily["totals"]["income"],
                               sum(float(r["income"]) for r in daily["rows"]))

        payroll = reports.run(self.conn, "payroll_ledger",
                              start=f"{MONTH}-01", end=f"{MONTH}-28")
        self.assertEqual(payroll["count"], 2)

        rank = reports.run(self.conn, "dish_sales", start=start,
                           end=TODAY.isoformat())
        self.assertEqual(rank["rows"][0]["name"], "红烧肉")


class TestSeedFinance(unittest.TestCase):
    """种子数据要能让页面一打开就有内容，且重复跑不翻倍。"""

    def test_seed_is_idempotent(self) -> None:
        from core.services import seed
        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name) / "seed.db")
        db.migrate(conn)
        seed.seed(conn)
        counts = tuple(conn.execute(
            f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("sale_record", "expense_record", "payroll_record"))
        self.assertTrue(all(c > 0 for c in counts), counts)
        seed.seed(conn)
        again = tuple(conn.execute(
            f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("sale_record", "expense_record", "payroll_record"))
        self.assertEqual(counts, again)
        conn.close()
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
