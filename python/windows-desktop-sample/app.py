"""タスク管理デスクトップアプリ（サンプル）

Python 標準ライブラリのみ（tkinter + sqlite3）で動く Windows 向け
デスクトップアプリのサンプルです。pip install は不要です。

起動:  py app.py   /   run.bat（コンソールなし）
"""
from __future__ import annotations

import json
import sys
import traceback
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from db import PRIORITIES, STATUSES, TaskDB, default_db_path  # noqa: E402

CONFIG_PATH = BASE_DIR / "config.json"
LOG_PATH = BASE_DIR / "logs" / "app.log"


def log_error(exc: BaseException) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write("".join(traceback.format_exception(exc)) + "\n")
    except OSError:
        pass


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
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


class TaskDialog:
    """タスクの追加・編集ダイアログ。"""

    def __init__(self, parent, task=None):
        import tkinter as tk
        from tkinter import messagebox, ttk

        self.result = None
        self.win = tk.Toplevel(parent)
        self.win.title("タスクの編集" if task else "タスクの追加")
        self.win.transient(parent)
        self.win.grab_set()
        self.win.resizable(False, False)
        task = task or {}

        frame = ttk.Frame(self.win, padding=12)
        frame.grid(sticky="nsew")

        ttk.Label(frame, text="タイトル *").grid(row=0, column=0, sticky="w", pady=2)
        self.title_var = tk.StringVar(value=task.get("title", ""))
        title_entry = ttk.Entry(frame, textvariable=self.title_var, width=44)
        title_entry.grid(row=0, column=1, columnspan=3, sticky="ew", pady=2)
        title_entry.focus_set()

        ttk.Label(frame, text="詳細").grid(row=1, column=0, sticky="nw", pady=2)
        self.desc_text = tk.Text(frame, width=44, height=4)
        self.desc_text.grid(row=1, column=1, columnspan=3, sticky="ew", pady=2)
        self.desc_text.insert("1.0", task.get("description", ""))

        ttk.Label(frame, text="状態").grid(row=2, column=0, sticky="w", pady=2)
        self.status_var = tk.StringVar(value=task.get("status", "未着手"))
        ttk.Combobox(frame, textvariable=self.status_var, values=STATUSES,
                     state="readonly", width=12).grid(row=2, column=1, sticky="w", pady=2)

        ttk.Label(frame, text="優先度").grid(row=2, column=2, sticky="w", pady=2)
        self.priority_var = tk.StringVar(value=task.get("priority", "中"))
        ttk.Combobox(frame, textvariable=self.priority_var, values=PRIORITIES,
                     state="readonly", width=8).grid(row=2, column=3, sticky="w", pady=2)

        ttk.Label(frame, text="期限").grid(row=3, column=0, sticky="w", pady=2)
        self.due_var = tk.StringVar(value=task.get("due_date") or "")
        ttk.Entry(frame, textvariable=self.due_var, width=14).grid(
            row=3, column=1, sticky="w", pady=2)
        ttk.Label(frame, text="YYYY-MM-DD（空欄可）").grid(
            row=3, column=2, columnspan=2, sticky="w", pady=2)

        ttk.Label(frame, text="担当").grid(row=4, column=0, sticky="w", pady=2)
        self.assignee_var = tk.StringVar(value=task.get("assignee", ""))
        ttk.Entry(frame, textvariable=self.assignee_var, width=20).grid(
            row=4, column=1, sticky="w", pady=2)

        buttons = ttk.Frame(frame)
        buttons.grid(row=5, column=0, columnspan=4, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text="保存", command=self._on_save).pack(side="right", padx=4)
        ttk.Button(buttons, text="キャンセル", command=self.win.destroy).pack(side="right")

        self.win.bind("<Return>", lambda _e: self._on_save())
        self.win.bind("<Escape>", lambda _e: self.win.destroy())
        self._messagebox = messagebox

    def _on_save(self):
        title = self.title_var.get().strip()
        if not title:
            self._messagebox.showwarning("入力エラー", "タイトルを入力してください",
                                         parent=self.win)
            return
        due = self.due_var.get().strip()
        if due:
            try:
                date.fromisoformat(due)
            except ValueError:
                self._messagebox.showwarning(
                    "入力エラー", "期限は YYYY-MM-DD 形式で入力してください",
                    parent=self.win)
                return
        self.result = {
            "title": title,
            "description": self.desc_text.get("1.0", "end").strip(),
            "status": self.status_var.get(),
            "priority": self.priority_var.get(),
            "due_date": due or None,
            "assignee": self.assignee_var.get().strip(),
        }
        self.win.destroy()


class TaskApp:
    COLUMNS = (
        ("status", "状態", 80),
        ("priority", "優先度", 64),
        ("due_date", "期限", 96),
        ("title", "タイトル", 320),
        ("assignee", "担当", 110),
        ("updated_at", "更新日時", 140),
    )

    def __init__(self, root):
        import tkinter as tk
        from tkinter import messagebox, ttk

        self.tk = tk
        self.ttk = ttk
        self.messagebox = messagebox
        self.root = root
        self.db = TaskDB(default_db_path(BASE_DIR))
        self.sort_by = "due_date"
        self.sort_desc = False

        root.title("タスク管理（デスクトップサンプル）")
        cfg = load_config()
        geometry = cfg.get("geometry") or "920x560"
        root.geometry(geometry)
        root.minsize(720, 420)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._build_toolbar()
        self._build_table()
        self._build_statusbar()
        self.refresh()

    # -- UI construction ----------------------------------------------
    def _build_toolbar(self):
        tk, ttk = self.tk, self.ttk
        bar = ttk.Frame(self.root, padding=(8, 8, 8, 4))
        bar.pack(fill="x")

        ttk.Button(bar, text="＋ 追加", command=self.add_task).pack(side="left", padx=2)
        ttk.Button(bar, text="編集", command=self.edit_task).pack(side="left", padx=2)
        ttk.Button(bar, text="削除", command=self.delete_task).pack(side="left", padx=2)
        ttk.Button(bar, text="完了／未完了", command=self.toggle_task).pack(side="left", padx=2)

        ttk.Label(bar, text="  検索:").pack(side="left")
        self.search_var = tk.StringVar()
        search = ttk.Entry(bar, textvariable=self.search_var, width=22)
        search.pack(side="left", padx=2)
        search.bind("<Return>", lambda _e: self.refresh())
        self.search_var.trace_add("write", lambda *_a: self.refresh())

        ttk.Label(bar, text="状態:").pack(side="left")
        self.status_filter = tk.StringVar(value="すべて")
        cb = ttk.Combobox(bar, textvariable=self.status_filter, state="readonly",
                          values=("すべて",) + STATUSES, width=9)
        cb.pack(side="left", padx=2)
        cb.bind("<<ComboboxSelected>>", lambda _e: self.refresh())

        ttk.Label(bar, text="優先度:").pack(side="left")
        self.priority_filter = tk.StringVar(value="すべて")
        cb2 = ttk.Combobox(bar, textvariable=self.priority_filter, state="readonly",
                           values=("すべて",) + PRIORITIES, width=7)
        cb2.pack(side="left", padx=2)
        cb2.bind("<<ComboboxSelected>>", lambda _e: self.refresh())

        ttk.Button(bar, text="再読み込み", command=self.refresh).pack(side="right", padx=2)

    def _build_table(self):
        tk, ttk = self.tk, self.ttk
        frame = ttk.Frame(self.root, padding=(8, 4, 8, 4))
        frame.pack(fill="both", expand=True)

        columns = [c[0] for c in self.COLUMNS]
        self.tree = ttk.Treeview(frame, columns=columns, show="headings",
                                 selectmode="browse")
        for key, label, width in self.COLUMNS:
            self.tree.heading(key, text=label,
                              command=lambda k=key: self.on_sort(k))
            self.tree.column(key, width=width, anchor="w" if key == "title" else "center")
        self.tree.tag_configure("overdue", foreground="#c62828")
        self.tree.tag_configure("done", foreground="#9e9e9e")
        self.tree.tag_configure("high", font=("", 10, "bold"))

        yscroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=yscroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")

        self.tree.bind("<Double-1>", lambda _e: self.edit_task())
        self.tree.bind("<Delete>", lambda _e: self.delete_task())
        self.tree.bind("<space>", lambda _e: self.toggle_task())

    def _build_statusbar(self):
        ttk = self.ttk
        self.status_var = self.tk.StringVar()
        ttk.Label(self.root, textvariable=self.status_var, anchor="w",
                  padding=(8, 4)).pack(fill="x")

    # -- Data ----------------------------------------------------------
    def refresh(self):
        status = self.status_filter.get()
        priority = self.priority_filter.get()
        tasks = self.db.list_tasks(
            search=self.search_var.get().strip(),
            status=None if status == "すべて" else status,
            priority=None if priority == "すべて" else priority,
            sort_by=self.sort_by,
            descending=self.sort_desc,
        )
        selected = self.selected_id()
        self.tree.delete(*self.tree.get_children())
        today = date.today().isoformat()
        for t in tasks:
            tags = []
            if t["status"] == "完了":
                tags.append("done")
            elif t["due_date"] and t["due_date"] < today:
                tags.append("overdue")
            if t["priority"] == "高" and t["status"] != "完了":
                tags.append("high")
            self.tree.insert("", "end", iid=str(t["id"]), tags=tags, values=(
                t["status"], t["priority"], t["due_date"] or "—",
                t["title"], t["assignee"], t["updated_at"],
            ))
        if selected is not None and self.tree.exists(str(selected)):
            self.tree.selection_set(str(selected))
        c = self.db.counts()
        self.status_var.set(
            f"合計 {c['合計']} 件 ／ 未着手 {c['未着手']} ・ 進行中 {c['進行中']} ・ "
            f"完了 {c['完了']} ／ 期限切れ {c['期限切れ']} 件"
            f"（表示中 {len(tasks)} 件）  DB: {self.db.db_path}"
        )

    def selected_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    # -- Actions -------------------------------------------------------
    def add_task(self):
        dialog = TaskDialog(self.root)
        self.root.wait_window(dialog.win)
        if dialog.result:
            self.db.add_task(**dialog.result)
            self.refresh()

    def edit_task(self):
        task_id = self.selected_id()
        if task_id is None:
            self.messagebox.showinfo("編集", "編集するタスクを選択してください")
            return
        dialog = TaskDialog(self.root, self.db.get_task(task_id))
        self.root.wait_window(dialog.win)
        if dialog.result:
            self.db.update_task(task_id, **dialog.result)
            self.refresh()

    def delete_task(self):
        task_id = self.selected_id()
        if task_id is None:
            self.messagebox.showinfo("削除", "削除するタスクを選択してください")
            return
        task = self.db.get_task(task_id)
        if self.messagebox.askyesno("削除の確認",
                                    f"「{task['title']}」を削除しますか？"):
            self.db.delete_task(task_id)
            self.refresh()

    def toggle_task(self):
        task_id = self.selected_id()
        if task_id is None:
            return
        self.db.toggle_complete(task_id)
        self.refresh()

    def on_sort(self, key):
        if self.sort_by == key:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_by, self.sort_desc = key, False
        self.refresh()

    def on_close(self):
        save_config({"geometry": self.root.geometry()})
        self.db.close()
        self.root.destroy()


def main() -> int:
    enable_high_dpi()
    import tkinter as tk

    root = tk.Tk()
    try:
        TaskApp(root)
    except Exception as exc:  # 起動時エラーをログとダイアログに残す
        log_error(exc)
        from tkinter import messagebox

        messagebox.showerror("起動エラー",
                             f"起動に失敗しました。\n{exc}\n詳細: {LOG_PATH}")
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
