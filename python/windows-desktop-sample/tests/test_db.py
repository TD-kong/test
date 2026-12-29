"""Headless tests for db.py (no GUI needed). Run: py -m unittest discover tests"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from db import TaskDB  # noqa: E402


class TaskDBTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = TaskDB(Path(self.tmp.name) / "app.db")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_seed(self):
        self.assertEqual(self.db.counts()["合計"], 4)

    def test_crud_and_search(self):
        tid = self.db.add_task("請求書の発行", "月末分", "未着手", "高",
                               "2026-12-31", "田中")
        self.assertEqual(self.db.get_task(tid)["assignee"], "田中")
        self.db.update_task(tid, "請求書の発行（修正）", "", "進行中", "中",
                            None, "佐藤")
        self.assertEqual(self.db.get_task(tid)["status"], "進行中")
        self.assertEqual(len(self.db.list_tasks(search="請求書")), 1)
        self.assertEqual(len(self.db.list_tasks(search="佐藤")), 1)
        self.assertTrue(self.db.delete_task(tid))
        self.assertIsNone(self.db.get_task(tid))

    def test_filters_and_toggle(self):
        self.assertEqual(len(self.db.list_tasks(status="完了")), 1)
        self.assertGreaterEqual(len(self.db.list_tasks(priority="高")), 1)
        task = self.db.list_tasks(status="未着手")[0]
        self.assertEqual(self.db.toggle_complete(task["id"]), "完了")
        self.assertEqual(self.db.toggle_complete(task["id"]), "未着手")

    def test_validation(self):
        with self.assertRaises(ValueError):
            self.db.add_task("  ")
        with self.assertRaises(ValueError):
            self.db.add_task("x", status="不明")


if __name__ == "__main__":
    unittest.main()
