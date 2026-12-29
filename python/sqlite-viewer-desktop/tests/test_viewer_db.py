"""viewer_db のヘッドレステスト（GUI 不要）。

実行:  py -m unittest discover -s tests -v
   または  py tests/test_viewer_db.py
"""
from __future__ import annotations

import hashlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import viewer_db  # noqa: E402
from viewer_db import ViewerError  # noqa: E402


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ViewerDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "sample.db"
        viewer_db.create_sample_db(self.db_path)
        self.conn = viewer_db.open_ro(self.db_path)
        self.addCleanup(self.conn.close)

    # -- サンプル作成 / 一覧 -------------------------------------------
    def test_sample_creation_and_objects(self):
        objects = {o["name"]: o for o in viewer_db.list_objects(self.conn)}
        for name in ("departments", "employees", "products", "audit_log"):
            self.assertIn(name, objects)
            self.assertEqual(objects[name]["type"], "table")
        self.assertIn("employee_view", objects)
        self.assertEqual(objects["employee_view"]["type"], "view")
        self.assertEqual(objects["employees"]["row_count"], 230)
        self.assertEqual(objects["departments"]["row_count"], 5)
        self.assertEqual(objects["products"]["row_count"], 30)
        self.assertNotIn("sqlite_sequence", objects)

    def test_japanese_null_blob_long_text(self):
        row = self.conn.execute(
            "SELECT name, memo FROM employees WHERE id = 1").fetchone()
        self.assertIn("佐藤", row[0])
        self.assertGreater(len(row[1]), 500)  # 長文
        nulls = self.conn.execute(
            "SELECT COUNT(*) FROM employees WHERE email IS NULL").fetchone()[0]
        self.assertGreater(nulls, 0)
        blob = self.conn.execute(
            "SELECT avatar FROM employees WHERE id = 10").fetchone()[0]
        self.assertIsInstance(blob, bytes)
        self.assertEqual(viewer_db.format_value(None), "(NULL)")
        self.assertEqual(viewer_db.format_value(blob), "<BLOB 64 bytes>")

    # -- 読み取り専用 ---------------------------------------------------
    def test_readonly_write_fails_and_file_unchanged(self):
        before = file_hash(self.db_path)
        with self.assertRaises(sqlite3.Error):
            self.conn.execute(
                "INSERT INTO departments(id, name) VALUES (99, 'x')")
        with self.assertRaises(sqlite3.Error):
            self.conn.execute("DELETE FROM departments WHERE id = 1")
        # 読むだけの操作を一通り行ってもファイルは変わらない。
        viewer_db.list_objects(self.conn)
        viewer_db.fetch_page(self.conn, "employees", search="佐藤")
        viewer_db.run_query(self.conn, "SELECT * FROM employees")
        self.assertEqual(file_hash(self.db_path), before)

    def test_invalid_file_rejected(self):
        bad = Path(self.tmp.name) / "not_a_db.txt"
        bad.write_text("これはDBではありません", encoding="utf-8")
        with self.assertRaises(ViewerError):
            viewer_db.open_ro(bad)
        with self.assertRaises(ViewerError):
            viewer_db.open_ro(Path(self.tmp.name) / "missing.db")

    # -- ページング / 並び替え / 検索 ------------------------------------
    def test_paging(self):
        page1 = viewer_db.fetch_page(self.conn, "employees", page=1)
        self.assertEqual(len(page1["rows"]), 100)
        self.assertEqual(page1["total"], 230)
        self.assertEqual(page1["total_pages"], 3)
        page3 = viewer_db.fetch_page(self.conn, "employees", page=3)
        self.assertEqual(len(page3["rows"]), 30)
        # 範囲外ページは最終ページに丸める
        clamped = viewer_db.fetch_page(self.conn, "employees", page=999)
        self.assertEqual(clamped["page"], 3)

    def test_sort(self):
        desc = viewer_db.fetch_page(
            self.conn, "employees", sort_column="salary", sort_desc=True)
        salaries = [r[desc["columns"].index("salary")] for r in desc["rows"]]
        self.assertEqual(salaries, sorted(salaries, reverse=True))
        asc = viewer_db.fetch_page(
            self.conn, "employees", sort_column="salary", sort_desc=False)
        salaries = [r[asc["columns"].index("salary")] for r in asc["rows"]]
        self.assertEqual(salaries, sorted(salaries))
        with self.assertRaises(ViewerError):
            viewer_db.fetch_page(self.conn, "employees",
                                 sort_column="no_such_column")

    def test_search(self):
        result = viewer_db.fetch_page(
            self.conn, "departments", search="営業")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["rows"][0][1], "営業部")
        # LIKE のワイルドカードはエスケープされる（% で全件にならない）
        result = viewer_db.fetch_page(self.conn, "departments", search="%")
        self.assertEqual(result["total"], 0)
        # ビューでも検索できる
        result = viewer_db.fetch_page(
            self.conn, "employee_view", search="開発部")
        self.assertGreater(result["total"], 0)

    # -- スキーマ / SQL / DB情報 -----------------------------------------
    def test_schema_info(self):
        info = viewer_db.schema_info(self.conn, "employees")
        cols = {c["name"]: c for c in info["columns"]}
        self.assertEqual(cols["id"]["pk"], 1)
        self.assertTrue(cols["name"]["notnull"])
        self.assertEqual(cols["name"]["type"], "TEXT")
        self.assertIsNotNone(cols["hired_on"]["default"])
        idx_names = {i["name"] for i in info["indexes"]}
        self.assertIn("idx_employees_department", idx_names)
        self.assertIn("idx_employees_name", idx_names)
        fks = info["foreign_keys"]
        self.assertEqual(len(fks), 1)
        self.assertEqual(fks[0]["from"], "department_id")
        self.assertEqual(fks[0]["table"], "departments")
        self.assertEqual(fks[0]["to"], "id")

    def test_object_sql(self):
        sql = viewer_db.object_sql(self.conn, "employees")
        self.assertIn("CREATE TABLE employees", sql)
        self.assertIn("idx_employees_name", sql)       # 関連インデックス
        self.assertIn("trg_employees_insert", sql)     # 関連トリガー
        view_sql = viewer_db.object_sql(self.conn, "employee_view")
        self.assertIn("CREATE VIEW employee_view", view_sql)

    def test_db_info_and_integrity(self):
        info = viewer_db.db_info(self.conn, self.db_path)
        self.assertEqual(info["table_count"], 4)
        self.assertEqual(info["view_count"], 1)
        self.assertGreaterEqual(info["index_count"], 2)
        self.assertEqual(info["trigger_count"], 1)
        self.assertEqual(info["user_version"], 3)
        self.assertIn(info["encoding"], ("UTF-8", "UTF-16le", "UTF-16be"))
        self.assertGreater(info["page_size"], 0)
        self.assertGreater(info["file_size"], 0)
        self.assertEqual(viewer_db.integrity_check(self.conn), ["ok"])

    # -- SQL コンソール ---------------------------------------------------
    def test_query_select_with_pragma_allowed(self):
        result = viewer_db.run_query(
            self.conn, "SELECT id, name FROM departments ORDER BY id")
        self.assertEqual(result["columns"], ["id", "name"])
        self.assertEqual(len(result["rows"]), 5)
        self.assertFalse(result["truncated"])

        result = viewer_db.run_query(
            self.conn,
            "WITH t AS (SELECT COUNT(*) AS c FROM employees) SELECT c FROM t")
        self.assertEqual(result["rows"][0][0], 230)

        result = viewer_db.run_query(
            self.conn, "PRAGMA table_info(employees)")
        names = [r[1] for r in result["rows"]]
        self.assertIn("name", names)

        result = viewer_db.run_query(self.conn, "PRAGMA user_version")
        self.assertEqual(result["rows"][0][0], 3)

        # 文字列リテラル内の書き込みキーワードは誤検知しない
        result = viewer_db.run_query(
            self.conn, "SELECT 'delete update insert' AS s")
        self.assertEqual(result["rows"][0][0], "delete update insert")

        # 末尾セミコロンは許容
        result = viewer_db.run_query(self.conn, "SELECT 1;")
        self.assertEqual(result["rows"][0][0], 1)

    def test_query_limit(self):
        result = viewer_db.run_query(
            self.conn, "SELECT * FROM employees", limit=10)
        self.assertEqual(len(result["rows"]), 10)
        self.assertTrue(result["truncated"])

    def test_query_write_rejected(self):
        bad_queries = [
            "INSERT INTO departments(id, name) VALUES (9, 'x')",
            "UPDATE departments SET name = 'x'",
            "DELETE FROM departments",
            "DROP TABLE departments",
            "ALTER TABLE departments ADD COLUMN x TEXT",
            "CREATE TABLE x (id INTEGER)",
            "REPLACE INTO departments(id, name) VALUES (1, 'x')",
            "VACUUM",
            "ATTACH 'other.db' AS other",
            "WITH t AS (SELECT 1) DELETE FROM departments",
            "PRAGMA user_version = 99",
            "PRAGMA journal_mode = WAL",
            "PRAGMA writable_schema = ON",
            "",
        ]
        for sql in bad_queries:
            with self.subTest(sql=sql):
                with self.assertRaises(ViewerError):
                    viewer_db.run_query(self.conn, sql)

    def test_query_multi_statement_rejected(self):
        for sql in ("SELECT 1; SELECT 2",
                    "SELECT 1; DROP TABLE departments",
                    "SELECT * FROM departments; DELETE FROM departments"):
            with self.subTest(sql=sql):
                with self.assertRaises(ViewerError):
                    viewer_db.run_query(self.conn, sql)

    def test_query_error_reported(self):
        with self.assertRaises(ViewerError):
            viewer_db.run_query(self.conn, "SELECT * FROM no_such_table")

    # -- CSV --------------------------------------------------------------
    def test_export_csv_bom_and_content(self):
        out = Path(self.tmp.name) / "out.csv"
        count = viewer_db.export_csv(
            [(1, "営業部", None), (2, "開発部", "東京")],
            ["id", "name", "location"], out)
        self.assertEqual(count, 2)
        raw = out.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # UTF-8 BOM
        text = raw.decode("utf-8-sig")
        self.assertIn("id,name,location", text)
        self.assertIn("1,営業部,", text)   # NULL は空欄
        self.assertIn("2,開発部,東京", text)

    def test_export_table_csv(self):
        out = Path(self.tmp.name) / "departments.csv"
        count = viewer_db.export_table_csv(self.conn, "departments", out)
        self.assertEqual(count, 5)
        text = out.read_bytes().decode("utf-8-sig")
        self.assertIn("営業部", text)
        self.assertIn("経理部", text)


if __name__ == "__main__":
    unittest.main()
