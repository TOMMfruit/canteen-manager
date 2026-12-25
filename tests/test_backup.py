"""数据导出 / 导入 测试。"""
from __future__ import annotations

import sqlite3
import tempfile
import types
import unittest
from pathlib import Path

from core import db, repo
from core.errors import ServiceError
from core.services import backup, seed


def make_ctx(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    ctx = types.SimpleNamespace(
        root=root,
        db_path=root / "canteen.db",
        backup_dir=root / "backup",
        media_dir=root / "media",
        conn=None,
        operator="tester",
    )
    ctx.backup_dir.mkdir(parents=True, exist_ok=True)
    ctx.conn = db.connect(ctx.db_path)
    db.migrate(ctx.conn)
    seed.seed(ctx.conn)
    return ctx


class TestBackup(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ctx = make_ctx(self.root / "app")

    def tearDown(self) -> None:
        if self.ctx.conn is not None:
            self.ctx.conn.close()
        self.tmp.cleanup()

    def test_export_creates_valid_file(self):
        dest = self.root / "out" / "snap.db"
        backup.export_database(self.ctx.conn, dest)
        self.assertTrue(dest.is_file())
        info = backup.inspect_database(dest)
        self.assertEqual(info["version"], db.SCHEMA_VERSION)
        self.assertGreater(info["ingredients"], 0)
        self.assertEqual(info["name"], "snap.db")

    def test_export_refuses_overwrite(self):
        dest = self.root / "dup.db"
        backup.export_database(self.ctx.conn, dest)
        with self.assertRaises(ServiceError):
            backup.export_database(self.ctx.conn, dest)

    def test_inspect_rejects_foreign_file(self):
        bogus = self.root / "x.db"
        conn = sqlite3.connect(bogus)
        conn.execute("CREATE TABLE foo(id INTEGER)")
        conn.commit()
        conn.close()
        with self.assertRaises(ServiceError) as ctx:
            backup.inspect_database(bogus)
        self.assertIn("不是本系统", str(ctx.exception))

    def test_inspect_rejects_non_db_suffix(self):
        path = self.root / "note.txt"
        path.write_text("hello", encoding="utf-8")
        with self.assertRaises(ServiceError):
            backup.inspect_database(path)

    def test_import_restores_snapshot(self):
        snapshot = self.root / "snap.db"
        backup.export_database(self.ctx.conn, snapshot)
        before = repo.counts(self.ctx.conn)["ingredients"]

        with self.ctx.conn:
            repo.insert_ingredient(
                self.ctx.conn, name="导入前新增", category="调料", unit="kg",
                safety_stock=1, current_price=3.0, shelf_life_days=30,
                is_allergen=0)
        self.assertEqual(repo.counts(self.ctx.conn)["ingredients"], before + 1)

        result = backup.import_database(self.ctx, snapshot, make_backup=True)
        self.assertEqual(repo.counts(self.ctx.conn)["ingredients"], before)
        self.assertIsNone(repo.find_ingredient_by_name(self.ctx.conn, "导入前新增"))
        self.assertTrue(result["backup"].is_file())     # 勾选后才生成备份
        self.assertEqual(backup.inspect_database(self.ctx.db_path)["ingredients"], before)

    def test_import_without_backup_by_default(self):
        snapshot = self.root / "snap3.db"
        backup.export_database(self.ctx.conn, snapshot)
        with self.ctx.conn:
            repo.insert_ingredient(
                self.ctx.conn, name="会被丢弃", category="调料", unit="kg",
                safety_stock=1, current_price=1.0, shelf_life_days=30,
                is_allergen=0)

        result = backup.import_database(self.ctx, snapshot)     # 默认不备份
        self.assertIsNone(result["backup"])
        self.assertEqual(backup.list_exports(self.ctx.backup_dir), [])
        self.assertIsNone(repo.find_ingredient_by_name(self.ctx.conn, "会被丢弃"))

    def test_import_after_import_keeps_working(self):
        snapshot = self.root / "snap2.db"
        backup.export_database(self.ctx.conn, snapshot)
        backup.import_database(self.ctx, snapshot)
        # 连接已重建，仍可正常读写
        with self.ctx.conn:
            repo.insert_ingredient(
                self.ctx.conn, name="导入后新增", category="调料", unit="kg",
                safety_stock=1, current_price=2.0, shelf_life_days=30,
                is_allergen=0)
        self.assertIsNotNone(repo.find_ingredient_by_name(self.ctx.conn, "导入后新增"))

    def test_list_exports(self):
        backup.export_database(self.ctx.conn, self.ctx.backup_dir / "a.db")
        backup.export_database(self.ctx.conn, self.ctx.backup_dir / "b.db")
        rows = backup.list_exports(self.ctx.backup_dir)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all("name" in r for r in rows))


if __name__ == "__main__":
    unittest.main()
