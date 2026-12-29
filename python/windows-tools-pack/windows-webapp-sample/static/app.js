"use strict";

const $ = (id) => document.getElementById(id);
let editingId = null;

async function api(path, options) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ("エラー: " + res.status));
  return data;
}

function todayStr() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate());
}

async function loadTasks() {
  const params = new URLSearchParams();
  if ($("q").value.trim()) params.set("q", $("q").value.trim());
  if ($("filterStatus").value) params.set("status", $("filterStatus").value);
  if ($("filterPriority").value) params.set("priority", $("filterPriority").value);
  const data = await api("/api/tasks?" + params.toString());
  $("counts").textContent =
    "全" + data.counts.total + "件（未完了 " + data.counts.open + "件 / 完了 " + data.counts.done + "件）";
  render(data.tasks);
}

function render(tasks) {
  const list = $("taskList");
  list.textContent = "";
  $("emptyMsg").hidden = tasks.length > 0;
  const today = todayStr();
  for (const t of tasks) {
    const li = document.createElement("li");
    li.className = "task" + (t.status === "完了" ? " done" : "");

    const check = document.createElement("input");
    check.type = "checkbox";
    check.checked = t.status === "完了";
    check.title = "完了にする / 未完了に戻す";
    check.addEventListener("change", async () => {
      try {
        await api("/api/tasks/" + t.id, {
          method: "PUT",
          body: JSON.stringify({ status: check.checked ? "完了" : "未着手" }),
        });
        loadTasks();
      } catch (e) { alert(e.message); loadTasks(); }
    });

    const body = document.createElement("div");
    body.className = "body";
    const title = document.createElement("div");
    title.className = "title";
    title.textContent = t.title;
    body.appendChild(title);
    if (t.description) {
      const desc = document.createElement("div");
      desc.className = "desc";
      desc.textContent = t.description;
      body.appendChild(desc);
    }
    const meta = document.createElement("div");
    meta.className = "meta";
    const pri = document.createElement("span");
    pri.className = "badge " + t.priority;
    pri.textContent = "優先度：" + t.priority;
    const st = document.createElement("span");
    st.className = "badge status";
    st.textContent = t.status;
    meta.append(pri, st);
    const parts = [];
    if (t.assignee) parts.push("担当：" + t.assignee);
    if (t.due_date) parts.push("期限：" + t.due_date);
    const rest = document.createElement("span");
    rest.textContent = parts.join("　");
    if (t.due_date && t.due_date < today && t.status !== "完了") {
      rest.className = "overdue";
      rest.textContent += "（期限切れ）";
    }
    meta.appendChild(rest);
    body.appendChild(meta);

    const ops = document.createElement("div");
    ops.className = "ops";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.textContent = "編集";
    editBtn.addEventListener("click", () => startEdit(t));
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.textContent = "削除";
    delBtn.addEventListener("click", async () => {
      if (!confirm("「" + t.title + "」を削除しますか？")) return;
      try {
        await api("/api/tasks/" + t.id, { method: "DELETE" });
        if (editingId === t.id) cancelEdit();
        loadTasks();
      } catch (e) { alert(e.message); }
    });
    ops.append(editBtn, delBtn);

    li.append(check, body, ops);
    list.appendChild(li);
  }
}

function startEdit(t) {
  editingId = t.id;
  $("fId").value = t.id;
  $("fTitle").value = t.title;
  $("fDesc").value = t.description;
  $("fStatus").value = t.status;
  $("fPriority").value = t.priority;
  $("fAssignee").value = t.assignee;
  $("fDue").value = t.due_date || "";
  $("formTitle").textContent = "タスクを編集";
  $("submitBtn").textContent = "保存する";
  $("cancelBtn").hidden = false;
  $("fTitle").focus();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function cancelEdit() {
  editingId = null;
  $("taskForm").reset();
  $("fPriority").value = "中";
  $("formTitle").textContent = "タスクを追加";
  $("submitBtn").textContent = "追加する";
  $("cancelBtn").hidden = true;
  $("formError").textContent = "";
}

$("taskForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const payload = {
    title: $("fTitle").value.trim(),
    description: $("fDesc").value,
    status: $("fStatus").value,
    priority: $("fPriority").value,
    assignee: $("fAssignee").value.trim(),
    due_date: $("fDue").value || null,
  };
  try {
    if (editingId) {
      await api("/api/tasks/" + editingId, { method: "PUT", body: JSON.stringify(payload) });
    } else {
      await api("/api/tasks", { method: "POST", body: JSON.stringify(payload) });
    }
    cancelEdit();
    loadTasks();
  } catch (e) {
    $("formError").textContent = e.message;
  }
});

$("cancelBtn").addEventListener("click", cancelEdit);
$("reloadBtn").addEventListener("click", loadTasks);
for (const id of ["q", "filterStatus", "filterPriority"]) {
  $(id).addEventListener("input", loadTasks);
  $(id).addEventListener("change", loadTasks);
}

loadTasks().catch((e) => { $("formError").textContent = e.message; });
