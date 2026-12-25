"""数据导出回归测试：Excel 全量导出的工作表、字段与文件结构。

为什么要测这个
--------------
导出是「给人看的」唯一产物。它出问题不会报错，只会让人打开文件后
发现少了一张表、少了一列、或者金额变成了文本 —— 这种错最难被发现。

运行：python -m unittest tests.test_export -v
"""
from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from core import db
from core.services import datadump


class ExportBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.conn = db.connect(self.dir / "test.db")
        db.migrate(self.conn)
        with self.conn:
            self.conn.execute("INSERT INTO warehouse(id, name, kind) "
                              "VALUES (1, '主仓', '仓库')")
            self.conn.execute("INSERT INTO unit(id, name, base_unit, factor) "
                              "VALUES (1, 'kg', 'kg', 1)")
            self.conn.execute(
                "INSERT INTO ingredient(id, name, category, unit, safety_stock, "
                "current_price, shelf_life_days) "
                "VALUES (1, '土豆', '蔬菜', 'kg', 5, 4.5, 30)")
            self.conn.execute(
                "INSERT INTO stock_batch(id, ingredient_id, batch_no, "
                "quantity_in, remaining, unit_price, warehouse_id, "
                "production_date, expire_date) "
                "VALUES (1, 1, 'B001', 20, 12.5, 4.5, 1, '2026-11-01', '2027-05-01')")
            self.conn.execute(
                "INSERT INTO dish(id, name, category, cost_price, sale_price, "
                "is_active) VALUES (1, '炒土豆丝', '热菜', 2.5, 6, 1)")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()


class TestSheets(ExportBase):
    def test_sheet_names_stable(self):
        """工作表清单要稳定：少一张用户就以为数据丢了。"""
        sheets = datadump.build(self.conn)
        names = [s["name"] for s in sheets]
        self.assertEqual(names[0], "数据总览")
        for expected in ("食材台账", "库存批次", "菜品档案", "工资表",
                         "留样记录", "售卖窗口", "预警待办"):
            self.assertIn(expected, names)
        self.assertEqual(len(names), len(set(names)), "工作表重名")

    def test_overview_counts_match(self):
        """总览里的行数必须和实际导出的一致，不然对不上账。"""
        sheets = datadump.build(self.conn)
        overview = sheets[0]
        actual = {s["name"]: len(s["rows"]) for s in sheets[1:]}
        for row in overview["rows"]:
            self.assertEqual(row["rows"], actual[row["sheet"]], row["sheet"])

    def test_ingredient_balance_and_amount(self):
        """结存取自批次余量，库存金额 = 结存 × 参考单价。"""
        sheet = next(s for s in datadump.build(self.conn) if s["name"] == "食材台账")
        row = next(r for r in sheet["rows"] if r["name"] == "土豆")
        self.assertAlmostEqual(row["balance"], 12.5)
        self.assertAlmostEqual(row["amount"], 12.5 * 4.5)

    def test_no_password_column(self):
        """导出里不能出现口令哈希：这是给人传阅的文件。"""
        for sheet in datadump.build(self.conn):
            for key, title, _w, _k in sheet["columns"]:
                self.assertNotIn("password", key.lower())
                self.assertNotIn("口令", title)


class TestWorkbook(ExportBase):
    def test_write_xlsx_is_valid_zip(self):
        """写出来的 xlsx 必须是能解压的 OOXML：解不开就等于没导出。"""
        target = self.dir / "out.xlsx"
        datadump.write_xlsx(self.conn, target)
        self.assertTrue(target.exists())
        with zipfile.ZipFile(target) as zf:
            names = zf.namelist()
            self.assertIn("xl/workbook.xml", names)
            self.assertIn("xl/worksheets/sheet1.xml", names)
            self.assertEqual(len([n for n in names if n.startswith("xl/worksheets/sheet")]),
                             len(datadump.sheet_names()))

    def test_empty_database_refuses(self):
        """空库导出来只有表头，没有意义，应该明确拒绝而不是给个空文件。"""
        empty = db.connect(self.dir / "empty.db")
        db.migrate(empty)
        try:
            with self.assertRaises(ValueError):
                datadump.write_xlsx(empty, self.dir / "empty.xlsx")
        finally:
            empty.close()


if __name__ == "__main__":
    unittest.main()
