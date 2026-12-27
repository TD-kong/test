"use strict";
/* DBファイルビューア フロントエンド (バニラJS / XSS対策として全表示をエスケープ) */

const state = {
  db: null,            // 現在開いているDBのサーバ上パス
  dbName: null,
  tables: [], views: [],
  table: null,         // 選択中テーブル/ビュー
  page: 1, pageSize: 50, totalPages: 1, total: 0,
  sort: "", dir: "asc", q: "", filters: {},
  lastSql: "", config: { max_upload_mb: 200, max_row_limit: 5000 },
};

const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { t.hidden = true; }, 3200);
}

async function apiJson(url, options) {
  const res = await fetch(url, options);
  let data = null;
  try { data = await res.json(); } catch (e) { /* JSONでない場合 */ }
  if (!res.ok) {
    throw new Error((data && data.error) || ("エラーが発生しました (HTTP " + res.status + ")"));
  }
  return data;
}

function formatBytes(n) {
  if (n == null) return "-";
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
  return (n / 1024 / 1024 / 1024).toFixed(2) + " GB";
}

/* ---------- 最近開いたDB (パスのみ localStorage) ---------- */
const RECENT_KEY = "sqlite-viewer-recent";
const HISTORY_KEY = "sqlite-viewer-sql-history";

function loadRecent() {
  try { return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]"); }
  catch (e) { return []; }
}
function saveRecent(path) {
  const list = loadRecent().filter((p) => p !== path);
  list.unshift(path);
  localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, 10)));
  renderRecent();
}
function renderRecent() {
  const sel = $("recent-select");
  sel.innerHTML = '<option value="">最近開いたDB…</option>' +
    loadRecent().map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
}

/* ---------- DBを開く ---------- */
async function openDbByPath(path) {
  if (!path) { toast("パスを入力してください。"); return; }
  try {
    const data = await apiJson("/api/open", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    onDbOpened(data);
  } catch (e) { toast(e.message); }
}

async function openSample() {
  try {
    const data = await apiJson("/api/open-sample", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
    });
    onDbOpened(data);
  } catch (e) { toast(e.message); }
}

async function uploadFile(file) {
  if (!file) return;
  const maxBytes = state.config.max_upload_mb * 1024 * 1024;
  if (file.size > maxBytes) {
    toast(`ファイルサイズが上限（${state.config.max_upload_mb}MB）を超えています。大きなDBはパス指定で開いてください。`);
    return;
  }
  toast("アップロード中: " + file.name);
  try {
    // raw body 送信 + ファイル名ヘッダ (multipart より単純で確実)
    const data = await apiJson("/api/upload", {
      method: "POST",
      headers: { "X-Filename": encodeURIComponent(file.name) },
      body: file,
    });
    onDbOpened(data);
    toast("アップロードして開きました: " + data.name);
  } catch (e) { toast(e.message); }
}

function onDbOpened(data) {
  state.db = data.db;
  state.dbName = data.name;
  state.tables = data.tables || [];
  state.views = data.views || [];
  state.table = null;
  saveRecent(data.db);
  $("current-db").textContent =
    `開いているDB: ${data.name}  (${data.db})  サイズ: ${formatBytes(data.info.file_size)}` +
    `  テーブル: ${data.info.table_count} / ビュー: ${data.info.view_count}`;
  renderTableList();
  renderDbInfo(data.info);
  loadObjects();
  $("data-title").textContent = "テーブル未選択";
  $("data-grid").innerHTML = '<p class="muted">左の一覧からテーブルを選んでください。</p>';
  // 最初のテーブルを自動選択
  if (state.tables.length) selectTable(state.tables[0].name);
}

/* ---------- テーブル一覧 ---------- */
function renderTableList() {
  const kw = $("table-search").value.trim().toLowerCase();
  const section = (title, items) => {
    const filtered = items.filter((t) => t.name.toLowerCase().includes(kw));
    if (!filtered.length) return "";
    return `<h3>${esc(title)} (${filtered.length})</h3>` + filtered.map((t) =>
      `<button type="button" class="table-item${t.name === state.table ? " active" : ""}"
         data-table="${esc(t.name)}">
         <span>${esc(t.name)}</span>
         <span class="count">${t.row_count == null ? "?" : t.row_count.toLocaleString()} 件</span>
       </button>`).join("");
  };
  const html = section("テーブル", state.tables) + section("ビュー", state.views);
  $("table-list").innerHTML = html || '<p class="muted">該当するテーブルがありません。</p>';
  document.querySelectorAll(".table-item").forEach((el) => {
    el.addEventListener("click", () => selectTable(el.dataset.table));
  });
}

/* ---------- グリッド描画 (データ / SQL結果 共通) ---------- */
function cellHtml(cell) {
  if (cell.type === "null") return '<td class="null" data-full="NULL">NULL</td>';
  if (cell.type === "blob") {
    const label = `BLOB ${formatBytes(cell.size)}`;
    return `<td data-full="${esc(label + "\nhex: " + cell.hex + (cell.size > 32 ? " …" : ""))}">` +
      `<span class="blob-chip">${esc(label)}</span> <span class="muted">${esc(cell.hex.slice(0, 23))}…</span></td>`;
  }
  const v = String(cell.value);
  const cls = (cell.type === "integer" || cell.type === "real") ? ' class="num"' : "";
  const suffix = cell.truncated ? ` …（全${cell.length.toLocaleString()}文字）` : "";
  return `<td${cls} data-full="${esc(v)}" title="${esc(v.slice(0, 200))}">${esc(v)}${esc(suffix)}</td>`;
}

function cellText(cell) {
  if (cell.type === "null") return "";
  if (cell.type === "blob") return `<BLOB ${cell.size} bytes>`;
  return String(cell.value);
}

function renderGrid(container, columns, rows, opts) {
  opts = opts || {};
  if (!columns.length) {
    container.innerHTML = '<p class="muted">結果がありません。</p>';
    return;
  }
  const sortMark = (col) => state.sort === col ? (state.dir === "asc" ? " ▲" : " ▼") : "";
  let html = '<table class="grid"><thead><tr><th title="行コピー"></th>';
  html += columns.map((c) =>
    `<th data-col="${esc(c)}">${esc(c)}${opts.sortable ? esc(sortMark(c)) : ""}</th>`).join("");
  html += "</tr>";
  if (opts.filterable) {
    html += '<tr class="filter-row"><th></th>' + columns.map((c) =>
      `<th><input type="text" data-filter="${esc(c)}" placeholder="絞り込み"
         value="${esc(state.filters[c] || "")}"></th>`).join("") + "</tr>";
  }
  html += "</thead><tbody>";
  rows.forEach((row) => {
    html += '<tr><td><button type="button" class="row-copy" title="この行をTSVでコピー">⧉</button></td>';
    html += row.map(cellHtml).join("");
    html += "</tr>";
  });
  html += "</tbody></table>";
  if (!rows.length) html += '<p class="muted">該当する行がありません。</p>';
  container.innerHTML = html;

  // 行コピー (TSV)
  container.querySelectorAll("tbody tr").forEach((tr, i) => {
    const btn = tr.querySelector(".row-copy");
    if (btn) btn.addEventListener("click", () => {
      copyText(rows[i].map(cellText).join("\t"));
      toast("行をTSVでコピーしました。");
    });
    tr.querySelectorAll("td[data-full]").forEach((td, j) => {
      td.addEventListener("dblclick", () => {
        showModal(columns[j] || "セル", td.dataset.full);
      });
    });
  });
  if (opts.sortable) {
    container.querySelectorAll("thead tr:first-child th[data-col]").forEach((th) => {
      th.addEventListener("click", () => {
        const col = th.dataset.col;
        if (state.sort === col) state.dir = state.dir === "asc" ? "desc" : "asc";
        else { state.sort = col; state.dir = "asc"; }
        state.page = 1;
        loadRows();
      });
    });
  }
  if (opts.filterable) {
    container.querySelectorAll("input[data-filter]").forEach((input) => {
      input.addEventListener("keydown", (e) => {
        if (e.key !== "Enter") return;
        const col = input.dataset.filter;
        if (input.value) state.filters[col] = input.value;
        else delete state.filters[col];
        state.page = 1;
        loadRows();
      });
    });
  }
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
}

function showModal(title, body) {
  $("modal-title").textContent = title;
  $("modal-body").textContent = body;
  $("modal").hidden = false;
  $("btn-modal-copy").onclick = () => { copyText(body); toast("コピーしました。"); };
}

/* ---------- データ表示 ---------- */
async function selectTable(name) {
  state.table = name;
  state.page = 1; state.sort = ""; state.dir = "asc";
  state.q = ""; state.filters = {};
  $("global-search").value = "";
  renderTableList();
  $("data-title").textContent = name;
  await Promise.all([loadRows(), loadSchema()]);
}

async function loadRows() {
  if (!state.db || !state.table) return;
  const params = new URLSearchParams({
    db: state.db, table: state.table, page: state.page,
    page_size: state.pageSize, sort: state.sort, dir: state.dir, q: state.q,
    filters: JSON.stringify(state.filters),
  });
  try {
    const data = await apiJson("/api/rows?" + params);
    state.total = data.total;
    state.totalPages = data.total_pages;
    renderGrid($("data-grid"), data.columns, data.rows,
               { sortable: true, filterable: true });
    $("page-info").textContent =
      `${data.page} / ${data.total_pages} ページ（全 ${data.total.toLocaleString()} 件）`;
    $("btn-prev").disabled = data.page <= 1;
    $("btn-next").disabled = data.page >= data.total_pages;
  } catch (e) { toast(e.message); }
}

async function loadSchema() {
  if (!state.db || !state.table) return;
  try {
    const data = await apiJson("/api/schema?" +
      new URLSearchParams({ db: state.db, table: state.table }));
    const fkByCol = {};
    data.foreign_keys.forEach((fk) => { fkByCol[fk.from] = fk; });
    let html = `<h3>${esc(data.table)}（${data.type === "view" ? "ビュー" : "テーブル"}）</h3>`;
    html += '<table class="info"><tr><th>#</th><th>カラム名</th><th>型</th>' +
      "<th>NOT NULL</th><th>主キー</th><th>デフォルト</th><th>外部キー</th></tr>";
    data.columns.forEach((c) => {
      const fk = fkByCol[c.name];
      html += `<tr><td>${c.cid}</td><td>${esc(c.name)}</td><td>${esc(c.type || "-")}</td>` +
        `<td>${c.notnull ? "○" : ""}</td><td>${c.pk ? "PK" + (c.pk > 1 ? "(" + c.pk + ")" : "") : ""}</td>` +
        `<td>${c.default == null ? "" : esc(c.default)}</td>` +
        `<td>${fk ? esc(fk.ref_table + "." + (fk.to || "")) : ""}</td></tr>`;
    });
    html += "</table>";
    if (data.indexes.length) {
      html += "<h3>インデックス</h3><ul>" + data.indexes.map((ix) =>
        `<li>${esc(ix.name)}${ix.unique ? "（UNIQUE）" : ""}: ${esc(ix.columns.join(", "))}</li>`
      ).join("") + "</ul>";
    }
    if (data.sql) html += `<h3>CREATE文</h3><pre class="sql">${esc(data.sql)}</pre>`;
    $("schema-body").innerHTML = html;
  } catch (e) { toast(e.message); }
}

/* ---------- オブジェクトSQL / DB情報 ---------- */
async function loadObjects() {
  if (!state.db) return;
  try {
    const data = await apiJson("/api/objects?" + new URLSearchParams({ db: state.db }));
    const section = (title, items) => {
      if (!items.length) return `<h3>${esc(title)}</h3><p class="muted">ありません。</p>`;
      return `<h3>${esc(title)} (${items.length})</h3>` + items.map((o) =>
        `<p><strong>${esc(o.name)}</strong>${o.table && o.table !== o.name ? ` <span class="muted">(対象: ${esc(o.table)})</span>` : ""}</p>` +
        (o.sql ? `<pre class="sql">${esc(o.sql)}</pre>` : '<p class="muted">SQLなし（自動生成インデックス等）</p>')
      ).join("");
    };
    $("objects-body").innerHTML =
      section("テーブル", data.tables) + section("ビュー", data.views) +
      section("インデックス", data.indexes) + section("トリガー", data.triggers);
  } catch (e) { toast(e.message); }
}

function renderDbInfo(info) {
  const rows = [
    ["ファイル名", info.name], ["パス", info.path],
    ["ファイルサイズ", formatBytes(info.file_size) + ` (${info.file_size.toLocaleString()} bytes)`],
    ["page_size", info.page_size], ["page_count", info.page_count],
    ["freelist_count", info.freelist_count], ["encoding", info.encoding],
    ["user_version", info.user_version], ["application_id", info.application_id],
    ["schema_version", info.schema_version], ["journal_mode", info.journal_mode],
    ["テーブル数", info.table_count], ["ビュー数", info.view_count],
    ["インデックス数", info.index_count], ["トリガー数", info.trigger_count],
    ["SQLiteバージョン", info.sqlite_version],
  ];
  $("dbinfo-body").innerHTML = '<table class="info">' + rows.map(([k, v]) =>
    `<tr><th>${esc(k)}</th><td>${esc(v ?? "-")}</td></tr>`).join("") + "</table>";
  $("integrity-result").innerHTML = "";
}

/* ---------- SQLコンソール ---------- */
function loadHistory() {
  try { return JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]"); }
  catch (e) { return []; }
}
function renderHistory() {
  const list = loadHistory();
  $("sql-history").innerHTML = list.length
    ? list.map((sql, i) => `<li data-i="${i}" title="${esc(sql)}">${esc(sql)}</li>`).join("")
    : '<li class="muted">履歴はありません。</li>';
  document.querySelectorAll("#sql-history li[data-i]").forEach((li) => {
    li.addEventListener("click", () => { $("sql-input").value = list[Number(li.dataset.i)]; });
  });
}
function pushHistory(sql) {
  const list = loadHistory().filter((s) => s !== sql);
  list.unshift(sql);
  localStorage.setItem(HISTORY_KEY, JSON.stringify(list.slice(0, 30)));
  renderHistory();
}

async function runSql() {
  if (!state.db) { toast("先にDBを開いてください。"); return; }
  const sql = $("sql-input").value.trim();
  if (!sql) { toast("SQLを入力してください。"); return; }
  const limit = Number($("sql-limit").value) || 500;
  $("sql-error").hidden = true;
  $("sql-status").textContent = "実行中…";
  try {
    const data = await apiJson("/api/query", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ db: state.db, sql, limit }),
    });
    state.lastSql = sql;
    pushHistory(sql);
    renderGrid($("sql-grid"), data.columns, data.rows, {});
    $("sql-status").textContent =
      `${data.row_count.toLocaleString()} 件 / ${data.elapsed_ms} ms` +
      (data.truncated ? `（上限 ${data.limit} 件で打ち切り）` : "");
  } catch (e) {
    $("sql-status").textContent = "";
    $("sql-error").textContent = e.message;
    $("sql-error").hidden = false;
  }
}

async function downloadPost(url, body) {
  const res = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let msg = "出力に失敗しました。";
    try { msg = (await res.json()).error || msg; } catch (e) { /* noop */ }
    toast(msg);
    return;
  }
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "query_result.csv";
  a.click();
  URL.revokeObjectURL(a.href);
}

function exportTable(format, scope) {
  if (!state.db || !state.table) { toast("テーブルを選んでください。"); return; }
  const params = new URLSearchParams({
    db: state.db, table: state.table, format, scope,
    page: state.page, page_size: state.pageSize,
    sort: state.sort, dir: state.dir, q: state.q,
    filters: JSON.stringify(state.filters),
  });
  window.location.href = "/api/export?" + params;
}

/* ---------- イベント登録 ---------- */
function init() {
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      ["data", "schema", "sql", "objects", "dbinfo"].forEach((name) => {
        $("tab-" + name).hidden = name !== tab.dataset.tab;
      });
    });
  });

  $("btn-sample").addEventListener("click", openSample);
  $("btn-open-path").addEventListener("click", () => openDbByPath($("path-input").value.trim()));
  $("path-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") openDbByPath($("path-input").value.trim());
  });
  $("file-input").addEventListener("change", (e) => {
    uploadFile(e.target.files[0]);
    e.target.value = "";
  });
  $("recent-select").addEventListener("change", (e) => {
    if (e.target.value) openDbByPath(e.target.value);
    e.target.value = "";
  });
  $("table-search").addEventListener("input", renderTableList);

  let searchTimer = null;
  $("global-search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.q = e.target.value.trim();
      state.page = 1;
      loadRows();
    }, 350);
  });
  $("page-size").addEventListener("change", (e) => {
    state.pageSize = Number(e.target.value);
    state.page = 1;
    loadRows();
  });
  $("btn-prev").addEventListener("click", () => {
    if (state.page > 1) { state.page -= 1; loadRows(); }
  });
  $("btn-next").addEventListener("click", () => {
    if (state.page < state.totalPages) { state.page += 1; loadRows(); }
  });
  $("btn-csv-page").addEventListener("click", () => exportTable("csv", "page"));
  $("btn-csv-all").addEventListener("click", () => exportTable("csv", "all"));
  $("btn-json-all").addEventListener("click", () => exportTable("json", "all"));

  $("btn-run-sql").addEventListener("click", runSql);
  $("sql-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) runSql();
  });
  $("btn-sql-csv").addEventListener("click", () => {
    if (!state.db) { toast("先にDBを開いてください。"); return; }
    const sql = $("sql-input").value.trim();
    if (!sql) { toast("SQLを入力してください。"); return; }
    downloadPost("/api/export-query", {
      db: state.db, sql, limit: Number($("sql-limit").value) || 500,
    });
  });

  $("btn-integrity").addEventListener("click", async () => {
    if (!state.db) { toast("先にDBを開いてください。"); return; }
    $("integrity-result").innerHTML = '<p class="muted">実行中…（大きなDBでは時間がかかります）</p>';
    try {
      const data = await apiJson("/api/integrity?" + new URLSearchParams({ db: state.db }));
      $("integrity-result").innerHTML = data.ok
        ? '<p>✅ 整合性チェック結果: ok（問題なし）</p>'
        : '<div class="error-box">⚠ 問題が見つかりました:\n' + esc(data.results.join("\n")) + "</div>";
    } catch (e) { toast(e.message); }
  });

  $("btn-modal-close").addEventListener("click", () => { $("modal").hidden = true; });
  $("modal").addEventListener("click", (e) => {
    if (e.target === $("modal")) $("modal").hidden = true;
  });

  // ドラッグ＆ドロップ
  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => {
    e.preventDefault();
    dragDepth += 1;
    $("drop-overlay").hidden = false;
  });
  window.addEventListener("dragleave", () => {
    dragDepth -= 1;
    if (dragDepth <= 0) { dragDepth = 0; $("drop-overlay").hidden = true; }
  });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    $("drop-overlay").hidden = true;
    const file = e.dataTransfer.files && e.dataTransfer.files[0];
    if (file) uploadFile(file);
  });

  renderRecent();
  renderHistory();
  apiJson("/api/config").then((cfg) => {
    state.config = cfg;
    $("sql-limit").value = cfg.default_row_limit;
    $("sql-limit").max = cfg.max_row_limit;
  }).catch(() => { /* 既定値のまま */ });
}

document.addEventListener("DOMContentLoaded", init);
