#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DBファイルビューア (SQLite Viewer)
Python 標準ライブラリのみで動作する、読み取り専用の SQLite データベースビューア。

- 外部パッケージ不要 (pip install 不要)
- DB は常に読み取り専用 (mode=ro) で開くため、元のファイルを変更しない
- SQL コンソールは SELECT / WITH / 読み取り用 PRAGMA のみ許可
  (authorizer でも書き込み系アクションを遮断する二重防御)

起動:
    python app.py                # config.ini の設定で起動
    python app.py --port 8001    # ポート指定
    python app.py --host 0.0.0.0 --port 8001   # 社内共有 (認証なし・社内限定)
"""

import argparse
import configparser
import csv
import io
import json
import mimetypes
import os
import re
import sqlite3
import sys
import time
import traceback
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_NAME = "DBファイルビューア"
APP_VERSION = "1.0.0"
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = BASE_DIR / "uploads"
SAMPLE_DB = DATA_DIR / "sample.db"
SQLITE_HEADER = b"SQLite format 3\x00"
ALLOWED_EXTENSIONS = {".db", ".sqlite", ".sqlite3", ".db3"}
MAX_CELL_TEXT = 20000  # グリッドへ返すテキストの上限 (文字数)。超過分は省略表示

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------

DEFAULT_CONFIG = {
    "host": "127.0.0.1",
    "port": 8001,
    "max_upload_mb": 200,
    "default_row_limit": 500,
    "max_row_limit": 5000,
    "query_timeout_sec": 10,
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    ini_path = BASE_DIR / "config.ini"
    if ini_path.exists():
        parser = configparser.ConfigParser()
        try:
            parser.read(ini_path, encoding="utf-8")
            if parser.has_section("server"):
                s = parser["server"]
                cfg["host"] = s.get("host", cfg["host"]).strip()
                for key in ("port", "max_upload_mb", "default_row_limit",
                            "max_row_limit", "query_timeout_sec"):
                    try:
                        cfg[key] = int(s.get(key, cfg[key]))
                    except (TypeError, ValueError):
                        pass
        except Exception as e:  # 設定ファイルが壊れていても既定値で起動する
            print(f"[警告] config.ini の読み込みに失敗しました: {e}", flush=True)
    return cfg


CONFIG = load_config()


# ---------------------------------------------------------------------------
# サンプル DB の生成 (初回のみ)
# ---------------------------------------------------------------------------

def ensure_sample_db():
    """data/sample.db が無ければサンプルデータ入りで生成する。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SAMPLE_DB.exists():
        return SAMPLE_DB
    conn = sqlite3.connect(str(SAMPLE_DB))
    try:
        cur = conn.cursor()
        cur.executescript(
            """
            CREATE TABLE departments (
                id          INTEGER PRIMARY KEY,
                name        TEXT NOT NULL,
                location    TEXT,
                budget      INTEGER
            );
            CREATE TABLE employees (
                id            INTEGER PRIMARY KEY,
                name          TEXT NOT NULL,
                name_kana     TEXT,
                department_id INTEGER REFERENCES departments(id),
                position      TEXT,
                salary        INTEGER,
                hired_on      TEXT,
                email         TEXT UNIQUE,
                memo          TEXT
            );
            CREATE TABLE products (
                id        INTEGER PRIMARY KEY,
                code      TEXT NOT NULL UNIQUE,
                name      TEXT NOT NULL,
                price     INTEGER NOT NULL,
                stock     INTEGER NOT NULL DEFAULT 0,
                image     BLOB,
                note      TEXT
            );
            CREATE TABLE orders (
                id          INTEGER PRIMARY KEY,
                employee_id INTEGER REFERENCES employees(id),
                ordered_at  TEXT NOT NULL,
                status      TEXT NOT NULL DEFAULT '受付',
                total       INTEGER
            );
            CREATE TABLE order_items (
                order_id   INTEGER NOT NULL REFERENCES orders(id),
                product_id INTEGER NOT NULL REFERENCES products(id),
                quantity   INTEGER NOT NULL,
                unit_price INTEGER NOT NULL,
                PRIMARY KEY (order_id, product_id)
            );
            CREATE TABLE notes (
                id         INTEGER PRIMARY KEY,
                title      TEXT NOT NULL,
                body       TEXT,
                attachment BLOB,
                created_at TEXT NOT NULL
            );
            CREATE INDEX idx_employees_department ON employees(department_id);
            CREATE INDEX idx_orders_employee ON orders(employee_id);
            CREATE VIEW employee_summary AS
                SELECT d.name AS 部署名, COUNT(e.id) AS 人数,
                       AVG(e.salary) AS 平均給与
                FROM departments d
                LEFT JOIN employees e ON e.department_id = d.id
                GROUP BY d.name;
            CREATE TRIGGER trg_orders_total_check
            BEFORE INSERT ON orders
            WHEN NEW.total IS NOT NULL AND NEW.total < 0
            BEGIN
                SELECT RAISE(ABORT, 'total must not be negative');
            END;
            """
        )
        departments = [
            (1, "営業部", "東京本社 5F", 12000000),
            (2, "開発部", "東京本社 6F", 30000000),
            (3, "総務部", "東京本社 4F", 5000000),
            (4, "大阪支店", "大阪市北区", None),
        ]
        cur.executemany("INSERT INTO departments VALUES (?,?,?,?)", departments)

        long_memo = ("これは長いテキストの表示確認用メモです。" * 30
                     + "\n改行も含まれています。セルをダブルクリックすると全文が表示されます。")
        employees = [
            (1, "山田 太郎", "ヤマダ タロウ", 1, "部長", 650000, "2015-04-01",
             "yamada@example.co.jp", None),
            (2, "佐藤 花子", "サトウ ハナコ", 2, "主任", 480000, "2018-04-01",
             "sato@example.co.jp", "Python と SQL が得意。"),
            (3, "鈴木 一郎", "スズキ イチロウ", 2, "一般", 350000, "2021-10-01",
             "suzuki@example.co.jp", long_memo),
            (4, "高橋 美咲", "タカハシ ミサキ", 3, "一般", 320000, "2022-04-01",
             None, None),
            (5, "田中 健", "タナカ ケン", 4, "課長", 550000, "2012-04-01",
             "tanaka@example.co.jp", "大阪支店勤務。"),
            (6, "伊藤 葵", "イトウ アオイ", 2, "一般", None, "2024-04-01",
             "ito@example.co.jp", "新入社員。給与は未確定のため NULL。"),
            (7, "渡辺 翔", "ワタナベ ショウ", 1, "一般", 380000, "2020-04-01",
             "watanabe@example.co.jp", None),
            (8, "中村 凛", "ナカムラ リン", None, "一般", 300000, "2023-04-01",
             "nakamura@example.co.jp", "部署未配属 (department_id が NULL)。"),
        ]
        cur.executemany("INSERT INTO employees VALUES (?,?,?,?,?,?,?,?,?)", employees)

        # BLOB の例: PNG ヘッダ風のバイナリ
        fake_png = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
        products = [
            (1, "P-001", "ノートPC 14インチ", 158000, 12, fake_png, "在庫あり"),
            (2, "P-002", "ワイヤレスマウス", 3980, 120, None, None),
            (3, "P-003", "メカニカルキーボード", 12800, 0, b"\x00\x01\x02\x03", "在庫切れ"),
            (4, "P-004", "27インチモニター", 49800, 8, None, "4K対応"),
            (5, "P-005", "USB-Cハブ", 5980, 45, None, None),
        ]
        cur.executemany("INSERT INTO products VALUES (?,?,?,?,?,?,?)", products)

        orders = [
            (1, 2, "2026-12-01 10:30:00", "完了", 161980),
            (2, 1, "2026-12-05 14:00:00", "発送済", 7960),
            (3, 3, "2026-12-10 09:15:00", "受付", None),
        ]
        cur.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", orders)
        items = [
            (1, 1, 1, 158000), (1, 2, 1, 3980),
            (2, 2, 2, 3980),
            (3, 4, 1, 49800),
        ]
        cur.executemany("INSERT INTO order_items VALUES (?,?,?,?)", items)

        notes = [
            (1, "使い方メモ",
             "左のテーブル一覧をクリックするとデータが表示されます。\n"
             "上部の検索ボックスでテーブル内を横断検索できます。", None,
             "2026-12-27 09:00:00"),
            (2, "長文サンプル", long_memo, fake_png, "2026-12-27 10:00:00"),
            (3, "NULL の例", None, None, "2026-12-27 11:00:00"),
        ]
        cur.executemany("INSERT INTO notes VALUES (?,?,?,?,?)", notes)
        cur.execute("PRAGMA user_version = 3")
        conn.commit()
    finally:
        conn.close()
    print(f"サンプルDBを生成しました: {SAMPLE_DB}", flush=True)
    return SAMPLE_DB


# ---------------------------------------------------------------------------
# DB 接続 (読み取り専用) と安全対策
# ---------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def resolve_db_path(raw):
    """クライアントから渡された DB パスを検証して Path を返す。

    - 相対パスはアプリのフォルダ基準 (uploads/xxx.db, data/sample.db など)
    - 絶対パスはそのまま (社内共有フォルダの DB を開く用途)
    - SQLite ファイルでないものは開かない (任意ファイル読み取り防止)
    """
    if not raw or not isinstance(raw, str):
        raise ApiError("DBファイルが指定されていません。まずDBを開いてください。")
    p = Path(raw.strip().strip('"'))
    if not p.is_absolute():
        p = BASE_DIR / p
    try:
        p = p.resolve()
    except OSError:
        pass
    if not p.exists():
        raise ApiError(f"ファイルが見つかりません: {raw}", 404)
    if not p.is_file():
        raise ApiError(f"ファイルではありません: {raw}")
    try:
        with open(p, "rb") as f:
            header = f.read(16)
    except OSError as e:
        raise ApiError(f"ファイルを開けません: {e}", 403)
    if header != SQLITE_HEADER:
        raise ApiError("SQLite データベースファイルではありません"
                       "（ヘッダが一致しません）。 .db / .sqlite / .sqlite3 ファイルを指定してください。")
    return p


def connect_ro(path, timeout_sec=None):
    """読み取り専用で接続する。元のファイルは一切変更されない。"""
    uri = "file:" + urllib.parse.quote(str(path), safe="/:") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    if timeout_sec:
        deadline = time.monotonic() + timeout_sec

        def progress():
            return 1 if time.monotonic() > deadline else 0

        conn.set_progress_handler(progress, 5000)
    return conn


def quote_ident(name):
    return '"' + str(name).replace('"', '""') + '"'


def cell_value(v):
    """セル値を JSON 化可能な形にする。NULL / BLOB / 長文を区別できるようにする。"""
    if v is None:
        return {"type": "null", "value": None}
    if isinstance(v, (bytes, bytearray, memoryview)):
        b = bytes(v)
        return {"type": "blob", "value": None, "size": len(b),
                "hex": b[:32].hex(" ")}
    if isinstance(v, str):
        if len(v) > MAX_CELL_TEXT:
            return {"type": "text", "value": v[:MAX_CELL_TEXT],
                    "truncated": True, "length": len(v)}
        return {"type": "text", "value": v}
    if isinstance(v, float):
        return {"type": "real", "value": v}
    return {"type": "integer", "value": v}


def rows_to_json(cursor, rows):
    columns = [d[0] for d in cursor.description] if cursor.description else []
    return columns, [[cell_value(v) for v in row] for row in rows]


# --- SQL コンソールの安全対策 ------------------------------------------------

FORBIDDEN_KEYWORDS = [
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "REPLACE",
    "ATTACH", "DETACH", "VACUUM", "REINDEX", "ANALYZE", "TRUNCATE",
    "GRANT", "REVOKE",
]
# 読み取り専用 PRAGMA の許可リスト (これ以外・代入形式は拒否)
ALLOWED_PRAGMAS = {
    "table_info", "table_xinfo", "index_list", "index_info", "index_xinfo",
    "foreign_key_list", "foreign_key_check", "integrity_check", "quick_check",
    "page_size", "page_count", "freelist_count", "encoding", "user_version",
    "application_id", "schema_version", "journal_mode", "database_list",
    "compile_options", "function_list", "module_list", "pragma_list",
    "collation_list",
}
# 引数 (括弧) を取ってよい PRAGMA。それ以外は引数なしの読み取りのみ
PRAGMAS_WITH_ARG = {
    "table_info", "table_xinfo", "index_list", "index_info", "index_xinfo",
    "foreign_key_list", "foreign_key_check", "integrity_check", "quick_check",
}


def strip_sql_literals(sql):
    """文字列リテラル・引用識別子・コメントを取り除く (キーワード検査用)。"""
    out = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "-" and sql[i:i + 2] == "--":
            j = sql.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and sql[i:i + 2] == "/*":
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif c in ("'", '"', "`"):
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if sql[j + 1:j + 2] == c:  # '' のようなエスケープ
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
            out.append(" ? ")
        elif c == "[":
            j = sql.find("]", i)
            i = n if j < 0 else j + 1
            out.append(" ? ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def validate_readonly_sql(sql):
    """SELECT / WITH / 読み取り用 PRAGMA のみ許可する。違反時は ApiError。"""
    if not sql or not sql.strip():
        raise ApiError("SQLが入力されていません。")
    stripped = strip_sql_literals(sql).strip()
    # 末尾のセミコロン1つは許容。それ以外のセミコロンは複数文として拒否
    core = stripped.rstrip()
    if core.endswith(";"):
        core = core[:-1].rstrip()
    if ";" in core:
        raise ApiError("複数のSQL文は実行できません。1文だけ入力してください。")
    m = re.match(r"\(?\s*([A-Za-z]+)", core)
    if not m:
        raise ApiError("SQLを解釈できませんでした。")
    first = m.group(1).upper()
    if first == "PRAGMA":
        pm = re.match(r"PRAGMA\s+([A-Za-z_][A-Za-z0-9_]*)", core, re.IGNORECASE)
        name = pm.group(1).lower() if pm else ""
        if "=" in core or name not in ALLOWED_PRAGMAS or \
                ("(" in core and name not in PRAGMAS_WITH_ARG):
            raise ApiError(
                f"PRAGMA {name or ''} は実行できません。"
                "読み取り専用の PRAGMA (table_info, integrity_check など) のみ許可しています。")
        return
    if first not in ("SELECT", "WITH"):
        raise ApiError(
            f"{first} 文は実行できません。このビューアは読み取り専用で、"
            "SELECT / WITH / 読み取り用 PRAGMA のみ実行できます。")
    for kw in FORBIDDEN_KEYWORDS:
        if re.search(r"\b" + kw + r"\b", core, re.IGNORECASE):
            raise ApiError(
                f"{kw} を含むSQLは実行できません。このビューアは読み取り専用です。")


def make_authorizer():
    """sqlite3 authorizer: 書き込み系アクションを DB エンジン側でも遮断する。"""
    allowed = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }

    def authorizer(action, arg1, arg2, db_name, trigger_name):
        if action in allowed:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA:
            if arg1 and arg1.lower() in ALLOWED_PRAGMAS and arg2 is None:
                return sqlite3.SQLITE_OK
            # table_info('t') のように引数を取る読み取り PRAGMA も許可
            if arg1 and arg1.lower() in ("table_info", "table_xinfo", "index_list",
                                          "index_info", "index_xinfo",
                                          "foreign_key_list", "integrity_check",
                                          "quick_check", "foreign_key_check"):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_TRANSACTION:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    return authorizer


# ---------------------------------------------------------------------------
# DB 情報取得
# ---------------------------------------------------------------------------

def list_objects(conn):
    rows = conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
    tables, views, indexes, triggers = [], [], [], []
    for r in rows:
        item = {"name": r["name"], "table": r["tbl_name"], "sql": r["sql"]}
        if r["type"] == "table":
            tables.append(item)
        elif r["type"] == "view":
            views.append(item)
        elif r["type"] == "index":
            indexes.append(item)
        elif r["type"] == "trigger":
            triggers.append(item)
    return tables, views, indexes, triggers


def tables_with_counts(path):
    conn = connect_ro(path, timeout_sec=max(CONFIG["query_timeout_sec"], 30))
    try:
        tables, views, _, _ = list_objects(conn)
        for item in tables + views:
            try:
                item["row_count"] = conn.execute(
                    f"SELECT COUNT(*) FROM {quote_ident(item['name'])}"
                ).fetchone()[0]
            except sqlite3.Error:
                item["row_count"] = None
        return tables, views
    finally:
        conn.close()


def db_info(path):
    conn = connect_ro(path, timeout_sec=CONFIG["query_timeout_sec"])
    try:
        def pragma(name):
            try:
                row = conn.execute(f"PRAGMA {name}").fetchone()
                return row[0] if row else None
            except sqlite3.Error:
                return None

        tables, views, indexes, triggers = list_objects(conn)
        return {
            "path": str(path),
            "name": path.name,
            "file_size": path.stat().st_size,
            "page_size": pragma("page_size"),
            "page_count": pragma("page_count"),
            "freelist_count": pragma("freelist_count"),
            "encoding": pragma("encoding"),
            "user_version": pragma("user_version"),
            "application_id": pragma("application_id"),
            "schema_version": pragma("schema_version"),
            "journal_mode": pragma("journal_mode"),
            "sqlite_version": sqlite3.sqlite_version,
            "table_count": len(tables),
            "view_count": len(views),
            "index_count": len(indexes),
            "trigger_count": len(triggers),
        }
    finally:
        conn.close()


def open_db_result(path):
    tables, views = tables_with_counts(path)
    return {"db": str(path), "name": path.name, "info": db_info(path),
            "tables": tables, "views": views}


def get_table_or_404(conn, table):
    row = conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name = ? "
        "AND type IN ('table','view')", (table,)).fetchone()
    if not row:
        raise ApiError(f"テーブル/ビューが見つかりません: {table}", 404)
    return row


def table_columns(conn, table):
    rows = conn.execute(f"PRAGMA table_xinfo({quote_ident(table)})").fetchall()
    # table_xinfo: cid, name, type, notnull, dflt_value, pk, hidden
    return [{"cid": r[0], "name": r[1], "type": r[2] or "",
             "notnull": bool(r[3]), "default": r[4], "pk": r[5],
             "hidden": r[6]} for r in rows]


def schema_result(path, table):
    conn = connect_ro(path, timeout_sec=CONFIG["query_timeout_sec"])
    try:
        obj = get_table_or_404(conn, table)
        columns = table_columns(conn, table)
        fks = []
        try:
            for r in conn.execute(
                    f"PRAGMA foreign_key_list({quote_ident(table)})").fetchall():
                # id, seq, table, from, to, on_update, on_delete, match
                fks.append({"id": r[0], "seq": r[1], "ref_table": r[2],
                            "from": r[3], "to": r[4], "on_update": r[5],
                            "on_delete": r[6]})
        except sqlite3.Error:
            pass
        indexes = []
        try:
            for r in conn.execute(
                    f"PRAGMA index_list({quote_ident(table)})").fetchall():
                # seq, name, unique, origin, partial
                cols = [c[2] for c in conn.execute(
                    f"PRAGMA index_info({quote_ident(r[1])})").fetchall()]
                indexes.append({"name": r[1], "unique": bool(r[2]),
                                "origin": r[3], "partial": bool(r[4]),
                                "columns": cols})
        except sqlite3.Error:
            pass
        return {"table": table, "type": obj["type"], "sql": obj["sql"],
                "columns": columns, "foreign_keys": fks, "indexes": indexes}
    finally:
        conn.close()


def like_escape(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_where(columns, q, filters):
    """全体検索 (テキスト列への LIKE) と列別フィルタから WHERE 句を作る。"""
    clauses, params = [], []
    col_names = [c["name"] for c in columns]
    if q:
        text_cols = [c["name"] for c in columns
                     if not c["type"] or re.search(r"CHAR|TEXT|CLOB", c["type"], re.I)]
        if not text_cols:
            text_cols = col_names
        pattern = "%" + like_escape(q) + "%"
        clauses.append("(" + " OR ".join(
            f"CAST({quote_ident(c)} AS TEXT) LIKE ? ESCAPE '\\'"
            for c in text_cols) + ")")
        params.extend([pattern] * len(text_cols))
    for col, val in (filters or {}).items():
        if col in col_names and val not in (None, ""):
            clauses.append(f"CAST({quote_ident(col)} AS TEXT) LIKE ? ESCAPE '\\'")
            params.append("%" + like_escape(str(val)) + "%")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where, params


def rows_result(path, table, page, page_size, sort, direction, q, filters):
    page = max(1, page)
    page_size = min(max(1, page_size), CONFIG["max_row_limit"])
    conn = connect_ro(path, timeout_sec=CONFIG["query_timeout_sec"])
    try:
        get_table_or_404(conn, table)
        columns = table_columns(conn, table)
        col_names = [c["name"] for c in columns]
        where, params = build_where(columns, q, filters)
        total = conn.execute(
            f"SELECT COUNT(*) FROM {quote_ident(table)}{where}", params
        ).fetchone()[0]
        order = ""
        if sort and sort in col_names:
            order = f" ORDER BY {quote_ident(sort)} " + \
                    ("DESC" if direction == "desc" else "ASC")
        offset = (page - 1) * page_size
        cur = conn.execute(
            f"SELECT * FROM {quote_ident(table)}{where}{order} LIMIT ? OFFSET ?",
            params + [page_size, offset])
        fetched = cur.fetchall()
        col_list, data = rows_to_json(cur, fetched)
        return {"table": table, "columns": col_list, "rows": data,
                "total": total, "page": page, "page_size": page_size,
                "total_pages": max(1, -(-total // page_size))}
    finally:
        conn.close()


def run_query(path, sql, limit):
    validate_readonly_sql(sql)
    limit = min(max(1, limit or CONFIG["default_row_limit"]),
                CONFIG["max_row_limit"])
    conn = connect_ro(path, timeout_sec=CONFIG["query_timeout_sec"])
    try:
        conn.set_authorizer(make_authorizer())
        started = time.monotonic()
        try:
            cur = conn.execute(sql)
            fetched = cur.fetchmany(limit + 1)
        except sqlite3.Warning as e:
            raise ApiError(f"実行できません: {e}（1文だけ入力してください）")
        except sqlite3.Error as e:
            msg = str(e)
            if "interrupted" in msg.lower():
                raise ApiError(
                    f"クエリがタイムアウトしました"
                    f"（{CONFIG['query_timeout_sec']}秒）。条件を絞ってください。")
            if "not authorized" in msg.lower() or "readonly" in msg.lower():
                raise ApiError("このSQLは読み取り専用ビューアでは実行できません。")
            raise ApiError(f"SQLエラー: {msg}")
        truncated = len(fetched) > limit
        fetched = fetched[:limit]
        columns, data = rows_to_json(cur, fetched)
        return {"columns": columns, "rows": data, "row_count": len(data),
                "truncated": truncated, "limit": limit,
                "elapsed_ms": round((time.monotonic() - started) * 1000)}
    finally:
        conn.close()


def export_rows(path, table, fmt, scope, page, page_size, sort, direction,
                q, filters):
    """テーブルデータを CSV / JSON 文字列で返す。(content, mime, filename)"""
    conn = connect_ro(path, timeout_sec=max(CONFIG["query_timeout_sec"], 30))
    try:
        get_table_or_404(conn, table)
        columns = table_columns(conn, table)
        col_names = [c["name"] for c in columns]
        where, params = build_where(columns, q, filters)
        order = ""
        if sort and sort in col_names:
            order = f" ORDER BY {quote_ident(sort)} " + \
                    ("DESC" if direction == "desc" else "ASC")
        if scope == "page":
            limit = min(max(1, page_size), CONFIG["max_row_limit"])
            offset = (max(1, page) - 1) * limit
            sql = (f"SELECT * FROM {quote_ident(table)}{where}{order} "
                   f"LIMIT ? OFFSET ?")
            cur = conn.execute(sql, params + [limit, offset])
        else:  # all: フィルタ適用後の全件 (上限 max_row_limit)
            sql = f"SELECT * FROM {quote_ident(table)}{where}{order} LIMIT ?"
            cur = conn.execute(sql, params + [CONFIG["max_row_limit"]])
        fetched = cur.fetchall()
        col_list = [d[0] for d in cur.description]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        if fmt == "json":
            records = []
            for row in fetched:
                rec = {}
                for name, v in zip(col_list, row):
                    if isinstance(v, (bytes, bytearray, memoryview)):
                        rec[name] = {"_blob_size": len(bytes(v)),
                                     "_blob_hex": bytes(v)[:32].hex(" ")}
                    else:
                        rec[name] = v
                records.append(rec)
            return (json.dumps(records, ensure_ascii=False, indent=2),
                    "application/json; charset=utf-8",
                    f"{table}_{stamp}.json")
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(col_list)
        for row in fetched:
            writer.writerow([
                "" if v is None else
                f"<BLOB {len(bytes(v))} bytes>" if isinstance(
                    v, (bytes, bytearray, memoryview)) else v
                for v in row])
        # Excel で文字化けしないよう BOM 付き UTF-8
        return ("\ufeff" + buf.getvalue(), "text/csv; charset=utf-8",
                f"{table}_{stamp}.csv")
    finally:
        conn.close()


def export_query_csv(path, sql, limit):
    validate_readonly_sql(sql)
    limit = min(max(1, limit or CONFIG["default_row_limit"]),
                CONFIG["max_row_limit"])
    conn = connect_ro(path, timeout_sec=CONFIG["query_timeout_sec"])
    try:
        conn.set_authorizer(make_authorizer())
        try:
            cur = conn.execute(sql)
            fetched = cur.fetchmany(limit)
        except sqlite3.Error as e:
            raise ApiError(f"SQLエラー: {e}")
        col_list = [d[0] for d in cur.description] if cur.description else []
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(col_list)
        for row in fetched:
            writer.writerow([
                "" if v is None else
                f"<BLOB {len(bytes(v))} bytes>" if isinstance(
                    v, (bytes, bytearray, memoryview)) else v
                for v in row])
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return ("\ufeff" + buf.getvalue(), "text/csv; charset=utf-8",
                f"query_{stamp}.csv")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# アップロード
# ---------------------------------------------------------------------------

def sanitize_filename(name):
    name = Path(name or "uploaded.db").name  # パス部分を除去
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    if not name:
        name = "uploaded.db"
    return name


def save_uploaded(filename, data_iter):
    """アップロードされた DB を uploads/ に保存し Path を返す。

    data_iter は bytes のチャンクを yield するイテレータ。
    """
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    safe = sanitize_filename(filename)
    ext = Path(safe).suffix.lower()
    if ext and ext not in ALLOWED_EXTENSIONS:
        raise ApiError(f"拡張子 {ext} は対応していません。"
                       ".db / .sqlite / .sqlite3 ファイルをアップロードしてください。")
    dest = UPLOADS_DIR / safe
    if dest.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = UPLOADS_DIR / f"{dest.stem}_{stamp}{dest.suffix}"
    max_bytes = CONFIG["max_upload_mb"] * 1024 * 1024
    written = 0
    try:
        with open(dest, "wb") as f:
            for chunk in data_iter:
                written += len(chunk)
                if written > max_bytes:
                    raise ApiError(
                        f"ファイルサイズが上限（{CONFIG['max_upload_mb']}MB）を"
                        "超えています。大きなDBはパス指定で開いてください。", 413)
                f.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if written == 0:
        dest.unlink(missing_ok=True)
        raise ApiError("空のファイルがアップロードされました。")
    with open(dest, "rb") as f:
        header = f.read(16)
    if header != SQLITE_HEADER:
        dest.unlink(missing_ok=True)
        raise ApiError("SQLite データベースファイルではありません"
                       "（ヘッダが一致しません）。")
    return dest


def parse_multipart(body, content_type):
    """multipart/form-data を手動パースし (filename, bytes) を返す。

    cgi モジュールは Python 3.13 で削除されたため使わない。
    フロントエンドは raw body 送信を使うが、curl -F 等にも対応する。
    """
    m = re.search(r'boundary="?([^";]+)"?', content_type or "")
    if not m:
        raise ApiError("multipart の boundary が見つかりません。")
    boundary = ("--" + m.group(1)).encode()
    parts = body.split(boundary)
    for part in parts:
        if b"filename=" not in part:
            continue
        head, sep, data = part.partition(b"\r\n\r\n")
        if not sep:
            head, sep, data = part.partition(b"\n\n")
        if not sep:
            continue
        fm = re.search(rb'filename="([^"]*)"', head)
        filename = fm.group(1).decode("utf-8", "replace") if fm else "uploaded.db"
        if data.endswith(b"\r\n"):
            data = data[:-2]
        elif data.endswith(b"\n"):
            data = data[:-1]
        if filename:
            return filename, data
    raise ApiError("アップロードされたファイルが見つかりません。")


# ---------------------------------------------------------------------------
# HTTP ハンドラ
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "SqliteViewer/" + APP_VERSION
    protocol_version = "HTTP/1.1"

    # --- 共通ユーティリティ ---
    def log_message(self, fmt, *args):
        print(f"{self.address_string()} - {fmt % args}", flush=True)

    def send_bytes(self, body, status=200, content_type="application/json; charset=utf-8",
                   extra_headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, status=200):
        self.send_bytes(json.dumps(obj, ensure_ascii=False), status)

    def send_error_json(self, message, status=400):
        self.send_json({"error": message}, status)

    def read_json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 10 * 1024 * 1024:
            raise ApiError("リクエストが大きすぎます。", 413)
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError("JSON の形式が正しくありません。")

    @staticmethod
    def int_param(params, name, default):
        try:
            return int(params.get(name, [default])[0])
        except (TypeError, ValueError):
            return default

    def parse_filters(self, params):
        raw = params.get("filters", [""])[0]
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    # --- ルーティング ---
    def do_GET(self):
        try:
            self.route_get()
        except ApiError as e:
            self.send_error_json(e.message, e.status)
        except BrokenPipeError:
            pass
        except Exception:
            traceback.print_exc()
            self.send_error_json("サーバ内部エラーが発生しました。", 500)

    def do_POST(self):
        try:
            self.route_post()
        except ApiError as e:
            self.send_error_json(e.message, e.status)
        except BrokenPipeError:
            pass
        except Exception:
            traceback.print_exc()
            self.send_error_json("サーバ内部エラーが発生しました。", 500)

    def route_get(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            return self.serve_static("index.html")
        if path.startswith("/static/"):
            return self.serve_static(path[len("/static/"):])

        if path == "/api/health":
            return self.send_json({
                "status": "ok", "app": APP_NAME, "version": APP_VERSION,
                "sqlite_version": sqlite3.sqlite_version,
                "time": datetime.now().isoformat(timespec="seconds"),
            })
        if path == "/api/config":
            return self.send_json({
                "max_upload_mb": CONFIG["max_upload_mb"],
                "default_row_limit": CONFIG["default_row_limit"],
                "max_row_limit": CONFIG["max_row_limit"],
                "query_timeout_sec": CONFIG["query_timeout_sec"],
            })

        # 以降は DB 指定が必要
        db_path = resolve_db_path(params.get("db", [""])[0])
        if path == "/api/tables":
            tables, views = tables_with_counts(db_path)
            return self.send_json({"db": str(db_path), "tables": tables,
                                   "views": views})
        if path == "/api/schema":
            return self.send_json(schema_result(
                db_path, params.get("table", [""])[0]))
        if path == "/api/rows":
            return self.send_json(rows_result(
                db_path,
                params.get("table", [""])[0],
                self.int_param(params, "page", 1),
                self.int_param(params, "page_size", 50),
                params.get("sort", [""])[0],
                params.get("dir", ["asc"])[0],
                params.get("q", [""])[0],
                self.parse_filters(params),
            ))
        if path == "/api/objects":
            conn = connect_ro(db_path, timeout_sec=CONFIG["query_timeout_sec"])
            try:
                tables, views, indexes, triggers = list_objects(conn)
            finally:
                conn.close()
            return self.send_json({"tables": tables, "views": views,
                                   "indexes": indexes, "triggers": triggers})
        if path == "/api/dbinfo":
            return self.send_json(db_info(db_path))
        if path == "/api/integrity":
            conn = connect_ro(db_path, timeout_sec=60)
            try:
                rows = [r[0] for r in conn.execute(
                    "PRAGMA integrity_check(20)").fetchall()]
            except sqlite3.Error as e:
                raise ApiError(f"整合性チェックに失敗しました: {e}")
            finally:
                conn.close()
            return self.send_json({"ok": rows == ["ok"], "results": rows})
        if path == "/api/export":
            content, mime, filename = export_rows(
                db_path,
                params.get("table", [""])[0],
                params.get("format", ["csv"])[0],
                params.get("scope", ["all"])[0],
                self.int_param(params, "page", 1),
                self.int_param(params, "page_size", 50),
                params.get("sort", [""])[0],
                params.get("dir", ["asc"])[0],
                params.get("q", [""])[0],
                self.parse_filters(params),
            )
            return self.send_download(content, mime, filename)

        self.send_error_json("見つかりません: " + path, 404)

    def route_post(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/open":
            body = self.read_json_body()
            db_path = resolve_db_path(body.get("path", ""))
            return self.send_json(open_db_result(db_path))

        if path == "/api/open-sample":
            self.read_json_body()
            return self.send_json(open_db_result(ensure_sample_db()))

        if path == "/api/upload":
            return self.handle_upload()

        if path == "/api/query":
            body = self.read_json_body()
            db_path = resolve_db_path(body.get("db", ""))
            limit = body.get("limit") or CONFIG["default_row_limit"]
            return self.send_json(run_query(db_path, body.get("sql", ""),
                                            int(limit)))

        if path == "/api/export-query":
            body = self.read_json_body()
            db_path = resolve_db_path(body.get("db", ""))
            limit = body.get("limit") or CONFIG["default_row_limit"]
            content, mime, filename = export_query_csv(
                db_path, body.get("sql", ""), int(limit))
            return self.send_download(content, mime, filename)

        self.send_error_json("見つかりません: " + path, 404)

    def handle_upload(self):
        """ファイルアップロード。

        方式1 (フロントエンドが使用): raw body + X-Filename ヘッダ (URLエンコード)
        方式2: multipart/form-data (curl -F file=@x.db など)
        """
        length = int(self.headers.get("Content-Length") or 0)
        max_bytes = CONFIG["max_upload_mb"] * 1024 * 1024
        if length <= 0:
            raise ApiError("ファイルが送信されていません。")
        if length > max_bytes + 1024 * 1024:  # multipart の余分を少し許容
            raise ApiError(
                f"ファイルサイズが上限（{CONFIG['max_upload_mb']}MB）を"
                "超えています。大きなDBはパス指定で開いてください。", 413)
        content_type = self.headers.get("Content-Type", "")
        if content_type.startswith("multipart/form-data"):
            body = self.rfile.read(length)
            filename, data = parse_multipart(body, content_type)
            dest = save_uploaded(filename, [data])
        else:
            raw_name = self.headers.get("X-Filename", "uploaded.db")
            filename = urllib.parse.unquote(raw_name)

            def chunks():
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 256, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

            dest = save_uploaded(filename, chunks())
        result = open_db_result(dest)
        result["uploaded"] = True
        self.send_json(result)

    def send_download(self, content, mime, filename):
        # 日本語ファイル名対応 (RFC 5987)
        disposition = ("attachment; filename=\"download\"; filename*=UTF-8''"
                       + urllib.parse.quote(filename))
        self.send_bytes(content, 200, mime,
                        {"Content-Disposition": disposition})

    def serve_static(self, rel):
        rel = urllib.parse.unquote(rel)
        target = (STATIC_DIR / rel).resolve()
        # パストラバーサル防止: static 配下以外は配信しない
        if STATIC_DIR.resolve() not in target.parents and \
                target != STATIC_DIR.resolve():
            return self.send_error_json("見つかりません。", 404)
        if not target.is_file():
            return self.send_error_json("見つかりません: " + rel, 404)
        mime, _ = mimetypes.guess_type(str(target))
        if mime and mime.startswith("text/") or target.suffix in (".js", ".css"):
            mime = (mime or "text/plain") + "; charset=utf-8"
        self.send_bytes(target.read_bytes(), 200,
                        mime or "application/octet-stream")


def main():
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--host", default=None,
                        help="待ち受けアドレス (既定: config.ini / 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None,
                        help="ポート番号 (既定: config.ini / 8001)")
    args = parser.parse_args()
    host = args.host or CONFIG["host"]
    port = args.port or CONFIG["port"]

    for d in (DATA_DIR, UPLOADS_DIR, BASE_DIR / "logs"):
        d.mkdir(parents=True, exist_ok=True)
    ensure_sample_db()

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    print(f"{APP_NAME} v{APP_VERSION} を起動しました", flush=True)
    print(f"  URL: http://{host}:{port}/", flush=True)
    print("  停止: Ctrl+C (または stop.bat)", flush=True)
    if host == "0.0.0.0":
        print("  [注意] 社内共有モードです。認証はないため社内ネットワーク限定で"
              "使ってください。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n停止しました。", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
