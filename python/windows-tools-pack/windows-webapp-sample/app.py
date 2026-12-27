#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
社内向けサンプルWebアプリ（タスク管理）
Python標準ライブラリのみ（http.server + sqlite3）。追加インストール不要。
起動: python app.py [--host 127.0.0.1] [--port 8000]
"""
import argparse
import configparser
import json
import mimetypes
import os
import sqlite3
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"
DB_PATH = DATA_DIR / "app.db"
CONFIG_PATH = BASE_DIR / "config.ini"

STATUSES = ("未着手", "進行中", "完了")
PRIORITIES = ("高", "中", "低")


def load_config():
    cfg = {"host": "127.0.0.1", "port": 8000}
    if CONFIG_PATH.exists():
        parser = configparser.ConfigParser()
        parser.read(CONFIG_PATH, encoding="utf-8")
        if parser.has_section("server"):
            cfg["host"] = parser.get("server", "host", fallback=cfg["host"])
            cfg["port"] = parser.getint("server", "port", fallback=cfg["port"])
    cfg["host"] = os.environ.get("APP_HOST", cfg["host"])
    if os.environ.get("APP_PORT"):
        cfg["port"] = int(os.environ["APP_PORT"])
    return cfg


def get_conn():
    DATA_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_conn()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '未着手',
                priority TEXT NOT NULL DEFAULT '中',
                assignee TEXT NOT NULL DEFAULT '',
                due_date TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        if count == 0:
            now = datetime.now().isoformat(timespec="seconds")
            samples = [
                ("サンプル：週次レポートを作成", "今週の進捗をまとめて共有する", "進行中", "高", "山田", None),
                ("サンプル：会議資料の確認", "次回定例の資料に目を通す", "未着手", "中", "佐藤", None),
                ("サンプル：サーバのログ確認", "エラーが出ていないか確認する", "未着手", "低", "", None),
                ("サンプル：完了したタスクの例", "チェックを外すと未完了に戻ります", "完了", "中", "山田", None),
            ]
            conn.executemany(
                "INSERT INTO tasks (title, description, status, priority, assignee, due_date, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(t, d, s, p, a, due, now, now) for (t, d, s, p, a, due) in samples],
            )
        conn.commit()
    finally:
        conn.close()


def row_to_task(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "priority": row["priority"],
        "assignee": row["assignee"],
        "due_date": row["due_date"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def validate_task(data, partial=False):
    """入力検証。問題があればエラーメッセージ文字列、なければ None。"""
    if not partial or "title" in data:
        if not str(data.get("title", "")).strip():
            return "タイトルは必須です"
    if "status" in data and data["status"] not in STATUSES:
        return "status は 未着手/進行中/完了 のいずれかです"
    if "priority" in data and data["priority"] not in PRIORITIES:
        return "priority は 高/中/低 のいずれかです"
    due = data.get("due_date")
    if due:
        try:
            datetime.strptime(due, "%Y-%m-%d")
        except (ValueError, TypeError):
            return "due_date は YYYY-MM-DD 形式です"
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "SampleApp/1.0"

    # ---------- 共通 ----------
    def log_message(self, fmt, *args):
        msg = "%s - %s" % (self.address_string(), fmt % args)
        print(msg, flush=True)
        try:
            LOG_DIR.mkdir(exist_ok=True)
            with open(LOG_DIR / "app.log", "a", encoding="utf-8") as f:
                f.write(datetime.now().isoformat(timespec="seconds") + " " + msg + "\n")
        except OSError:
            pass

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, status, message):
        self.send_json({"error": message}, status=status)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    # ---------- ルーティング ----------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            return self.send_json({"status": "ok", "time": datetime.now().isoformat(timespec="seconds")})
        if path == "/api/tasks":
            return self.list_tasks(parse_qs(parsed.query))
        if path.startswith("/api/tasks/"):
            return self.get_task(path)
        if path.startswith("/api/"):
            return self.send_error_json(404, "APIが見つかりません")
        return self.serve_static(path)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/tasks":
            return self.create_task()
        return self.send_error_json(404, "APIが見つかりません")

    def do_PUT(self):
        path = urlparse(self.path).path
        if path.startswith("/api/tasks/"):
            return self.update_task(path)
        return self.send_error_json(404, "APIが見つかりません")

    def do_DELETE(self):
        path = urlparse(self.path).path
        if path.startswith("/api/tasks/"):
            return self.delete_task(path)
        return self.send_error_json(404, "APIが見つかりません")

    # ---------- API ----------
    @staticmethod
    def task_id_from(path):
        try:
            return int(path.rstrip("/").split("/")[-1])
        except ValueError:
            return None

    def list_tasks(self, query):
        q = (query.get("q") or [""])[0].strip()
        status = (query.get("status") or [""])[0].strip()
        priority = (query.get("priority") or [""])[0].strip()
        sql = "SELECT * FROM tasks WHERE 1=1"
        params = []
        if q:
            sql += " AND (title LIKE ? OR description LIKE ? OR assignee LIKE ?)"
            like = "%" + q + "%"
            params += [like, like, like]
        if status:
            sql += " AND status = ?"
            params.append(status)
        if priority:
            sql += " AND priority = ?"
            params.append(priority)
        sql += " ORDER BY CASE status WHEN '完了' THEN 1 ELSE 0 END,"
        sql += " CASE priority WHEN '高' THEN 0 WHEN '中' THEN 1 ELSE 2 END,"
        sql += " due_date IS NULL, due_date, id DESC"
        conn = get_conn()
        try:
            rows = conn.execute(sql, params).fetchall()
            total = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
            done = conn.execute("SELECT COUNT(*) FROM tasks WHERE status='完了'").fetchone()[0]
        finally:
            conn.close()
        self.send_json({
            "tasks": [row_to_task(r) for r in rows],
            "counts": {"total": total, "done": done, "open": total - done},
        })

    def get_task(self, path):
        task_id = self.task_id_from(path)
        if task_id is None:
            return self.send_error_json(400, "IDが不正です")
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            return self.send_error_json(404, "タスクが見つかりません")
        self.send_json(row_to_task(row))

    def create_task(self):
        try:
            data = self.read_json()
        except (ValueError, UnicodeDecodeError):
            return self.send_error_json(400, "JSONの形式が不正です")
        err = validate_task(data)
        if err:
            return self.send_error_json(400, err)
        now = datetime.now().isoformat(timespec="seconds")
        conn = get_conn()
        try:
            cur = conn.execute(
                "INSERT INTO tasks (title, description, status, priority, assignee, due_date, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(data["title"]).strip(),
                    str(data.get("description", "")),
                    data.get("status", "未着手"),
                    data.get("priority", "中"),
                    str(data.get("assignee", "")),
                    data.get("due_date") or None,
                    now, now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
        finally:
            conn.close()
        self.send_json(row_to_task(row), status=201)

    def update_task(self, path):
        task_id = self.task_id_from(path)
        if task_id is None:
            return self.send_error_json(400, "IDが不正です")
        try:
            data = self.read_json()
        except (ValueError, UnicodeDecodeError):
            return self.send_error_json(400, "JSONの形式が不正です")
        err = validate_task(data, partial=True)
        if err:
            return self.send_error_json(400, err)
        allowed = ["title", "description", "status", "priority", "assignee", "due_date"]
        sets, params = [], []
        for key in allowed:
            if key in data:
                value = data[key]
                if key == "title":
                    value = str(value).strip()
                if key == "due_date":
                    value = value or None
                sets.append(key + " = ?")
                params.append(value)
        if not sets:
            return self.send_error_json(400, "更新項目がありません")
        sets.append("updated_at = ?")
        params.append(datetime.now().isoformat(timespec="seconds"))
        params.append(task_id)
        conn = get_conn()
        try:
            cur = conn.execute("UPDATE tasks SET " + ", ".join(sets) + " WHERE id = ?", params)
            conn.commit()
            if cur.rowcount == 0:
                return self.send_error_json(404, "タスクが見つかりません")
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        finally:
            conn.close()
        self.send_json(row_to_task(row))

    def delete_task(self, path):
        task_id = self.task_id_from(path)
        if task_id is None:
            return self.send_error_json(400, "IDが不正です")
        conn = get_conn()
        try:
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            conn.commit()
        finally:
            conn.close()
        if cur.rowcount == 0:
            return self.send_error_json(404, "タスクが見つかりません")
        self.send_json({"deleted": task_id})

    # ---------- 静的ファイル ----------
    def serve_static(self, path):
        if path == "/":
            path = "/index.html"
        rel = unquote(path).lstrip("/")
        target = (STATIC_DIR / rel).resolve()
        # ディレクトリトラバーサル防止
        if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
            return self.send_error_json(403, "アクセスできません")
        if not target.is_file():
            return self.send_error_json(404, "ファイルが見つかりません")
        ctype, _ = mimetypes.guess_type(str(target))
        if ctype and ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)


def main():
    cfg = load_config()
    ap = argparse.ArgumentParser(description="社内向けサンプルWebアプリ（タスク管理）")
    ap.add_argument("--host", default=cfg["host"], help="待ち受けアドレス（既定 127.0.0.1）")
    ap.add_argument("--port", type=int, default=cfg["port"], help="ポート番号（既定 8000）")
    args = ap.parse_args()

    init_db()
    LOG_DIR.mkdir(exist_ok=True)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"サーバ起動: http://{args.host}:{args.port}/  （停止は Ctrl+C）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nサーバを停止します", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
