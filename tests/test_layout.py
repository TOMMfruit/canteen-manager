"""食堂布局回归测试：窗口种子、员工工位、缺人统计与窗口档案校验。

运行：python -m unittest tests.test_layout -v
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core import db
from core.errors import ServiceError
from core.services import layout
from core.services.layout_plan import WINDOWS, seats_total


class LayoutBase(unittest.TestCase):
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
            self.cook = self._employee("C001", "张伟", "厨师长")
            self.server = self._employee("C002", "李娜", "厨师")

    def _employee(self, no: str, name: str, position: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO employee(emp_no, name, dept, position, status) "
            "VALUES (?, ?, '后厨一班', ?, '在职')", (no, name, position))
        return int(cur.lastrowid)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()


class Tests(LayoutBase):
    def test_seed_windows_and_posts(self):
        result = layout.ensure_defaults(self.conn)
        self.assertEqual(result["created"], len(WINDOWS))
        self.assertGreater(result["links"], 0)

        windows = layout.overview(self.conn)["windows"]
        self.assertEqual(len(windows), 12)
        self.assertEqual(len({w["code"] for w in windows}), 12)
        # 每个窗口都要有可展示的类型与时段，图上才不会出现空卡片
        for window in windows:
            self.assertTrue(window["name"])
            self.assertTrue(window["line_type"])

    def test_seed_is_idempotent(self):
        layout.ensure_defaults(self.conn)
        again = layout.ensure_defaults(self.conn)
        self.assertEqual(again, {"created": 0, "links": 0})
        self.assertEqual(len(layout.overview(self.conn)["windows"]), 12)

    def test_assign_fills_empty_window(self):
        layout.ensure_defaults(self.conn)
        empty_before = [w["code"] for w in layout.overview(self.conn)["empty"]]
        self.assertIn("W03", empty_before)

        layout.assign(self.conn, self.server, "W03", "全部")
        overview = layout.overview(self.conn)
        self.assertNotIn("W03", [w["code"] for w in overview["empty"]])
        window = next(w for w in overview["windows"] if w["code"] == "W03")
        self.assertEqual([s["employee_name"] for s in window["staff"]], ["李娜"])

        layout.unassign(self.conn, self.server, "W03")
        self.assertIn("W03", [w["code"] for w in layout.overview(self.conn)["empty"]])

    def test_one_person_two_posts_counts_once(self):
        layout.ensure_defaults(self.conn)
        layout.assign(self.conn, self.cook, "W11", "早班")
        overview = layout.overview(self.conn)
        people = overview["on_duty"]
        self.assertEqual(people, 2)            # 两个人，不管挂几个位置
        mine = [p for p in overview["posts"] if p["employee_id"] == self.cook]
        self.assertGreaterEqual(len(mine), 2)

    def test_assign_rejects_unknown_post(self):
        layout.ensure_defaults(self.conn)
        with self.assertRaises(ServiceError):
            layout.assign(self.conn, self.cook, "X99")

    def test_assign_rejects_left_employee(self):
        layout.ensure_defaults(self.conn)
        with self.conn:
            self.conn.execute("UPDATE employee SET status = '离职' WHERE id = ?",
                              (self.server,))
        with self.assertRaises(ServiceError):
            layout.assign(self.conn, self.server, "W03")

    def test_save_window_validates_clock(self):
        layout.ensure_defaults(self.conn)
        with self.assertRaises(ServiceError):
            layout.save_window(self.conn, "W01", {
                "name": "自由选餐 A", "line_type": "free",
                "open_from": "10:3", "open_to": "19:00"})
        with self.assertRaises(ServiceError):
            layout.save_window(self.conn, "W01", {
                "name": "自由选餐 A", "line_type": "free",
                "open_from": "19:00", "open_to": "10:30"})

    def test_save_window_updates_and_keeps_type(self):
        layout.ensure_defaults(self.conn)
        layout.save_window(self.conn, "W04", {
            "name": "套餐 A（大份）", "line_type": "combo",
            "open_from": "10:00", "open_to": "13:30", "is_active": 0,
            "note": "两荤一素 13 元"})
        window = layout.data.get_window(self.conn, "W04")
        self.assertEqual(window["name"], "套餐 A（大份）")
        self.assertEqual(window["open_from"], "10:00")
        self.assertEqual(int(window["is_active"]), 0)

    def test_summary_line_mentions_gaps(self):
        layout.ensure_defaults(self.conn)
        stats = layout.overview(self.conn)
        line = layout.summary_line(stats)
        self.assertIn("窗口", line)
        self.assertIn("在岗", line)
        self.assertIn(f"{len(stats['empty'])} 个窗口", line)

    def test_seats_constant(self):
        self.assertEqual(seats_total(), 108)

    def test_breakfast_has_no_rice(self):
        """早餐不能排主食（米饭/炒饭/炒面）和凉菜 —— 学校食堂早上不卖这些。"""
        from core.services.smart import WINDOW_TEMPLATE
        breakfast = WINDOW_TEMPLATE["breakfast"]
        categories = {spec["category"] for spec in breakfast}
        self.assertNotIn("主食", categories)
        self.assertNotIn("凉菜", categories)
        self.assertTrue(categories <= {"早点", "面点", "汤羹"},
                        f"早餐出现了不该有的品类：{categories}")


if __name__ == "__main__":
    unittest.main()
