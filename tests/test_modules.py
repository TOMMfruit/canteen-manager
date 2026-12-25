"""新业务域回归测试：采购全流程、员工健康证、食安台账、权限、报表导出。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

from core import db, repo
from core.data import supply as supply_data
from core.errors import ServiceError
from core.services import (alerts, auth, food, hr, records, reports,
                           seed, supply)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.conn = db.connect(self.dir / "test.db")
        db.migrate(self.conn)
        with self.conn:
            self.conn.execute("INSERT INTO warehouse(id, name, kind) "
                              "VALUES (1, '主仓', '仓库')")
            self.conn.execute("INSERT INTO unit(name, base_unit, factor) "
                              "VALUES ('kg', 'kg', 1)")
        self.iid = repo.insert_ingredient(
            self.conn, name="西红柿", category="蔬菜", unit="kg", safety_stock=8,
            current_price=5.0, shelf_life_days=10, is_allergen=0)
        self.pork = repo.insert_ingredient(
            self.conn, name="猪肉", category="肉类", unit="kg", safety_stock=5,
            current_price=24.0, shelf_life_days=3, is_allergen=0)
        self.conn.commit()
        self.conn.execute("INSERT INTO dict_type(code, name) VALUES ('x','x')")
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    # ------------------------------------------------------------ 帮手
    def _supplier(self, name: str = "测试供应商") -> int:
        return supply.save_supplier(self.conn, {
            "name": name, "category": "蔬菜", "contact": "张三",
            "phone": "13800000000", "rating": "合格",
            "contract_start": "2026-01-01", "contract_end": "2026-12-31",
        }, "tester")

    def _order(self, qty: float = 10) -> tuple[int, int]:
        sid = self._supplier()
        order_id = supply.create_order(self.conn, {
            "supplier_id": sid, "order_date": date.today().isoformat(),
            "expect_date": (date.today() + timedelta(days=1)).isoformat(),
        }, [{"ingredient_id": self.pork, "qty": qty, "unit_price": 24.0}], "tester")
        item = self.conn.execute(
            "SELECT * FROM purchase_order_item WHERE order_id = ?",
            (order_id,)).fetchone()
        return order_id, int(item["id"])


class TestSupplier(Base):
    def test_duplicate_name_rejected(self):
        self._supplier("同名公司")
        with self.assertRaises(ServiceError):
            self._supplier("同名公司")

    def test_contract_end_before_start_rejected(self):
        with self.assertRaises(ServiceError):
            supply.save_supplier(self.conn, {
                "name": "倒签合同", "contract_start": "2026-06-01",
                "contract_end": "2026-01-01"}, "tester")

    def test_inactive_supplier_cannot_order(self):
        sid = self._supplier()
        supply.set_supplier_active(self.conn, sid, False, "tester")
        with self.assertRaises(ServiceError):
            supply.create_order(self.conn, {
                "supplier_id": sid, "order_date": date.today().isoformat()},
                [{"ingredient_id": self.pork, "qty": 1}], "tester")


class TestPurchaseFlow(Base):
    def _request(self) -> int:
        req_id = supply.create_request(self.conn, {
            "req_date": date.today().isoformat(), "dept": "后厨一班",
            "requester": "张三", "need_date": (date.today()
                                               + timedelta(days=1)).isoformat(),
            "reason": "备料",
        }, [{"ingredient_id": self.pork, "qty": 12, "unit_price": 24.0}], "tester")
        return req_id

    def test_request_status_flow(self):
        req_id = self._request()
        row = self.conn.execute("SELECT * FROM purchase_request WHERE id = ?",
                                (req_id,)).fetchone()
        self.assertEqual(row["status"], "待审批")
        supply.approve_request(self.conn, req_id, True, "同意", "tester")
        row = self.conn.execute("SELECT status FROM purchase_request WHERE id = ?",
                                (req_id,)).fetchone()
        self.assertEqual(row["status"], "已批准")

    def test_reject_requires_reason(self):
        req_id = self._request()
        with self.assertRaises(ServiceError):
            supply.approve_request(self.conn, req_id, False, "  ", "tester")

    def test_request_cannot_be_approved_twice(self):
        req_id = self._request()
        supply.approve_request(self.conn, req_id, True, "同意", "tester")
        with self.assertRaises(ServiceError):
            supply.approve_request(self.conn, req_id, True, "同意", "tester")

    def test_order_from_request_marks_request_ordered(self):
        req_id = self._request()
        supply.approve_request(self.conn, req_id, True, "同意", "tester")
        sid = self._supplier()
        order_id = supply.create_order_from_request(self.conn, req_id, sid,
                                                    date.today().isoformat(), "tester")
        self.assertGreater(order_id, 0)
        status = self.conn.execute(
            "SELECT status FROM purchase_request WHERE id = ?", (req_id,)).fetchone()[0]
        self.assertEqual(status, "已下单")

    def test_receive_requires_certificates(self):
        order_id, item_id = self._order()
        with self.assertRaises(ServiceError):
            supply.receive(self.conn, order_id, {
                "receive_date": date.today().isoformat(), "inspector": "李四",
                "cert_ok": 0}, [{"order_item_id": item_id, "qty": 10}], "tester")
        # 失败后库存不能留下痕迹
        self.assertEqual(repo.balance(self.conn, self.pork), 0)

    def test_receive_creates_batch_and_completes_order(self):
        order_id, item_id = self._order()
        result = supply.receive(self.conn, order_id, {
            "receive_date": date.today().isoformat(), "receiver": "王五",
            "inspector": "李四", "cert_ok": 1, "bill_no": "FP001",
        }, [{"order_item_id": item_id, "qty": 10, "unit_price": 24.0,
             "production_date": date.today().isoformat()}], "tester")
        self.assertEqual(result["total"], 240.0)
        self.assertEqual(repo.balance(self.conn, self.pork), 10)
        status = self.conn.execute(
            "SELECT status FROM purchase_order WHERE id = ?", (order_id,)).fetchone()[0]
        self.assertEqual(status, "已完成")
        # 批次到期日按保质期 3 天推算
        batch = self.conn.execute(
            "SELECT * FROM stock_batch WHERE ingredient_id = ?",
            (self.pork,)).fetchone()
        self.assertEqual(batch["expire_date"],
                         (date.today() + timedelta(days=3)).isoformat())
        self.assertEqual(batch["supplier_id"] is not None, True)

    def test_partial_receive_keeps_order_open(self):
        order_id, item_id = self._order(qty=10)
        supply.receive(self.conn, order_id, {
            "receive_date": date.today().isoformat(), "inspector": "李四",
            "cert_ok": 1}, [{"order_item_id": item_id, "qty": 4}], "tester")
        status = self.conn.execute(
            "SELECT status FROM purchase_order WHERE id = ?", (order_id,)).fetchone()[0]
        self.assertEqual(status, "部分收货")
        self.assertEqual(repo.balance(self.conn, self.pork), 4)

    def test_over_receive_rejected(self):
        order_id, item_id = self._order(qty=5)
        with self.assertRaises(ServiceError):
            supply.receive(self.conn, order_id, {
                "receive_date": date.today().isoformat(), "inspector": "李四",
                "cert_ok": 1}, [{"order_item_id": item_id, "qty": 6}], "tester")

    def test_return_goods_rolls_back_stock(self):
        order_id, item_id = self._order(qty=10)
        result = supply.receive(self.conn, order_id, {
            "receive_date": date.today().isoformat(), "inspector": "李四",
            "cert_ok": 1}, [{"order_item_id": item_id, "qty": 10}], "tester")
        ret = supply.return_goods(self.conn, result["receiving_id"], self.pork, 3,
                                  "变质", "王五", "tester")
        self.assertEqual(ret["balance"], 7)
        self.assertTrue(ret["return_no"].startswith("RT"))

    def test_cancel_order_after_full_receive_rejected(self):
        order_id, item_id = self._order(qty=2)
        supply.receive(self.conn, order_id, {
            "receive_date": date.today().isoformat(), "inspector": "李四",
            "cert_ok": 1}, [{"order_item_id": item_id, "qty": 2}], "tester")
        with self.assertRaises(ServiceError):
            supply.cancel_order(self.conn, order_id, "不想要了", "tester")


class TestHR(Base):
    def _employee(self, name: str = "张三") -> int:
        return hr.save_employee(self.conn, {
            "name": name, "dept": "后厨一班", "position": "厨师",
            "hire_date": "2026-01-01"}, "tester")

    def test_emp_no_generated_and_unique(self):
        first = self._employee("张三")
        emp_no = self.conn.execute("SELECT emp_no FROM employee WHERE id = ?",
                                   (first,)).fetchone()[0]
        self.assertTrue(emp_no)
        with self.assertRaises(ServiceError):
            hr.save_employee(self.conn, {"name": "李四", "emp_no": emp_no}, "tester")

    def test_status_change_writes_change_record(self):
        emp = self._employee()
        hr.set_status(self.conn, emp, "离职", "合同到期", "tester")
        rows = self.conn.execute(
            "SELECT * FROM employee_change WHERE employee_id = ?", (emp,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["change_type"], "离职")
        with self.assertRaises(ServiceError):
            hr.set_status(self.conn, emp, "离职", "", "tester")

    def test_delete_requires_resigned(self):
        emp = self._employee()
        with self.assertRaises(ServiceError):
            hr.delete_employee(self.conn, emp, "tester")
        hr.set_status(self.conn, emp, "离职", "离职", "tester")
        hr.delete_employee(self.conn, emp, "tester")
        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM employee WHERE id = ?", (emp,)).fetchone())

    def test_cert_badge_and_alert(self):
        emp = self._employee()
        expire = (date.today() + timedelta(days=10)).isoformat()
        hr.add_cert(self.conn, emp, {"cert_no": "JK001", "expire_date": expire},
                    "tester")
        text, tag = hr.cert_badge(expire)
        self.assertEqual(tag, "warn")
        self.assertIn("10", text)
        alerts.refresh(self.conn, "tester")
        kinds = [r["kind"] for r in self.conn.execute("SELECT kind FROM alert")]
        self.assertIn("健康证", kinds)

    def test_salary_fields_saved_and_audited(self):
        emp = hr.save_employee(self.conn, {
            "name": "薪酬测试", "dept": "后厨一班", "position": "厨师",
            "hire_date": "2026-01-01", "base_salary": "5200",
            "post_allow": "400", "insurance": "500"}, "tester")
        row = self.conn.execute(
            "SELECT base_salary, post_allow, insurance FROM employee WHERE id = ?",
            (emp,)).fetchone()
        self.assertEqual(tuple(row), (5200.0, 400.0, 500.0))

        hr.set_salary(self.conn, emp, 5600, 500, 520, "转正", "tester")
        row = self.conn.execute(
            "SELECT base_salary, post_allow, insurance FROM employee WHERE id = ?",
            (emp,)).fetchone()
        self.assertEqual(tuple(row), (5600.0, 500.0, 520.0))
        detail = self.conn.execute(
            "SELECT detail FROM audit_log WHERE action = '调整薪资标准' "
            "ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertIn("转正", detail)
        self.assertIn("5600", detail)

    def test_salary_zero_and_unchanged_rejected(self):
        emp = self._employee()
        with self.assertRaises(ServiceError):
            hr.set_salary(self.conn, emp, 0, 0, 0, "", "tester")
        hr.set_salary(self.conn, emp, 4500, 300, 400, "", "tester")
        with self.assertRaises(ServiceError):
            hr.set_salary(self.conn, emp, 4500, 300, 400, "", "tester")

    def test_cert_expire_before_issue_rejected(self):
        emp = self._employee()
        with self.assertRaises(ServiceError):
            hr.add_cert(self.conn, emp, {"cert_no": "J1", "issue_date": "2026-06-01",
                                         "expire_date": "2026-01-01"}, "tester")

    def test_morning_check_abnormal_requires_handling(self):
        emp = self._employee()
        with self.assertRaises(ServiceError):
            records.save(self.conn, "check", {
                "check_date": date.today().isoformat(), "temperature": 37.8,
                "health_status": "感冒"}, "tester", parent_id=emp)
        saved = records.save(self.conn, "check", {
            "check_date": date.today().isoformat(), "temperature": 37.8,
            "health_status": "感冒", "handled": "调离岗位并就医"}, "tester",
            parent_id=emp)
        self.assertGreater(saved, 0)

    def test_morning_check_required_lists_untouched(self):
        emp = self._employee()
        missing = [r["id"] for r in hr.morning_check_required(self.conn)]
        self.assertIn(emp, missing)
        records.save(self.conn, "check", {
            "check_date": date.today().isoformat(), "temperature": 36.5},
            "tester", parent_id=emp)
        missing = [r["id"] for r in hr.morning_check_required(self.conn)]
        self.assertNotIn(emp, missing)


class TestIngredientPurchase(Base):
    """食材台账的「累计购入」必须等于入库流水的数量 × 单价之和。"""

    def test_purchase_total_matches_inbound(self):
        with self.conn:
            self.conn.execute("""
                INSERT INTO stock_transaction(ingredient_id, tx_type, quantity,
                                              unit_price, operator, note)
                VALUES (?, 'in', 12, 5.5, 'tester', '期初')""", (self.iid,))
            self.conn.execute("""
                INSERT INTO stock_transaction(ingredient_id, tx_type, quantity,
                                              unit_price, operator, note)
                VALUES (?, 'in', 8, 6.0, 'tester', '补货')""", (self.iid,))
            self.conn.execute("""
                INSERT INTO stock_transaction(ingredient_id, tx_type, quantity,
                                              unit_price, operator, note)
                VALUES (?, 'out', -5, 5.5, 'tester', '领用')""", (self.iid,))
        rows = {r["name"]: r for r in repo.list_ingredients(self.conn)}
        tomato = rows["西红柿"]
        self.assertAlmostEqual(float(tomato["purchase_qty"]), 20.0, places=3)
        self.assertAlmostEqual(float(tomato["purchase_amt"]), 114.0, places=2)
        self.assertAlmostEqual(float(tomato["last_in_price"]), 6.0, places=3)
        # 出库不进「累计购入」
        self.assertAlmostEqual(float(tomato["balance"]), 15.0, places=3)
        report = reports.run(self.conn, "ingredient_stock")
        cols = [c[0] for c in report["columns"]]
        self.assertIn("purchase_amt", cols)


class TestSupplierFeed(Base):
    """已有进货要归到供应商名下：回填外键、写报价、能反查。"""

    def _stock(self, ingredient_id: int, qty: float, supplier: str) -> None:
        from core.services import inventory
        inventory.stock_in(self.conn, ingredient_id, qty, unit_price=5.5,
                           supplier=supplier, operator="tester")

    def test_sync_maps_existing_intake(self):
        sid = self._supplier("鲜达蔬菜")
        self._stock(self.iid, 10, "鲜达蔬菜")      # 只写了名字，没有外键
        self._stock(self.iid, 4, "期初盘点")       # 来源不明，按类别兜底
        result = supply.sync_supplier_ingredients(self.conn, "tester")
        self.assertGreaterEqual(result["batches"], 2)
        self.assertEqual(result["links"], 1)
        # 批次外键已回填，且都能查到供应商
        left = self.conn.execute(
            "SELECT COUNT(*) AS n FROM stock_batch WHERE supplier_id IS NULL"
        ).fetchone()["n"]
        self.assertEqual(left, 0)
        items = supply_data.supplier_ingredients(self.conn, sid)
        tomato = next(i for i in items if i["name"] == "西红柿")
        self.assertAlmostEqual(tomato["qty"], 14.0, places=3)
        self.assertAlmostEqual(tomato["amount"], 77.0, places=2)
        self.assertAlmostEqual(tomato["quote_price"], 5.5, places=4)

    def test_sync_is_idempotent(self):
        self._supplier("鲜达蔬菜")
        self._stock(self.iid, 10, "鲜达蔬菜")
        supply.sync_supplier_ingredients(self.conn, "tester")
        before = self.conn.execute(
            "SELECT COUNT(*) AS n FROM supplier_price").fetchone()["n"]
        supply.sync_supplier_ingredients(self.conn, "tester")
        after = self.conn.execute(
            "SELECT COUNT(*) AS n FROM supplier_price").fetchone()["n"]
        self.assertEqual(before, after, "重复补录不应产生重复报价")

    def test_ingredient_back_reference(self):
        self._supplier("鲜达蔬菜")
        self._stock(self.iid, 10, "鲜达蔬菜")
        supply.sync_supplier_ingredients(self.conn, "tester")
        rows = supply_data.ingredient_suppliers(self.conn, self.iid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "鲜达蔬菜")
        self.assertAlmostEqual(rows[0]["qty"], 10.0, places=3)

    def test_supplier_list_shows_variety_count(self):
        self._supplier("鲜达蔬菜")
        self._stock(self.iid, 10, "鲜达蔬菜")
        supply.sync_supplier_ingredients(self.conn, "tester")
        row = next(r for r in supply_data.list_suppliers(self.conn)
                   if r["name"] == "鲜达蔬菜")
        self.assertEqual(int(row["ingredient_count"]), 1)


class TestSupplierCoverage(Base):
    """按分类补齐：每个分类都有对口供应商，每种食材都查得到供货来源。"""

    def test_every_ingredient_gets_a_supplier(self):
        result = supply.ensure_supplier_coverage(self.conn, "tester")
        self.assertEqual(result["covered"], result["total"])
        self.assertGreaterEqual(len(result["created"]), 1)
        # 新建的供应商不是空档案，每家都挂着食材
        empty = self.conn.execute("""
            SELECT COUNT(*) AS n FROM supplier s
            WHERE NOT EXISTS (SELECT 1 FROM supplier_price p
                              WHERE p.supplier_id = s.id)""").fetchone()["n"]
        self.assertEqual(empty, 0)
        # 每种食材都能反查到供货来源
        for row in self.conn.execute("SELECT id FROM ingredient").fetchall():
            self.assertTrue(supply_data.ingredient_suppliers(
                self.conn, int(row["id"])))

    def test_category_prices_differ(self):
        """同一种食材两家报价不能是同一个价，否则比价表没意义。"""
        self._supplier("鲜达蔬菜")          # 已有一家蔬菜供应商
        supply.ensure_supplier_coverage(self.conn, "tester")
        rows = supply_data.ingredient_suppliers(self.conn, self.iid)
        self.assertGreaterEqual(len(rows), 2)
        prices = {round(r["quote_price"], 2) for r in rows}
        self.assertGreaterEqual(len(prices), 2)

    def test_coverage_is_idempotent(self):
        supply.ensure_supplier_coverage(self.conn, "tester")
        before = self.conn.execute(
            "SELECT COUNT(*) AS n FROM supplier_price").fetchone()["n"]
        again = supply.ensure_supplier_coverage(self.conn, "tester")
        after = self.conn.execute(
            "SELECT COUNT(*) AS n FROM supplier_price").fetchone()["n"]
        self.assertEqual(before, after, "重复补齐不应产生重复报价")
        self.assertEqual(again["links"], 0)

    def test_manual_quote_not_overwritten(self):
        """人工维护过的报价不能被「按分类建档」冲掉。"""
        sid = self._supplier("鲜达蔬菜")
        supply_data.record_quote(self.conn, sid, self.iid, 9.9,
                                 date.today().isoformat(), "人工报价")
        self.conn.commit()
        supply.ensure_supplier_coverage(self.conn, "tester")
        rows = supply_data.ingredient_suppliers(self.conn, self.iid)
        manual = next(r for r in rows if r["name"] == "鲜达蔬菜")
        self.assertAlmostEqual(manual["quote_price"], 9.9, places=2)


class TestFoodSafety(Base):
    def test_sample_keep_hours_enforced(self):
        with self.assertRaises(ServiceError):
            food.save(self.conn, "sample", {
                "sample_date": date.today().isoformat(), "meal_type": "lunch",
                "dish_name": "西红柿炒蛋", "keep_hours": 24}, "tester")
        new_id = food.save(self.conn, "sample", {
            "sample_date": date.today().isoformat(), "meal_type": "lunch",
            "dish_name": "西红柿炒蛋", "keep_hours": 48}, "tester")
        self.assertGreater(new_id, 0)

    def test_selfcheck_close_requires_time(self):
        with self.assertRaises(ServiceError):
            food.save(self.conn, "selfcheck", {
                "check_date": date.today().isoformat(), "issue": "地面湿滑",
                "result": "已整改"}, "tester")

    def test_sample_batch_from_menu(self):
        dish = repo.insert_dish(self.conn, "西红柿炒蛋", "素菜", 6.0)
        menu = repo.insert_menu(self.conn, "lunch", date.today().isoformat())
        repo.add_menu_item(self.conn, menu, dish, 100)
        self.conn.commit()
        result = food.create_samples_for_menu(self.conn, menu, "tester")
        self.assertEqual(result["created"], 1)
        again = food.create_samples_for_menu(self.conn, menu, "tester")
        self.assertEqual(again["created"], 0)
        self.assertEqual(again["skipped"], 1)

    def test_destroy_sample_twice_rejected(self):
        sid = food.save(self.conn, "sample", {
            "sample_date": date.today().isoformat(), "meal_type": "lunch",
            "dish_name": "西红柿炒蛋", "keep_hours": 48}, "tester")
        food.destroy_sample(self.conn, sid, "张三", "tester")
        with self.assertRaises(ServiceError):
            food.destroy_sample(self.conn, sid, "张三", "tester")

    def test_trace_chain_links_batch_and_supplier(self):
        dish = repo.insert_dish(self.conn, "西红柿炒蛋", "素菜", 6.0)
        from core.services import catalog
        catalog.add_item(self.conn, dish, self.iid, 0.15, 1.0)
        menu = repo.insert_menu(self.conn, "lunch", date.today().isoformat())
        repo.add_menu_item(self.conn, menu, dish, 100)
        self.conn.commit()
        from core.services import inventory
        inventory.stock_in(self.conn, self.iid, 5, unit_price=5.0,
                           supplier="测试供应商",
                           production_date=date.today().isoformat(),
                           expire_date=(date.today()
                                        + timedelta(days=5)).isoformat())
        inventory.stock_out(self.conn, self.iid, 1, "tester", "后厨一班")
        chain = food.trace_chain(self.conn, menu)
        self.assertTrue(chain)
        self.assertEqual(chain[0]["dish"], "西红柿炒蛋")
        self.assertEqual(chain[0]["ingredient"], "西红柿")
        self.assertTrue(chain[0]["batch_no"])


class TestAuth(Base):
    def _user(self, name: str = "cook", role_code: str = "staff") -> int:
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO role(code, name, perms) VALUES (?,?,?)",
                (role_code, "普通员工", json.dumps(["dashboard"])))
        role = self.conn.execute("SELECT id FROM role WHERE code = ?",
                                 (role_code,)).fetchone()
        return auth.create_user(self.conn, {
            "username": name, "display_name": "厨师甲",
            "role_id": int(role["id"]), "password": "abc123"}, "tester")

    def test_login_success_and_failure_logged(self):
        self._user()
        user = auth.authenticate(self.conn, "cook", "abc123")
        self.assertEqual(user["username"], "cook")
        with self.assertRaises(ServiceError):
            auth.authenticate(self.conn, "cook", "wrong")
        rows = self.conn.execute("SELECT result FROM login_log ORDER BY id").fetchall()
        self.assertEqual([r["result"] for r in rows], ["成功", "失败"])

    def test_password_not_stored_in_plain_text(self):
        self._user()
        row = self.conn.execute(
            "SELECT password_hash, salt FROM app_user WHERE username = 'cook'").fetchone()
        self.assertNotIn("abc123", row["password_hash"])
        self.assertTrue(row["salt"])

    def test_inactive_user_rejected(self):
        uid = self._user()
        auth.set_active(self.conn, uid, False, "tester")
        with self.assertRaises(ServiceError):
            auth.authenticate(self.conn, "cook", "abc123")

    def test_admin_cannot_be_disabled(self):
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO role(code, name, perms) VALUES ('admin','管理员','[\"all\"]')")
        role = self.conn.execute("SELECT id FROM role WHERE code='admin'").fetchone()
        uid = auth.create_user(self.conn, {
            "username": "admin", "role_id": int(role["id"]),
            "password": "admin123"}, "seed")
        with self.assertRaises(ServiceError):
            auth.set_active(self.conn, uid, False, "tester")

    def test_short_password_rejected(self):
        with self.conn:
            self.conn.execute(
                "INSERT INTO role(code, name, perms) VALUES ('staff','员工','[]')")
        role = self.conn.execute("SELECT id FROM role WHERE code='staff'").fetchone()
        with self.assertRaises(ServiceError):
            auth.create_user(self.conn, {"username": "x", "role_id": int(role["id"]),
                                         "password": "123"}, "tester")

    def test_perms_and_can(self):
        data = self.conn.execute(
            "SELECT perms FROM role WHERE code = 'admin'").fetchone() if \
            self.conn.execute("SELECT 1 FROM role WHERE code='admin'").fetchone() else None
        self.assertTrue(auth.can(["all"], "system"))
        self.assertTrue(auth.can(["purchase"], "purchase:approve"))
        self.assertFalse(auth.can(["dashboard"], "purchase"))


class TestReports(Base):
    def test_every_report_runs(self):
        for code in reports.REPORTS:
            report = reports.run(self.conn, code, start="2020-01-01",
                                 end=date.today().isoformat(), keyword="")
            self.assertIsInstance(report["rows"], list, code)
            self.assertTrue(report["columns"], code)

    def test_xlsx_structure(self):
        report = reports.run(self.conn, "ingredient_stock")
        path = reports.write_xlsx(self.dir / "out.xlsx", [report])
        self.assertTrue(path.exists())
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            for part in ("[Content_Types].xml", "xl/workbook.xml",
                         "xl/styles.xml", "xl/worksheets/sheet1.xml"):
                self.assertIn(part, names)
            sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
            self.assertIn("食材库存台账", sheet)
            self.assertIn("合计", sheet)

    def test_xlsx_sheet_name_sanitized(self):
        report = reports.run(self.conn, "ingredient_stock")
        report["name"] = "含/非法:字符*的报表" + "长" * 40
        path = reports.write_xlsx(self.dir / "out2.xlsx", [report])
        with zipfile.ZipFile(path) as zf:
            workbook = zf.read("xl/workbook.xml").decode("utf-8")
        self.assertNotIn("/非法", workbook)
        self.assertLessEqual(len(report["name"]), 60)

    def test_html_contains_rows(self):
        report = reports.run(self.conn, "ingredient_stock")
        html = reports.render_html(report)
        self.assertIn("<table>", html)
        self.assertIn("西红柿", html)
        self.assertIn("制表人", html)

    def test_totals_only_numeric_columns(self):
        report = reports.run(self.conn, "ingredient_stock")
        self.assertIn("balance", report["totals"])
        self.assertNotIn("name", report["totals"])


class TestSeedIdempotent(Base):
    def test_seed_twice_is_stable(self):
        seed.seed(self.conn)
        first = self.conn.execute("SELECT COUNT(*) FROM employee").fetchone()[0]
        seed.seed(self.conn)
        second = self.conn.execute("SELECT COUNT(*) FROM employee").fetchone()[0]
        self.assertEqual(first, second)
        self.assertGreater(first, 0)
        # 角色与账号都已就绪
        self.assertGreater(
            self.conn.execute("SELECT COUNT(*) FROM app_user").fetchone()[0], 0)
        self.assertGreater(
            self.conn.execute("SELECT COUNT(*) FROM role").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
