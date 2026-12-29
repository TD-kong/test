"""SQLite DB ビューアの DB 層（読み取り専用）。

GUI（tkinter）から切り離してあり、ヘッドレスでテストできる。
開く DB は常に ``mode=ro``（読み取り専用）で開くため、
元のファイルを変更することはない。WAL モードの DB も読めるよう
``immutable=1`` は付けない（immutable だと WAL の内容が読めない）。
"""
from __future__ import annotations

import csv
import re
import sqlite3
from pathlib import Path

SQLITE_HEADER = b"SQLite format 3\x00"
PAGE_SIZE = 100
DEFAULT_QUERY_LIMIT = 500

# SQL コンソールで許可する読み取り専用 PRAGMA（小文字）。
READONLY_PRAGMAS = frozenset({
    "table_info", "table_xinfo", "index_list", "index_info",
    "index_xinfo", "foreign_key_list", "foreign_key_check",
    "database_list", "integrity_check", "quick_check",
    "page_size", "page_count", "freelist_count", "encoding",
    "user_version", "schema_version", "application_id",
    "journal_mode", "compile_options", "collation_list",
    "function_list", "module_list", "pragma_list",
    "auto_vacuum", "cache_size", "synchronous", "temp_store",
    "foreign_keys", "recursive_triggers", "reverse_unordered_selects",
})

# 値（= ... や (値)）を付けると書き込みになる PRAGMA。
# table_info(テーブル名) のような「対象指定」は許可するが、
# これらは引数付き＝設定変更なので拒否する。
_PRAGMAS_NO_VALUE = frozenset({
    "journal_mode", "user_version", "schema_version", "application_id",
    "page_size", "encoding", "auto_vacuum", "cache_size", "synchronous",
    "temp_store", "foreign_keys", "recursive_triggers",
    "reverse_unordered_selects", "page_count", "freelist_count",
})

_WRITE_KEYWORDS = (
    "insert", "update", "delete", "drop", "alter", "create", "replace",
    "vacuum", "attach", "detach", "reindex", "analyze", "truncate",
    "grant", "revoke",
)


class ViewerError(Exception):
    """利用者に見せるエラー。"""


def quote_ident(name: str) -> str:
    """テーブル名・列名を安全に引用する（ダブルクォートで囲み、内部の " は "" に）。"""
    return '"' + str(name).replace('"', '""') + '"'


def validate_sqlite_file(path) -> Path:
    """ファイルが存在し、SQLite 形式のヘッダを持つか確認する。"""
    p = Path(path).expanduser()
    if not p.is_file():
        raise ViewerError(f"ファイルが見つかりません: {p}")
    try:
        with p.open("rb") as f:
            header = f.read(len(SQLITE_HEADER))
    except OSError as exc:
        raise ViewerError(f"ファイルを読めません: {p}（{exc}）") from exc
    if header != SQLITE_HEADER:
        raise ViewerError(
            "SQLite データベースファイルではありません"
            f"（ヘッダが一致しません）: {p}")
    return p.resolve()


def open_ro(path) -> sqlite3.Connection:
    """DB を読み取り専用（mode=ro）で開く。元のファイルは変更されない。"""
    p = validate_sqlite_file(path)
    uri = p.as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise ViewerError(f"DB を開けません: {p}（{exc}）") from exc
    conn.row_factory = sqlite3.Row
    return conn


def list_objects(conn: sqlite3.Connection) -> list[dict]:
    """テーブル／ビューの一覧（名前・種別・行数）を返す。内部テーブルは除く。"""
    rows = conn.execute(
        "SELECT name, type, sql FROM sqlite_master "
        "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' "
        "ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END, name"
    ).fetchall()
    objects = []
    for r in rows:
        try:
            count = row_count(conn, r["name"])
        except sqlite3.Error:
            count = None
        objects.append({
            "name": r["name"],
            "type": r["type"],  # 'table' / 'view'
            "sql": r["sql"],
            "row_count": count,
        })
    return objects


def row_count(conn: sqlite3.Connection, name: str) -> int:
    cur = conn.execute(f"SELECT COUNT(*) FROM {quote_ident(name)}")
    return int(cur.fetchone()[0])


def table_columns(conn: sqlite3.Connection, name: str) -> list[dict]:
    """列情報（cid/name/type/notnull/pk/default）を返す。ビューでも使える。"""
    rows = conn.execute(f"PRAGMA table_info({quote_ident(name)})").fetchall()
    columns = [{
        "cid": r[0], "name": r[1], "type": r[2] or "",
        "notnull": bool(r[3]), "default": r[4], "pk": int(r[5] or 0),
    } for r in rows]
    if not columns:
        # PRAGMA で取れない場合（式だけのビュー等）は SELECT の列名を使う。
        cur = conn.execute(f"SELECT * FROM {quote_ident(name)} LIMIT 0")
        columns = [{"cid": i, "name": d[0], "type": "", "notnull": False,
                    "default": None, "pk": 0}
                   for i, d in enumerate(cur.description or [])]
    return columns


def _is_text_column(col: dict) -> bool:
    t = (col.get("type") or "").upper()
    return any(k in t for k in ("CHAR", "TEXT", "CLOB")) or t == ""


def _search_clause(columns: list[dict], search: str):
    """テキスト列全体への LIKE 検索句とパラメータを作る。"""
    text_cols = [c["name"] for c in columns if _is_text_column(c)]
    if not search or not text_cols:
        return "", []
    escaped = (search.replace("\\", "\\\\")
                     .replace("%", "\\%").replace("_", "\\_"))
    pattern = f"%{escaped}%"
    clause = " WHERE (" + " OR ".join(
        f"{quote_ident(c)} LIKE ? ESCAPE '\\'" for c in text_cols) + ")"
    return clause, [pattern] * len(text_cols)


def fetch_page(conn, table, page=1, page_size=PAGE_SIZE,
               sort_column=None, sort_desc=False, search="") -> dict:
    """1 ページ分（既定 100 行）を取得する。検索・並び替え対応。"""
    columns = table_columns(conn, table)
    col_names = [c["name"] for c in columns]
    if not col_names:
        raise ViewerError(f"列情報を取得できません: {table}")
    search = (search or "").strip()
    where, params = _search_clause(columns, search)
    if search and not where:
        # 検索対象のテキスト列が無い場合は 0 件として扱う。
        return {"columns": col_names, "rows": [], "total": 0,
                "page": 1, "page_size": page_size, "total_pages": 1}

    total = int(conn.execute(
        f"SELECT COUNT(*) FROM {quote_ident(table)}{where}", params
    ).fetchone()[0])

    total_pages = max(1, (total + page_size - 1) // page_size)
    page = min(max(1, int(page)), total_pages)

    order = ""
    if sort_column is not None:
        if sort_column not in col_names:
            raise ViewerError(f"並び替え列が不正です: {sort_column}")
        order = (f" ORDER BY {quote_ident(sort_column)} "
                 + ("DESC" if sort_desc else "ASC"))

    rows = conn.execute(
        f"SELECT * FROM {quote_ident(table)}{where}{order} LIMIT ? OFFSET ?",
        [*params, page_size, (page - 1) * page_size],
    ).fetchall()
    return {
        "columns": col_names,
        "rows": [tuple(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def schema_info(conn, name: str) -> dict:
    """列・インデックス・外部キーの情報を返す。"""
    columns = table_columns(conn, name)

    indexes = []
    for r in conn.execute(f"PRAGMA index_list({quote_ident(name)})").fetchall():
        # seq, name, unique, origin, partial
        idx_name = r[1]
        idx_cols = [c[2] for c in conn.execute(
            f"PRAGMA index_info({quote_ident(idx_name)})").fetchall()]
        sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            (idx_name,)).fetchone()
        indexes.append({
            "name": idx_name,
            "unique": bool(r[2]),
            "origin": r[3] if len(r) > 3 else "",
            "columns": idx_cols,
            "sql": sql_row[0] if sql_row else None,
        })

    foreign_keys = []
    for r in conn.execute(
            f"PRAGMA foreign_key_list({quote_ident(name)})").fetchall():
        # id, seq, table, from, to, on_update, on_delete, match
        foreign_keys.append({
            "id": r[0], "seq": r[1], "table": r[2], "from": r[3],
            "to": r[4], "on_update": r[5], "on_delete": r[6],
            "match": r[7] if len(r) > 7 else "",
        })

    return {"columns": columns, "indexes": indexes,
            "foreign_keys": foreign_keys}


def object_sql(conn, name: str) -> str:
    """CREATE 文を返す（関連インデックス／トリガーも続けて付ける）。"""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name=? AND type IN ('table','view')",
        (name,)).fetchone()
    if row is None:
        raise ViewerError(f"オブジェクトが見つかりません: {name}")
    parts = [(row[0] or f"-- {name} の CREATE 文はありません") + ";"]
    related = conn.execute(
        "SELECT type, name, sql FROM sqlite_master "
        "WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL "
        "ORDER BY type, name", (name,)).fetchall()
    for r in related:
        parts.append(f"\n-- {r[0]}: {r[1]}\n{r[2]};")
    return "\n".join(parts)


def _pragma_value(conn, name: str):
    row = conn.execute(f"PRAGMA {name}").fetchone()
    return row[0] if row else None


def db_info(conn, path) -> dict:
    """DB 情報（パス・サイズ・各 PRAGMA・オブジェクト数）を返す。"""
    p = Path(path)
    counts = {"table": 0, "view": 0, "index": 0, "trigger": 0}
    for r in conn.execute(
            "SELECT type, COUNT(*) FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite\\_%' ESCAPE '\\' GROUP BY type"):
        if r[0] in counts:
            counts[r[0]] = int(r[1])
    try:
        size = p.stat().st_size
    except OSError:
        size = None
    return {
        "path": str(p),
        "file_size": size,
        "page_size": _pragma_value(conn, "page_size"),
        "page_count": _pragma_value(conn, "page_count"),
        "freelist_count": _pragma_value(conn, "freelist_count"),
        "encoding": _pragma_value(conn, "encoding"),
        "user_version": _pragma_value(conn, "user_version"),
        "schema_version": _pragma_value(conn, "schema_version"),
        "application_id": _pragma_value(conn, "application_id"),
        "journal_mode": _pragma_value(conn, "journal_mode"),
        "table_count": counts["table"],
        "view_count": counts["view"],
        "index_count": counts["index"],
        "trigger_count": counts["trigger"],
    }


def integrity_check(conn) -> list[str]:
    """PRAGMA integrity_check の結果行を返す（正常時は ['ok']）。"""
    return [str(r[0]) for r in conn.execute("PRAGMA integrity_check").fetchall()]


# ---------------------------------------------------------------------------
# SQL コンソール（読み取り専用クエリのみ）
# ---------------------------------------------------------------------------

def _strip_strings_and_comments(sql: str) -> str:
    """検証用に文字列リテラル・コメント・引用識別子を空白へ置き換える。"""
    out = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        two = sql[i:i + 2]
        if two == "--":
            j = sql.find("\n", i)
            i = n if j < 0 else j
            out.append(" ")
        elif two == "/*":
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                if sql[i] == quote:
                    if sql[i + 1:i + 2] == quote:  # エスケープ '' や ""
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(" ? ")
        elif ch == "[":
            j = sql.find("]", i + 1)
            i = n if j < 0 else j + 1
            out.append(" ? ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def validate_query(sql: str) -> str:
    """読み取り専用クエリか検証し、実行用 SQL（末尾 ; なし）を返す。

    許可: SELECT / WITH ... SELECT / 読み取り専用 PRAGMA。
    書き込みキーワードと複数文は実行前に拒否する。
    """
    if sql is None or not str(sql).strip():
        raise ViewerError("SQL が空です。")
    stripped = _strip_strings_and_comments(str(sql)).strip()
    body = stripped.rstrip(";").strip()
    if not body:
        raise ViewerError("SQL が空です。")
    if ";" in body:
        raise ViewerError("複数の SQL 文は実行できません（1 文だけ入力してください）。")

    lowered = body.lower()
    for kw in _WRITE_KEYWORDS:
        if re.search(rf"\b{kw}\b", lowered):
            raise ViewerError(
                f"書き込み系のキーワード（{kw.upper()}）は実行できません。"
                "このビューアは読み取り専用です。")

    first = re.match(r"[a-z]+", lowered)
    head = first.group(0) if first else ""
    if head == "select":
        pass
    elif head == "with":
        if not re.search(r"\bselect\b", lowered):
            raise ViewerError("WITH は SELECT と組み合わせた場合のみ実行できます。")
    elif head == "pragma":
        m = re.match(r"pragma\s+(?:[a-z_]+\.)?([a-z_]+)\s*(.*)$",
                     lowered, re.DOTALL)
        if not m:
            raise ViewerError("PRAGMA の形式が不正です。")
        name, rest = m.group(1), m.group(2).strip()
        if name not in READONLY_PRAGMAS:
            raise ViewerError(
                f"PRAGMA {name} は許可されていません（読み取り専用 PRAGMA のみ）。")
        if name in _PRAGMAS_NO_VALUE and rest:
            raise ViewerError(
                f"PRAGMA {name} に値を指定する形式（設定変更）は実行できません。")
        if "=" in rest:
            raise ViewerError("PRAGMA への代入（設定変更）は実行できません。")
    else:
        raise ViewerError(
            "SELECT / WITH ... SELECT / 読み取り専用 PRAGMA のみ実行できます。")

    # 実行用には元の SQL を使う（末尾の ; と空白だけ落とす）。
    return str(sql).strip().rstrip(";").strip()


def _authorizer(action, arg1, arg2, db_name, trigger_name):
    """sqlite3 authorizer: 書き込み系アクションをすべて拒否する二重の防壁。"""
    deny = {
        sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE,
        sqlite3.SQLITE_CREATE_INDEX, sqlite3.SQLITE_CREATE_TABLE,
        sqlite3.SQLITE_CREATE_TEMP_INDEX, sqlite3.SQLITE_CREATE_TEMP_TABLE,
        sqlite3.SQLITE_CREATE_TEMP_TRIGGER, sqlite3.SQLITE_CREATE_TEMP_VIEW,
        sqlite3.SQLITE_CREATE_TRIGGER, sqlite3.SQLITE_CREATE_VIEW,
        sqlite3.SQLITE_DROP_INDEX, sqlite3.SQLITE_DROP_TABLE,
        sqlite3.SQLITE_DROP_TEMP_INDEX, sqlite3.SQLITE_DROP_TEMP_TABLE,
        sqlite3.SQLITE_DROP_TEMP_TRIGGER, sqlite3.SQLITE_DROP_TEMP_VIEW,
        sqlite3.SQLITE_DROP_TRIGGER, sqlite3.SQLITE_DROP_VIEW,
        sqlite3.SQLITE_ALTER_TABLE, sqlite3.SQLITE_ATTACH,
        sqlite3.SQLITE_DETACH, sqlite3.SQLITE_REINDEX,
        sqlite3.SQLITE_ANALYZE,
    }
    # 一部定数は環境により存在しない場合がある。
    for const in ("SQLITE_CREATE_VTABLE", "SQLITE_DROP_VTABLE"):
        if hasattr(sqlite3, const):
            deny.add(getattr(sqlite3, const))
    if action in deny:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_PRAGMA:
        name = (arg1 or "").lower()
        if name not in READONLY_PRAGMAS:
            return sqlite3.SQLITE_DENY
        if name in _PRAGMAS_NO_VALUE and arg2 is not None:
            return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def run_query(conn, sql: str, limit: int = DEFAULT_QUERY_LIMIT) -> dict:
    """検証 + authorizer 付きで読み取り専用クエリを実行する。"""
    executable = validate_query(sql)
    limit = max(1, int(limit))
    conn.set_authorizer(_authorizer)
    try:
        cur = conn.execute(executable)
        columns = [d[0] for d in (cur.description or [])]
        fetched = cur.fetchmany(limit + 1)
    except sqlite3.Error as exc:
        raise ViewerError(f"SQL エラー: {exc}") from exc
    finally:
        conn.set_authorizer(None)
    truncated = len(fetched) > limit
    return {
        "columns": columns,
        "rows": [tuple(r) for r in fetched[:limit]],
        "truncated": truncated,
        "limit": limit,
    }


# ---------------------------------------------------------------------------
# CSV 出力 / 表示用整形
# ---------------------------------------------------------------------------

def format_value(value, max_len: int | None = None) -> str:
    """グリッド表示用の文字列。NULL と BLOB は区別できる表記にする。"""
    if value is None:
        return "(NULL)"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<BLOB {len(value)} bytes>"
    text = str(value)
    if max_len is not None and len(text) > max_len:
        return text[:max_len] + "…"
    return text


def _csv_value(value):
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<BLOB {len(value)} bytes>"
    return value


def export_csv(rows, columns, path) -> int:
    """行データを CSV（utf-8-sig / BOM 付き、Excel 対応）で書き出す。"""
    rows = list(rows)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(list(columns))
        for row in rows:
            writer.writerow([_csv_value(v) for v in row])
    return len(rows)


def export_table_csv(conn, table, path, search="") -> int:
    """テーブル／ビューの全行（検索条件があればその範囲）を CSV 出力する。"""
    columns = table_columns(conn, table)
    col_names = [c["name"] for c in columns]
    where, params = _search_clause(columns, (search or "").strip())
    cur = conn.execute(
        f"SELECT * FROM {quote_ident(table)}{where}", params)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(col_names)
        count = 0
        for row in cur:
            writer.writerow([_csv_value(v) for v in row])
            count += 1
    return count


# ---------------------------------------------------------------------------
# サンプル DB
# ---------------------------------------------------------------------------

def create_sample_db(path) -> Path:
    """動作確認用のサンプル DB を作る（既存ファイルは作り直す）。

    複数テーブル・ビュー・インデックス・トリガー・外部キー・
    日本語・NULL・長文・BLOB を含む。employees は 230 件で
    ページング（100 件/ページ）も確認できる。
    """
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        p.unlink()
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(str(p) + suffix)
        if side.exists():
            side.unlink()

    conn = sqlite3.connect(str(p))
    try:
        conn.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE departments (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                location TEXT
            );
            CREATE TABLE employees (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                department_id INTEGER REFERENCES departments(id),
                email TEXT,
                salary INTEGER,
                memo TEXT,
                avatar BLOB,
                hired_on TEXT DEFAULT (date('now'))
            );
            CREATE TABLE products (
                sku TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                price INTEGER NOT NULL DEFAULT 0,
                stock INTEGER NOT NULL DEFAULT 0,
                note TEXT
            );
            CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
            );
            CREATE INDEX idx_employees_department
                ON employees(department_id);
            CREATE INDEX idx_employees_name ON employees(name);
            CREATE VIEW employee_view AS
                SELECT e.id, e.name, d.name AS department, e.email, e.salary
                FROM employees e
                LEFT JOIN departments d ON d.id = e.department_id;
            CREATE TRIGGER trg_employees_insert
            AFTER INSERT ON employees
            BEGIN
                INSERT INTO audit_log(message)
                VALUES ('社員を追加: ' || NEW.name);
            END;
            """
        )
        departments = [
            (1, "営業部", "東京・品川"),
            (2, "開発部", "東京・品川"),
            (3, "総務部", "大阪"),
            (4, "経理部", None),          # NULL の例
            (5, "サポート部", "福岡"),
        ]
        conn.executemany(
            "INSERT INTO departments(id, name, location) VALUES (?, ?, ?)",
            departments)

        surnames = ["佐藤", "鈴木", "高橋", "田中", "渡辺", "伊藤", "山本",
                    "中村", "小林", "加藤", "吉田", "山田", "佐々木", "山口",
                    "松本", "井上", "木村", "林", "斎藤", "清水"]
        given = ["太郎", "花子", "一郎", "美咲", "健", "葵", "翔", "凛",
                 "大輔", "恵", "拓也", "由美"]
        long_memo = ("これは長文テキストのサンプルです。" * 30
                     + "ダブルクリックで詳細ダイアログを開くと全文が読めます。")
        employees = []
        for i in range(1, 231):
            name = surnames[(i - 1) % len(surnames)] + " " + \
                given[(i - 1) % len(given)]
            email = None if i % 7 == 0 else f"user{i:03d}@example.co.jp"
            memo = long_memo if i == 1 else (
                None if i % 5 == 0 else f"メモ {i}: 通常の備考テキストです。")
            avatar = bytes(range(64)) if i % 10 == 0 else None
            employees.append((
                i, name, (i - 1) % 5 + 1, email,
                280000 + (i % 40) * 10000, memo, avatar,
                f"20{15 + i % 10:02d}-{i % 12 + 1:02d}-{i % 28 + 1:02d}",
            ))
        conn.executemany(
            "INSERT INTO employees"
            "(id, name, department_id, email, salary, memo, avatar, hired_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", employees)

        products = [
            (f"SKU-{i:04d}", f"商品{i:02d}（サンプル）", 500 + i * 137,
             i * 3 % 50, None if i % 4 == 0 else f"商品{i}の説明文です。")
            for i in range(1, 31)
        ]
        conn.executemany(
            "INSERT INTO products(sku, name, price, stock, note)"
            " VALUES (?, ?, ?, ?, ?)", products)
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    finally:
        conn.close()
    return p.resolve()
