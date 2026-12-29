"""SQLite DB ビューア（読み取り専用デスクトップアプリ）

Python 標準ライブラリのみ（tkinter + sqlite3）で動きます。
pip install は不要です。開いた DB は mode=ro で開くため、
元のファイルを変更することはありません。

起動:  py app.py   /   run.bat（コンソールなし）
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

import viewer_db  # noqa: E402
from viewer_db import ViewerError  # noqa: E402

CONFIG_PATH = BASE_DIR / "config.json"
LOG_PATH = BASE_DIR / "logs" / "app.log"
SAMPLE_DB_PATH = BASE_DIR / "data" / "sample.db"
PAGE_SIZE = viewer_db.PAGE_SIZE
MAX_RECENT = 10
MAX_HISTORY = 50


def ensure_std_streams() -> None:
    """pythonw/pyw 起動時は sys.stdout/stderr が None になる。

    その状態で print や traceback 出力を行うと例外になり、
    コンソールもないため無言で落ちてしまう。先にログファイルへ
    差し替えておく。
    """
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            try:
                LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
                stream = LOG_PATH.open("a", encoding="utf-8", buffering=1)
            except OSError:
                import os
                stream = open(os.devnull, "w", encoding="utf-8")
            setattr(sys, name, stream)
            setattr(sys, "__" + name + "__", stream)


ensure_std_streams()


def log_error(exc: BaseException) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write("".join(traceback.format_exception(exc)) + "\n")
    except OSError:
        pass


def _excepthook(exc_type, exc, tb) -> None:
    log_error(exc)
    try:
        from tkinter import messagebox
        messagebox.showerror(
            "エラー",
            f"エラーが発生しました。\n{exc}\n詳細: {LOG_PATH}")
    except Exception:
        pass


sys.excepthook = _excepthook


def enable_high_dpi() -> None:
    """Windows の高DPI環境でぼやけないようにする（Windows以外では何もしない）。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def load_config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _format_size(size) -> str:
    if size is None:
        return "—"
    size = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:,.0f} {unit}" if unit == "B" else f"{size:,.1f} {unit}"
        size /= 1024
    return f"{size:,.1f} GB"


class ViewerApp:
    def __init__(self, root):
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        self.tk = tk
        self.ttk = ttk
        self.messagebox = messagebox
        self.filedialog = filedialog
        self.root = root

        self.conn = None
        self.db_path: Path | None = None
        self.objects: list[dict] = []
        self.current_table: str | None = None
        self.page = 1
        self.total_pages = 1
        self.sort_column: str | None = None
        self.sort_desc = False
        self.current_columns: list[str] = []
        self.current_rows: list[tuple] = []
        self.query_columns: list[str] = []
        self.query_rows: list[tuple] = []

        self.config = load_config()
        self.recent: list[str] = [
            p for p in self.config.get("recent_dbs", []) if isinstance(p, str)
        ][:MAX_RECENT]
        self.history: list[str] = [
            h for h in self.config.get("sql_history", []) if isinstance(h, str)
        ][:MAX_HISTORY]

        root.title("SQLite DB ビューア（読み取り専用）")
        root.geometry(self.config.get("geometry") or "1180x720")
        root.minsize(900, 560)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._build_topbar()
        self._build_body()
        self._build_statusbar()
        self._refresh_history_list()
        self._set_status("DB ファイルを開くか、「サンプルDB作成」を押してください。")

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_topbar(self):
        tk, ttk = self.tk, self.ttk
        bar = ttk.Frame(self.root, padding=(8, 8, 8, 4))
        bar.pack(fill="x")

        ttk.Label(bar, text="DBパス:").pack(side="left")
        self.path_var = tk.StringVar()
        self.path_combo = ttk.Combobox(
            bar, textvariable=self.path_var, values=self.recent, width=52)
        self.path_combo.pack(side="left", fill="x", expand=True, padx=4)
        self.path_combo.bind("<Return>", lambda _e: self.open_from_entry())
        self.path_combo.bind("<<ComboboxSelected>>",
                             lambda _e: self.open_from_entry())

        ttk.Button(bar, text="ファイルを開く…",
                   command=self.open_dialog).pack(side="left", padx=2)
        ttk.Button(bar, text="開く",
                   command=self.open_from_entry).pack(side="left", padx=2)
        ttk.Button(bar, text="サンプルDB作成",
                   command=self.create_sample).pack(side="left", padx=2)
        ttk.Label(bar, text="（読み取り専用）").pack(side="left", padx=(6, 0))

    def _build_body(self):
        tk, ttk = self.tk, self.ttk
        paned = ttk.PanedWindow(self.root, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=4)

        # --- 左: テーブル／ビュー一覧 ---
        left = ttk.Frame(paned, padding=(0, 0, 4, 0))
        ttk.Label(left, text="テーブル／ビュー").pack(anchor="w")
        self.object_filter_var = tk.StringVar()
        filt = ttk.Entry(left, textvariable=self.object_filter_var)
        filt.pack(fill="x", pady=(2, 4))
        self.object_filter_var.trace_add(
            "write", lambda *_a: self._refresh_object_list())

        obj_frame = ttk.Frame(left)
        obj_frame.pack(fill="both", expand=True)
        self.object_tree = ttk.Treeview(
            obj_frame, columns=("name", "count"), show="headings",
            selectmode="browse")
        self.object_tree.heading("name", text="名前")
        self.object_tree.heading("count", text="行数")
        self.object_tree.column("name", width=190, anchor="w")
        self.object_tree.column("count", width=70, anchor="e")
        self.object_tree.tag_configure("view", foreground="#1565c0")
        yscroll = ttk.Scrollbar(obj_frame, orient="vertical",
                                command=self.object_tree.yview)
        self.object_tree.configure(yscrollcommand=yscroll.set)
        self.object_tree.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        self.object_tree.bind("<<TreeviewSelect>>", self._on_object_selected)
        paned.add(left, weight=1)

        # --- 右: タブ ---
        self.notebook = ttk.Notebook(paned)
        paned.add(self.notebook, weight=4)
        self._build_data_tab()
        self._build_schema_tab()
        self._build_sql_tab()
        self._build_info_tab()
        self._build_console_tab()

    def _make_grid(self, parent):
        """横・縦スクロール付き Treeview を作って返す。"""
        ttk = self.ttk
        frame = ttk.Frame(parent)
        tree = ttk.Treeview(frame, show="headings", selectmode="extended")
        yscroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        xscroll = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        return frame, tree

    def _fill_grid(self, tree, columns, rows, on_heading=None,
                   sort_column=None, sort_desc=False):
        tree.delete(*tree.get_children())
        # 同名列（SELECT 1, 1 等）でも壊れないよう列IDは連番にする。
        col_ids = [f"c{i}" for i in range(len(columns))]
        tree.configure(columns=col_ids)
        for col_id, col in zip(col_ids, columns):
            label = col
            if col == sort_column:
                label += " ▼" if sort_desc else " ▲"
            if on_heading is not None:
                tree.heading(col_id, text=label,
                             command=lambda c=col: on_heading(c))
            else:
                tree.heading(col_id, text=label)
            tree.column(col_id, width=150, minwidth=60, anchor="w",
                        stretch=False)
        for i, row in enumerate(rows):
            tree.insert("", "end", iid=str(i), values=[
                viewer_db.format_value(v, max_len=200) for v in row])

    def _build_data_tab(self):
        tk, ttk = self.tk, self.ttk
        tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(tab, text="データ")

        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(0, 4))
        ttk.Label(bar, text="検索（テキスト列）:").pack(side="left")
        self.search_var = tk.StringVar()
        search = ttk.Entry(bar, textvariable=self.search_var, width=26)
        search.pack(side="left", padx=2)
        search.bind("<Return>", lambda _e: self.apply_search())
        ttk.Button(bar, text="検索", command=self.apply_search).pack(
            side="left", padx=2)
        ttk.Button(bar, text="クリア", command=self.clear_search).pack(
            side="left", padx=2)

        self.prev_button = ttk.Button(bar, text="◀ 前へ",
                                      command=lambda: self.change_page(-1))
        self.prev_button.pack(side="left", padx=(12, 2))
        self.page_var = tk.StringVar(value="—")
        ttk.Label(bar, textvariable=self.page_var).pack(side="left")
        self.next_button = ttk.Button(bar, text="次へ ▶",
                                      command=lambda: self.change_page(1))
        self.next_button.pack(side="left", padx=2)

        ttk.Button(bar, text="選択行をTSVコピー",
                   command=self.copy_selected_tsv).pack(side="right", padx=2)
        ttk.Button(bar, text="CSV出力",
                   command=self.export_table_csv).pack(side="right", padx=2)

        frame, self.data_tree = self._make_grid(tab)
        frame.pack(fill="both", expand=True)
        self.data_tree.bind("<Double-1>", self._on_data_double_click)
        ttk.Label(
            tab,
            text="列見出しクリックで並び替え／ダブルクリックでセル詳細／"
                 "(NULL) は NULL、<BLOB n bytes> はバイナリデータ",
            foreground="#666666").pack(anchor="w", pady=(4, 0))

    def _build_schema_tab(self):
        ttk = self.ttk
        tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(tab, text="スキーマ")

        ttk.Label(tab, text="列").pack(anchor="w")
        frame, self.schema_columns_tree = self._make_grid(tab)
        frame.pack(fill="both", expand=True)
        self._fill_grid(
            self.schema_columns_tree,
            ["列名", "型", "NOT NULL", "PK", "デフォルト"], [])

        ttk.Label(tab, text="インデックス").pack(anchor="w", pady=(8, 0))
        frame, self.schema_indexes_tree = self._make_grid(tab)
        frame.pack(fill="both", expand=True)
        self._fill_grid(
            self.schema_indexes_tree,
            ["インデックス名", "UNIQUE", "対象列", "由来"], [])

        ttk.Label(tab, text="外部キー").pack(anchor="w", pady=(8, 0))
        frame, self.schema_fk_tree = self._make_grid(tab)
        frame.pack(fill="both", expand=True)
        self._fill_grid(
            self.schema_fk_tree,
            ["列", "参照先テーブル", "参照先列", "ON UPDATE", "ON DELETE"], [])

    def _build_sql_tab(self):
        tk, ttk = self.tk, self.ttk
        tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(tab, text="SQL")
        ttk.Button(tab, text="コピー", command=self.copy_sql).pack(
            anchor="e", pady=(0, 4))
        frame = ttk.Frame(tab)
        frame.pack(fill="both", expand=True)
        self.sql_text = tk.Text(frame, wrap="none", font=("Consolas", 10))
        yscroll = ttk.Scrollbar(frame, orient="vertical",
                                command=self.sql_text.yview)
        xscroll = ttk.Scrollbar(frame, orient="horizontal",
                                command=self.sql_text.xview)
        self.sql_text.configure(yscrollcommand=yscroll.set,
                                xscrollcommand=xscroll.set, state="disabled")
        self.sql_text.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

    def _build_info_tab(self):
        ttk = self.ttk
        tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(tab, text="DB情報")
        frame, self.info_tree = self._make_grid(tab)
        frame.pack(fill="both", expand=True)
        self._fill_grid(self.info_tree, ["項目", "値"], [])
        self.info_tree.column("c0", width=220)
        self.info_tree.column("c1", width=520)

        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(6, 0))
        ttk.Button(bar, text="整合性チェック（integrity_check）",
                   command=self.run_integrity_check).pack(side="left")
        self.integrity_var = self.tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.integrity_var).pack(
            side="left", padx=8)

    def _build_console_tab(self):
        tk, ttk = self.tk, self.ttk
        tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(tab, text="SQLコンソール")

        top = ttk.PanedWindow(tab, orient="horizontal")
        top.pack(fill="x")

        editor_frame = ttk.Frame(top)
        ttk.Label(
            editor_frame,
            text="SELECT / WITH … SELECT / 読み取り専用 PRAGMA のみ"
                 "（Ctrl+Enter で実行）").pack(anchor="w")
        self.console_text = tk.Text(editor_frame, height=6, wrap="none",
                                    font=("Consolas", 10))
        self.console_text.pack(fill="both", expand=True)
        self.console_text.insert(
            "1.0", "SELECT * FROM employees ORDER BY id;")
        self.console_text.bind("<Control-Return>",
                               lambda _e: self.run_console_query())
        top.add(editor_frame, weight=3)

        history_frame = ttk.Frame(top, padding=(6, 0, 0, 0))
        ttk.Label(history_frame, text="履歴（クリックで呼び出し）").pack(anchor="w")
        self.history_list = tk.Listbox(history_frame, height=6, width=34)
        self.history_list.pack(fill="both", expand=True)
        self.history_list.bind("<<ListboxSelect>>", self._on_history_selected)
        top.add(history_frame, weight=1)

        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=4)
        ttk.Button(bar, text="実行（Ctrl+Enter）",
                   command=self.run_console_query).pack(side="left", padx=2)
        ttk.Label(bar, text="最大行数:").pack(side="left", padx=(10, 2))
        self.limit_var = tk.StringVar(value=str(viewer_db.DEFAULT_QUERY_LIMIT))
        ttk.Combobox(bar, textvariable=self.limit_var, state="readonly",
                     values=("100", "500", "1000", "5000"),
                     width=7).pack(side="left")
        ttk.Button(bar, text="結果をCSV出力",
                   command=self.export_query_csv).pack(side="right", padx=2)
        self.console_status_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.console_status_var).pack(
            side="left", padx=10)

        frame, self.console_tree = self._make_grid(tab)
        frame.pack(fill="both", expand=True)
        self.console_tree.bind("<Double-1>", self._on_console_double_click)

    def _build_statusbar(self):
        self.status_var = self.tk.StringVar()
        self.ttk.Label(self.root, textvariable=self.status_var, anchor="w",
                       padding=(8, 4)).pack(fill="x")

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)

    def _show_error(self, exc: Exception) -> None:
        self.messagebox.showerror("エラー", str(exc), parent=self.root)
        self._set_status(f"エラー: {exc}")

    # ------------------------------------------------------------------
    # DB を開く
    # ------------------------------------------------------------------
    def open_dialog(self):
        path = self.filedialog.askopenfilename(
            parent=self.root,
            title="SQLite DB ファイルを開く",
            filetypes=[("SQLite DB", "*.db *.sqlite *.sqlite3 *.db3"),
                       ("すべてのファイル", "*.*")])
        if path:
            self.path_var.set(path)
            self.open_db(path)

    def open_from_entry(self):
        path = self.path_var.get().strip()
        if not path:
            self.messagebox.showinfo(
                "DBを開く", "DB ファイルのパスを入力してください。",
                parent=self.root)
            return
        self.open_db(path)

    def create_sample(self):
        if SAMPLE_DB_PATH.exists():
            if not self.messagebox.askyesno(
                    "サンプルDB作成",
                    f"既存のサンプルDBを作り直しますか？\n{SAMPLE_DB_PATH}",
                    parent=self.root):
                return
        try:
            path = viewer_db.create_sample_db(SAMPLE_DB_PATH)
        except Exception as exc:
            log_error(exc)
            self._show_error(exc)
            return
        self.path_var.set(str(path))
        self.open_db(str(path))

    def open_db(self, path) -> bool:
        try:
            conn = viewer_db.open_ro(path)
            objects = viewer_db.list_objects(conn)
        except Exception as exc:
            self._show_error(exc)
            return False
        if self.conn is not None:
            self.conn.close()
        self.conn = conn
        self.db_path = Path(path).expanduser().resolve()
        self.objects = objects
        self.current_table = None
        self.page = 1
        self.sort_column = None
        self.sort_desc = False
        self.search_var.set("")
        self.path_var.set(str(self.db_path))

        # 最近使った DB を config.json に保存
        self.recent = [str(self.db_path)] + [
            p for p in self.recent if p != str(self.db_path)]
        self.recent = self.recent[:MAX_RECENT]
        self.path_combo.configure(values=self.recent)
        self._persist_config()

        self._refresh_object_list()
        self._refresh_info()
        tables = sum(1 for o in objects if o["type"] == "table")
        views = sum(1 for o in objects if o["type"] == "view")
        self._set_status(
            f"開きました（読み取り専用）: {self.db_path} ／ "
            f"テーブル {tables}・ビュー {views}")
        if objects:
            first = self.object_tree.get_children()
            if first:
                self.object_tree.selection_set(first[0])
                self.object_tree.focus(first[0])
        return True

    def _persist_config(self):
        self.config.update({
            "geometry": self.root.geometry(),
            "recent_dbs": self.recent,
            "sql_history": self.history[:MAX_HISTORY],
        })
        save_config(self.config)

    # ------------------------------------------------------------------
    # 左ペイン / オブジェクト選択
    # ------------------------------------------------------------------
    def _refresh_object_list(self):
        keyword = self.object_filter_var.get().strip().lower()
        selected = self.current_table
        self.object_tree.delete(*self.object_tree.get_children())
        for obj in self.objects:
            if keyword and keyword not in obj["name"].lower():
                continue
            prefix = "表 " if obj["type"] == "table" else "ビュー "
            count = "—" if obj["row_count"] is None else f"{obj['row_count']:,}"
            self.object_tree.insert(
                "", "end", iid=obj["name"],
                values=(prefix + obj["name"], count),
                tags=("view",) if obj["type"] == "view" else ())
        if selected and self.object_tree.exists(selected):
            self.object_tree.selection_set(selected)

    def _on_object_selected(self, _event=None):
        sel = self.object_tree.selection()
        if not sel or self.conn is None:
            return
        name = sel[0]
        if name == self.current_table:
            return
        self.current_table = name
        self.page = 1
        self.sort_column = None
        self.sort_desc = False
        self.search_var.set("")
        self.refresh_data()
        self.refresh_schema()
        self.refresh_sql()

    def _require_db(self) -> bool:
        if self.conn is None:
            self.messagebox.showinfo(
                "DB未オープン", "先に DB ファイルを開いてください。",
                parent=self.root)
            return False
        return True

    # ------------------------------------------------------------------
    # データタブ
    # ------------------------------------------------------------------
    def refresh_data(self):
        if self.conn is None or self.current_table is None:
            return
        try:
            result = viewer_db.fetch_page(
                self.conn, self.current_table, page=self.page,
                page_size=PAGE_SIZE, sort_column=self.sort_column,
                sort_desc=self.sort_desc, search=self.search_var.get())
        except Exception as exc:
            self._show_error(exc)
            return
        self.page = result["page"]
        self.total_pages = result["total_pages"]
        self.current_columns = result["columns"]
        self.current_rows = result["rows"]
        self._fill_grid(self.data_tree, self.current_columns,
                        self.current_rows, on_heading=self.on_sort,
                        sort_column=self.sort_column,
                        sort_desc=self.sort_desc)
        start = (self.page - 1) * PAGE_SIZE + 1 if result["total"] else 0
        end = start + len(self.current_rows) - 1 if self.current_rows else 0
        self.page_var.set(
            f"{self.page} / {self.total_pages} ページ"
            f"（{start:,}–{end:,} / 全 {result['total']:,} 件）")
        self.prev_button.configure(
            state="normal" if self.page > 1 else "disabled")
        self.next_button.configure(
            state="normal" if self.page < self.total_pages else "disabled")
        self._set_status(
            f"{self.current_table}: 全 {result['total']:,} 件"
            + (f"（検索: {self.search_var.get().strip()}）"
               if self.search_var.get().strip() else ""))

    def change_page(self, delta: int):
        new_page = min(max(1, self.page + delta), self.total_pages)
        if new_page != self.page:
            self.page = new_page
            self.refresh_data()

    def on_sort(self, column: str):
        if self.sort_column == column:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_column, self.sort_desc = column, False
        self.page = 1
        self.refresh_data()

    def apply_search(self):
        self.page = 1
        self.refresh_data()

    def clear_search(self):
        self.search_var.set("")
        self.page = 1
        self.refresh_data()

    def _selected_rows(self, tree, rows) -> list[tuple]:
        return [rows[int(iid)] for iid in tree.selection()
                if iid.isdigit() and int(iid) < len(rows)]

    def copy_selected_tsv(self):
        rows = self._selected_rows(self.data_tree, self.current_rows)
        if not rows:
            self.messagebox.showinfo(
                "TSVコピー", "コピーする行を選択してください。", parent=self.root)
            return
        lines = []
        for row in rows:
            cells = []
            for v in row:
                if v is None:
                    cells.append("")
                elif isinstance(v, (bytes, bytearray, memoryview)):
                    cells.append(f"<BLOB {len(v)} bytes>")
                else:
                    cells.append(str(v).replace("\t", " ")
                                       .replace("\r", " ").replace("\n", " "))
            lines.append("\t".join(cells))
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(lines))
        self._set_status(f"{len(rows)} 行を TSV でクリップボードにコピーしました。")

    def export_table_csv(self):
        if not self._require_db() or self.current_table is None:
            return
        path = self.filedialog.asksaveasfilename(
            parent=self.root, title="CSV 出力",
            defaultextension=".csv",
            initialfile=f"{self.current_table}.csv",
            filetypes=[("CSV", "*.csv"), ("すべてのファイル", "*.*")])
        if not path:
            return
        try:
            count = viewer_db.export_table_csv(
                self.conn, self.current_table, path,
                search=self.search_var.get())
        except Exception as exc:
            self._show_error(exc)
            return
        self._set_status(f"CSV 出力しました: {path}（{count:,} 件）")

    def _on_data_double_click(self, _event=None):
        rows = self._selected_rows(self.data_tree, self.current_rows)
        if rows:
            self._show_detail(self.current_columns, rows[0],
                              f"{self.current_table} の行詳細")

    def _show_detail(self, columns, row, title):
        tk, ttk = self.tk, self.ttk
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry("640x480")
        win.transient(self.root)
        text = tk.Text(win, wrap="word", font=("", 10))
        yscroll = ttk.Scrollbar(win, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=yscroll.set)
        text.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        for col, value in zip(columns, row):
            if value is None:
                shown = "(NULL)"
            elif isinstance(value, (bytes, bytearray, memoryview)):
                shown = f"<BLOB {len(value)} bytes>\n{bytes(value).hex()}"
            else:
                shown = str(value)
            text.insert("end", f"【{col}】\n{shown}\n\n")
        text.configure(state="disabled")
        ttk.Button(win, text="閉じる", command=win.destroy).pack(pady=6)

    # ------------------------------------------------------------------
    # スキーマ / SQL / DB情報タブ
    # ------------------------------------------------------------------
    def refresh_schema(self):
        if self.conn is None or self.current_table is None:
            return
        try:
            info = viewer_db.schema_info(self.conn, self.current_table)
        except Exception as exc:
            self._show_error(exc)
            return
        self._fill_grid(
            self.schema_columns_tree,
            ["列名", "型", "NOT NULL", "PK", "デフォルト"],
            [(c["name"], c["type"] or "—",
              "YES" if c["notnull"] else "",
              f"PK({c['pk']})" if c["pk"] else "",
              c["default"]) for c in info["columns"]])
        self._fill_grid(
            self.schema_indexes_tree,
            ["インデックス名", "UNIQUE", "対象列", "由来"],
            [(i["name"], "YES" if i["unique"] else "",
              ", ".join(str(c) for c in i["columns"]), i["origin"])
             for i in info["indexes"]])
        self._fill_grid(
            self.schema_fk_tree,
            ["列", "参照先テーブル", "参照先列", "ON UPDATE", "ON DELETE"],
            [(fk["from"], fk["table"], fk["to"] or "—",
              fk["on_update"], fk["on_delete"])
             for fk in info["foreign_keys"]])

    def refresh_sql(self):
        if self.conn is None or self.current_table is None:
            return
        try:
            sql = viewer_db.object_sql(self.conn, self.current_table)
        except Exception as exc:
            self._show_error(exc)
            return
        self.sql_text.configure(state="normal")
        self.sql_text.delete("1.0", "end")
        self.sql_text.insert("1.0", sql)
        self.sql_text.configure(state="disabled")

    def copy_sql(self):
        sql = self.sql_text.get("1.0", "end").strip()
        if sql:
            self.root.clipboard_clear()
            self.root.clipboard_append(sql)
            self._set_status("CREATE 文をコピーしました。")

    def _refresh_info(self):
        if self.conn is None or self.db_path is None:
            return
        try:
            info = viewer_db.db_info(self.conn, self.db_path)
        except Exception as exc:
            self._show_error(exc)
            return
        rows = [
            ("パス", info["path"]),
            ("ファイルサイズ", _format_size(info["file_size"])),
            ("page_size", info["page_size"]),
            ("page_count", info["page_count"]),
            ("freelist_count", info["freelist_count"]),
            ("encoding", info["encoding"]),
            ("user_version", info["user_version"]),
            ("schema_version", info["schema_version"]),
            ("application_id", info["application_id"]),
            ("journal_mode", info["journal_mode"]),
            ("テーブル数", info["table_count"]),
            ("ビュー数", info["view_count"]),
            ("インデックス数", info["index_count"]),
            ("トリガー数", info["trigger_count"]),
        ]
        self._fill_grid(self.info_tree, ["項目", "値"], rows)
        self.info_tree.column("c0", width=220)
        self.info_tree.column("c1", width=620)
        self.integrity_var.set("")

    def run_integrity_check(self):
        if not self._require_db():
            return
        self.integrity_var.set("実行中…（大きなDBでは時間がかかります）")
        self.root.update_idletasks()
        try:
            results = viewer_db.integrity_check(self.conn)
        except Exception as exc:
            self._show_error(exc)
            self.integrity_var.set("")
            return
        if results == ["ok"]:
            self.integrity_var.set("結果: ok（問題なし）")
        else:
            self.integrity_var.set(f"結果: {len(results)} 件の問題")
            self.messagebox.showwarning(
                "整合性チェック", "\n".join(results[:50]), parent=self.root)

    # ------------------------------------------------------------------
    # SQL コンソール
    # ------------------------------------------------------------------
    def run_console_query(self):
        if not self._require_db():
            return
        sql = self.console_text.get("1.0", "end").strip()
        try:
            limit = int(self.limit_var.get())
        except ValueError:
            limit = viewer_db.DEFAULT_QUERY_LIMIT
        try:
            result = viewer_db.run_query(self.conn, sql, limit=limit)
        except ViewerError as exc:
            self.console_status_var.set("")
            self.messagebox.showerror("SQLエラー", str(exc), parent=self.root)
            return
        except Exception as exc:
            log_error(exc)
            self._show_error(exc)
            return
        self.query_columns = result["columns"]
        self.query_rows = result["rows"]
        self._fill_grid(self.console_tree, self.query_columns,
                        self.query_rows)
        note = (f"（上限 {limit} 行で打ち切り）" if result["truncated"]
                else "")
        self.console_status_var.set(f"{len(self.query_rows):,} 行{note}")

        # 履歴（新しい順・重複は先頭へ）
        self.history = [sql] + [h for h in self.history if h != sql]
        self.history = self.history[:MAX_HISTORY]
        self._refresh_history_list()
        self._persist_config()

    def _refresh_history_list(self):
        self.history_list.delete(0, "end")
        for item in self.history:
            one_line = " ".join(item.split())
            self.history_list.insert(
                "end", one_line[:80] + ("…" if len(one_line) > 80 else ""))

    def _on_history_selected(self, _event=None):
        sel = self.history_list.curselection()
        if not sel or sel[0] >= len(self.history):
            return
        self.console_text.delete("1.0", "end")
        self.console_text.insert("1.0", self.history[sel[0]])
        self.console_text.focus_set()

    def export_query_csv(self):
        if not self.query_columns:
            self.messagebox.showinfo(
                "CSV出力", "先に SQL を実行してください。", parent=self.root)
            return
        path = self.filedialog.asksaveasfilename(
            parent=self.root, title="クエリ結果を CSV 出力",
            defaultextension=".csv", initialfile="query_result.csv",
            filetypes=[("CSV", "*.csv"), ("すべてのファイル", "*.*")])
        if not path:
            return
        try:
            count = viewer_db.export_csv(
                self.query_rows, self.query_columns, path)
        except Exception as exc:
            self._show_error(exc)
            return
        self._set_status(f"CSV 出力しました: {path}（{count:,} 件）")

    def _on_console_double_click(self, _event=None):
        rows = self._selected_rows(self.console_tree, self.query_rows)
        if rows:
            self._show_detail(self.query_columns, rows[0], "クエリ結果の行詳細")

    # ------------------------------------------------------------------
    def on_close(self):
        self._persist_config()
        if self.conn is not None:
            self.conn.close()
            self.conn = None
        self.root.destroy()


def main() -> int:
    # tkinter の import や Tk() 生成も含め、起動処理全体を囲む。
    # ここが try の外だと pyw 起動時に無言で落ちて原因が分からない。
    try:
        enable_high_dpi()
        import tkinter as tk

        root = tk.Tk()
        ViewerApp(root)
    except Exception as exc:  # 起動時エラーをログとダイアログに残す
        log_error(exc)
        try:
            from tkinter import messagebox

            messagebox.showerror("起動エラー",
                                 f"起動に失敗しました。\n{exc}\n詳細: {LOG_PATH}")
        except Exception:
            pass
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
