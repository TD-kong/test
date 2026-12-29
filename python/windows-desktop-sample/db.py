"""SQLite data layer for the task management desktop sample.

Standard library only. This module has no GUI dependency so it can be
unit-tested headlessly.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path

STATUSES = ("未着手", "進行中", "完了")
PRIORITIES = ("高", "中", "低")

SEED_TASKS = [
    # (title, description, status, priority, due_offset_days, assignee)
    ("週次レポートを作成する", "先週分の進捗をまとめて共有フォルダへ保存", "進行中", "高", 1, "自分"),
    ("会議資料のレビュー", "来週の定例会議の資料を確認する", "未着手", "中", 3, "自分"),
    ("バックアップ確認", "data/app.db のコピーが取れているか確認", "未着手", "低", 7, "自分"),
    ("申請書類の提出", "提出済み", "完了", "中", -1, "自分"),
]


class TaskDB:
    """Thin wrapper around a sqlite3 database file."""

    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def _init_schema(self):
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                title       TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status      TEXT NOT NULL DEFAULT '未着手',
                priority    TEXT NOT NULL DEFAULT '中',
                due_date    TEXT,
                assignee    TEXT NOT NULL DEFAULT '',
                created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                updated_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
            )
            """
        )
        self.conn.commit()
        count = self.conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        if count == 0:
            self._seed()

    def _seed(self):
        today = date.today()
        rows = [
            (t, d, s, p, (today + timedelta(days=off)).isoformat(), a)
            for (t, d, s, p, off, a) in SEED_TASKS
        ]
        self.conn.executemany(
            "INSERT INTO tasks (title, description, status, priority, due_date, assignee)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        self.conn.commit()

    # -- CRUD ---------------------------------------------------------
    def add_task(self, title, description="", status="未着手", priority="中",
                 due_date=None, assignee=""):
        title = (title or "").strip()
        if not title:
            raise ValueError("タイトルは必須です")
        if status not in STATUSES:
            raise ValueError(f"不正な状態です: {status}")
        if priority not in PRIORITIES:
            raise ValueError(f"不正な優先度です: {priority}")
        cur = self.conn.execute(
            "INSERT INTO tasks (title, description, status, priority, due_date, assignee)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (title, description or "", status, priority, due_date or None, assignee or ""),
        )
        self.conn.commit()
        return cur.lastrowid

    def update_task(self, task_id, title, description="", status="未着手",
                    priority="中", due_date=None, assignee=""):
        title = (title or "").strip()
        if not title:
            raise ValueError("タイトルは必須です")
        if status not in STATUSES:
            raise ValueError(f"不正な状態です: {status}")
        if priority not in PRIORITIES:
            raise ValueError(f"不正な優先度です: {priority}")
        cur = self.conn.execute(
            "UPDATE tasks SET title=?, description=?, status=?, priority=?,"
            " due_date=?, assignee=?, updated_at=datetime('now','localtime')"
            " WHERE id=?",
            (title, description or "", status, priority, due_date or None,
             assignee or "", task_id),
        )
        self.conn.commit()
        if cur.rowcount == 0:
            raise KeyError(f"タスクが見つかりません: {task_id}")

    def delete_task(self, task_id):
        cur = self.conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def get_task(self, task_id):
        row = self.conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return dict(row) if row else None

    def toggle_complete(self, task_id):
        task = self.get_task(task_id)
        if task is None:
            raise KeyError(f"タスクが見つかりません: {task_id}")
        new_status = "未着手" if task["status"] == "完了" else "完了"
        self.conn.execute(
            "UPDATE tasks SET status=?, updated_at=datetime('now','localtime') WHERE id=?",
            (new_status, task_id),
        )
        self.conn.commit()
        return new_status

    # -- Queries ------------------------------------------------------
    def list_tasks(self, search="", status=None, priority=None,
                   sort_by="due_date", descending=False):
        allowed_sort = {"due_date", "priority", "status", "title", "assignee",
                        "updated_at", "created_at", "id"}
        if sort_by not in allowed_sort:
            sort_by = "due_date"
        clauses, params = [], []
        if search:
            like = f"%{search}%"
            clauses.append("(title LIKE ? OR description LIKE ? OR assignee LIKE ?)")
            params += [like, like, like]
        if status:
            clauses.append("status = ?")
            params.append(status)
        if priority:
            clauses.append("priority = ?")
            params.append(priority)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        if sort_by == "priority":
            order_expr = ("CASE priority WHEN '高' THEN 0 WHEN '中' THEN 1 ELSE 2 END")
        elif sort_by == "status":
            order_expr = ("CASE status WHEN '進行中' THEN 0 WHEN '未着手' THEN 1 ELSE 2 END")
        elif sort_by == "due_date":
            order_expr = "(due_date IS NULL), due_date"
        else:
            order_expr = sort_by
        direction = "DESC" if descending else "ASC"
        sql = f"SELECT * FROM tasks{where} ORDER BY {order_expr} {direction}, id ASC"
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def counts(self):
        rows = self.conn.execute(
            "SELECT status, COUNT(*) AS c FROM tasks GROUP BY status").fetchall()
        result = {s: 0 for s in STATUSES}
        for r in rows:
            result[r["status"]] = r["c"]
        result["合計"] = sum(result.values())
        today = date.today().isoformat()
        result["期限切れ"] = self.conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE status != '完了'"
            " AND due_date IS NOT NULL AND due_date < ?",
            (today,),
        ).fetchone()[0]
        return result

    def close(self):
        self.conn.close()


def default_db_path(base_dir=None):
    base = Path(base_dir) if base_dir else Path(__file__).resolve().parent
    return base / "data" / "app.db"
