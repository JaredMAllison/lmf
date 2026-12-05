// Community Project board — phone-first client.
// All data is rendered with textContent/createElement (never innerHTML) so
// nothing typed by a housemate can run as code.
"use strict";

const PID = decodeURIComponent(location.pathname.split("/")[2] || "");
const POLL_MS = 5000;

const state = {
  board: null,
  name: null,
  collapsed: {},
  showArchived: {},
  pendingRender: false, // a poll brought changes while someone was typing
  failedPolls: 0,
  lastOk: null,
};

// ---------- small helpers ----------

function store(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch (_) { /* private mode / blocked storage: just don't remember */ }
  return null;
}

function el(tag, props, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "text") node.textContent = v;
    else if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return node;
}

const norm = (s) => s.trim().toLocaleLowerCase();
const byId = (id) => state.board.items.find((i) => i.id === id);
const live = (kind) => state.board.items.filter((i) => i.kind === kind && !i.archived);
const ofKind = (kind, tile) => state.board.items.filter((i) => i.kind === kind && (state.showArchived[tile] || !i.archived));

let toastTimer = null;
function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 4000);
}

function timeLabel(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return iso;
  const sameDay = d.toDateString() === new Date().toDateString();
  const t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return sameDay ? t : `${d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" })}, ${t}`;
}

// ---------- server ----------

async function fetchBoard(since) {
  const q = since === undefined ? "" : `?since=${since}`;
  const r = await fetch(`/api/projects/${encodeURIComponent(PID)}${q}`, { cache: "no-store" });
  if (!r.ok) throw new Error(r.status === 404 ? "This project doesn't exist." : "Couldn't reach the board.");
  return r.json();
}

async function sendOp(op, args, opts) {
  if (!state.name) { openPicker(); return false; }
  let r;
  try {
    r = await fetch(`/api/projects/${encodeURIComponent(PID)}/ops`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ who: state.name, op, args }),
    });
  } catch (_) {
    toast("Couldn't reach the board. Check you're on the home Wi-Fi, then try again.");
    return false;
  }
  const body = await r.json().catch(() => ({}));
  markOnline();
  if (r.ok) {
    state.board = body.board;
    render();
    return true;
  }
  if (r.status === 409 && body.current) {
    const i = state.board.items.findIndex((x) => x.id === body.current.id);
    if (i >= 0) state.board.items[i] = body.current;
    render();
    if (opts && opts.onConflict) opts.onConflict(body.current);
    else toast("Someone just changed this. Here's the latest.");
    refresh();
    return false;
  }
  toast(body.error || "That didn't work.");
  if (r.status === 409) refresh();
  return false;
}

function typing() {
  const a = document.activeElement;
  return !!a && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName) && !!a.closest("#tiles");
}

function markOnline() {
  state.failedPolls = 0;
  state.lastOk = new Date();
  document.getElementById("netState").hidden = true;
}

async function refresh() {
  if (state.pendingRender && !typing()) render(); // backstop if focusout was missed
  try {
    const b = await fetchBoard(state.board ? state.board.version : undefined);
    markOnline();
    if (!b.unchanged) {
      state.board = b;
      // Rebuilding the tiles under someone's thumb drops the phone keyboard; wait until they leave the field.
      if (typing()) state.pendingRender = true;
      else render();
    }
  } catch (e) {
    if (!state.board) { document.getElementById("title").textContent = e.message; return; }
    state.failedPolls += 1;
    if (state.failedPolls >= 2) {
      const n = document.getElementById("netState");
      n.textContent = `Offline. Last updated ${state.lastOk ? timeLabel(state.lastOk.toISOString()) : "a while ago"}`;
      n.hidden = false;
    }
  }
}

// ---------- name picker ----------

function openPicker() {
  const box = document.getElementById("rosterBtns");
  box.replaceChildren(...(state.board ? state.board.roster : []).map((n) =>
    el("button", { type: "button", text: n, onclick: () => setName(n) })));
  document.getElementById("picker").hidden = false;
}

function setName(n) {
  n = n.trim().slice(0, 40);
  if (!n) return;
  state.name = n;
  store("cp.name", n);
  document.getElementById("picker").hidden = true;
  render();
}

// ---------- tiles ----------

function tile(key, title, count, bodyKids, extraClass) {
  const collapsed = state.collapsed[key] !== false; // tiles start collapsed
  const toggle = () => {
    state.collapsed[key] = !collapsed;
    store(`cp.collapsed.${PID}`, JSON.stringify(state.collapsed));
    render();
  };
  return el("section", { class: `tile ${extraClass || ""} ${collapsed ? "collapsed" : ""}`, "aria-label": title },
    el("header", {},
      el("button", { type: "button", class: "toggle", "aria-expanded": String(!collapsed), onclick: toggle },
        el("h2", { text: title }),
        count === null ? null : el("span", { class: "count", text: String(count) }))),
    el("div", { class: "body" }, bodyKids));
}

function archivedToggle(key) {
  return el("button", {
    type: "button", class: "small ghost archived-toggle",
    text: state.showArchived[key] ? "Hide archived" : "Show archived",
    onclick: () => { state.showArchived[key] = !state.showArchived[key]; render(); },
  });
}

function archiveBtn(item) {
  return item.archived
    ? el("button", { type: "button", class: "small", text: "Restore", onclick: () => sendOp("restore", { id: item.id, rev: item.rev }) })
    : el("button", { type: "button", class: "small", text: "Archive", onclick: () => sendOp("archive", { id: item.id, rev: item.rev }) });
}

function editBtn(item, field, label) {
  const save = (text) => {
    const cur = byId(item.id);
    sendOp("edit", { id: item.id, rev: cur.rev, fields: { [field]: text } }, {
      onConflict: (latest) => {
        const again = window.prompt(`Someone changed this while you were editing. It now says: “${latest[field]}”. Save your version?`, text);
        if (again !== null && again.trim() && again.trim() !== latest[field]) save(again.trim());
      },
    });
  };
  return el("button", {
    type: "button", class: "small", text: label || "Edit",
    onclick: () => {
      const v = window.prompt("Edit", item[field]);
      if (v !== null && v.trim() && v.trim() !== item[field]) save(v.trim());
    },
  });
}

// Clear the box before sending so the re-render can't copy the sent text back
// (a second tap would add a duplicate); on failure put the text back.
async function submitText(key, onSubmit) {
  const box = () => document.querySelector(`#tiles [data-key="${key}"]`);
  const v = box().value.trim();
  if (!v) return;
  box().value = "";
  if (!(await onSubmit(v)) && box() && !box().value) box().value = v;
}

function addForm(key, placeholder, onSubmit, extra) {
  const input = el("input", { maxlength: "500", placeholder, "data-key": key });
  return el("form", {
    class: "row",
    onsubmit: (e) => { e.preventDefault(); submitText(key, onSubmit); },
  }, input, extra || null, el("button", { type: "submit", text: "Add" }));
}

function areaName(id) {
  const a = id && byId(id);
  return a ? a.name : "No area";
}

function mineStrip() {
  if (!state.name) return null;
  const mine = live("task").filter((t) => t.status === "open" && t.claimed_by && norm(t.claimed_by) === norm(state.name));
  if (!mine.length) return null;
  return el("ul", { class: "more" }, el("li", {}, el("strong", { text: "Your In Progress" })), mine.map((t) =>
    el("li", {}, el("span", { text: `${t.text} · ${areaName(t.area_id)}` }),
      el("button", { type: "button", class: "small", text: "Done", onclick: () => sendOp("complete", { id: t.id }) }))));
}

function pickTile() {
  const open = live("task").filter((t) => t.status === "open" && !t.claimed_by);
  if (!open.length) {
    const left = live("task").filter((t) => t.status === "open").length;
    return tile("pick", "To Do", null, [
      el("p", { class: "empty", text: left ? `Nothing left in To Do (${left} In Progress). Check Areas for something to review.` : "Everything is Done. Check Areas for something to review." }),
      mineStrip(),
    ], "pick");
  }
  const [first, ...rest] = open;
  return tile("pick", "To Do", open.length, [
    el("p", { class: "next", text: first.text }),
    el("p", { class: "where", text: areaName(first.area_id) }),
    el("button", { type: "button", class: "primary", text: "Start", onclick: () => sendOp("claim", { id: first.id }) }),
    rest.length ? el("ul", { class: "more" }, rest.slice(0, 6).map((t) =>
      el("li", {}, el("span", { text: `${t.text} · ${areaName(t.area_id)}` }),
        el("button", { type: "button", class: "small", text: "Start", onclick: () => sendOp("claim", { id: t.id }) })))) : null,
    mineStrip(),
  ], "pick");
}

const STATUS_LABEL = {
  passing: "✓ Passing",
  needs_review: "Needs review",
  not_ready: "Tasks left",
  failed: "✗ Failed review",
};

function areasTile() {
  const areas = ofKind("area", "areas");
  const me = state.name ? norm(state.name) : "";
  const passing = live("area").filter((a) => state.board.area_status[a.id] === "passing").length;
  const rows = areas.map((a) => {
    const st = state.board.area_status[a.id];
    const tasks = live("task").filter((t) => t.area_id === a.id);
    const done = tasks.filter((t) => t.status === "done").length;
    const reviews = state.board.items.filter((r) => r.kind === "review" && r.area_id === a.id && !r.archived);
    const involved = (state.board.area_involved[a.id] || []).includes(me);
    let reviewUi;
    if (a.archived) reviewUi = null;
    else if (st === "not_ready") reviewUi = el("p", { class: "reason", text: "Reviews open once every task here is done." });
    else if (involved) reviewUi = el("p", { class: "reason", text: "You worked on a task here, so someone else reviews it." });
    else {
      const review = (verdict) => {
        const note = window.prompt(verdict === "pass" ? "Passes inspection. Add a note? (optional)" : "What needs fixing?", "");
        if (note === null) return;
        sendOp("review", { area_id: a.id, verdict, note: note.trim() });
      };
      reviewUi = el("div", { class: "actions" },
        el("button", { type: "button", class: "primary", text: "Pass", onclick: () => review("pass") }),
        el("button", { type: "button", text: "Fail", onclick: () => review("fail") }));
    }
    return el("li", { class: `item ${a.archived ? "archived" : ""}` },
      el("div", { class: "line" },
        el("h3", { class: "text", text: a.name }),
        el("span", { class: `chip ${st}`, text: STATUS_LABEL[st] })),
      el("div", { class: "meta", text: tasks.length ? `${done}/${tasks.length} tasks done` : "No tasks" }),
      reviews.map((r) => el("div", { class: `review ${r.superseded ? "old" : ""}` },
        `${r.verdict === "pass" ? "✓" : "✗"} ${r.created_by} · ${timeLabel(r.created_at)}${r.note ? ` · ${r.note}` : ""}`,
        r.superseded ? " (before new work)" : "")),
      reviewUi,
      el("div", { class: "actions" }, editBtn(a, "name", "Rename"), archiveBtn(a),
        reviews.length ? el("button", {
          type: "button", class: "small ghost", text: "Archive a review",
          onclick: () => {
            const list = reviews.map((r, i) => `${i + 1}. ${r.verdict} by ${r.created_by}${r.note ? `: ${r.note}` : ""}`).join("\n");
            const n = parseInt(window.prompt(`Archive which review?\n${list}`, ""), 10);
            const r = reviews[n - 1];
            if (r) sendOp("archive", { id: r.id, rev: r.rev });
          },
        }) : null));
  });
  return tile("areas", "Areas & reviews", `${passing}/${live("area").length} passing`, [
    addForm("add-area", "New area (e.g. Garage)", (v) => sendOp("add", { kind: "area", fields: { name: v } })),
    el("ul", { class: "list" }, rows),
    archivedToggle("areas"),
  ]);
}

function taskRow(t) {
  const done = t.status === "done";
  const mine = t.claimed_by && state.name && norm(t.claimed_by) === norm(state.name);
  const who = done ? `Done · ${t.done_by}` : t.claimed_by ? `In Progress · ${t.claimed_by}` : "To Do";
  return el("li", { class: `item ${done ? "done" : ""} ${t.archived ? "archived" : ""}` },
    el("div", { class: "line" },
      el("button", {
        type: "button", class: `check ${done ? "on" : ""}`, "aria-label": done ? "Mark not done" : "Mark done",
        text: done ? "✓" : "", disabled: t.archived,
        onclick: () => sendOp(done ? "reopen" : "complete", { id: t.id }),
      }),
      el("div", { class: "text" }, el("div", { text: t.text }), el("div", { class: "meta", text: who }))),
    el("div", { class: "actions" },
      !done && !t.archived && !t.claimed_by ? el("button", { type: "button", class: "small", text: "Start", onclick: () => sendOp("claim", { id: t.id }) }) : null,
      !done && !t.archived && t.claimed_by ? el("button", { type: "button", class: "small", text: "Back to To Do", onclick: () => sendOp("unclaim", { id: t.id }) }) : null,
      editBtn(t, "text"),
      el("button", {
        type: "button", class: "small", text: "Move",
        onclick: () => {
          const areas = live("area");
          const list = ["0. No area", ...areas.map((a, i) => `${i + 1}. ${a.name}`)].join("\n");
          const raw = window.prompt(`Move to which area?\n${list}`, "");
          if (raw === null || raw.trim() === "") return;
          const n = parseInt(raw, 10);
          if (isNaN(n) || n < 0 || n > areas.length) return;
          const target = n === 0 ? null : areas[n - 1].id;
          if (target !== t.area_id) sendOp("edit", { id: t.id, rev: t.rev, fields: { area_id: target } });
        },
      }),
      archiveBtn(t)));
}

// One collapsible section per room. Starts collapsed like the tiles; opening is remembered per device.
function taskGroup(id, name, tasks) {
  const key = `g:${id || "none"}`;
  const collapsed = state.collapsed[key] !== false;
  const live_ = tasks.filter((t) => !t.archived);
  const done = live_.filter((t) => t.status === "done").length;
  const toggle = () => {
    state.collapsed[key] = !collapsed;
    store(`cp.collapsed.${PID}`, JSON.stringify(state.collapsed));
    render();
  };
  return el("section", { class: `group ${collapsed ? "collapsed" : ""}` },
    el("button", { type: "button", class: "group-head", "aria-expanded": String(!collapsed), onclick: toggle },
      el("span", { class: "chev", "aria-hidden": "true", text: collapsed ? "▸" : "▾" }),
      el("span", { class: "group-name", text: name }),
      el("span", { class: `group-count ${live_.length && done === live_.length ? "all" : ""}`, text: `${done} of ${live_.length} done` })),
    collapsed ? null : el("ul", { class: "list group-body" }, tasks.map(taskRow)));
}

const NEW_AREA = "__new__";

// Add a task; if "+ New area…" was picked, create the area first and put the task in it.
async function addTask(text, areaChoice) {
  let areaId = areaChoice || null;
  if (areaChoice === NEW_AREA) {
    const name = (window.prompt("Name of the new area", "") || "").trim();
    if (!name) return false;
    const before = new Set(live("area").map((a) => a.id));
    if (!(await sendOp("add", { kind: "area", fields: { name } }))) return false;
    const created = live("area").find((a) => !before.has(a.id));
    areaId = created ? created.id : null;
    const sel = document.querySelector('#tiles [data-key="add-task-area"]');
    if (sel && created) sel.value = created.id;
  }
  return sendOp("add", { kind: "task", fields: { text, area_id: areaId } });
}

function tasksTile() {
  const tasks = ofKind("task", "tasks");
  const groups = [...live("area").map((a) => [a.id, a.name]), [null, "No area"]];
  const todo = live("task").filter((t) => t.status === "open" && !t.claimed_by).length;
  const doing = live("task").filter((t) => t.status === "open" && t.claimed_by).length;
  const select = el("select", { "aria-label": "Area", "data-key": "add-task-area" },
    groups.map(([id, name]) => el("option", { value: id || "", text: name })),
    el("option", { value: NEW_AREA, text: "+ New area…" }));
  return tile("tasks", "Tasks", `${todo} To Do · ${doing} In Progress`, [
    addForm("add-task", "New task", (v) => addTask(v, select.value), select),
    groups.map(([id, name]) => {
      const mine = tasks.filter((t) => (t.area_id || null) === id || (id === null && t.area_id && !live("area").some((a) => a.id === t.area_id)));
      if (!mine.length) return null;
      return taskGroup(id, name, mine);
    }),
    archivedToggle("tasks"),
  ]);
}

function questionsTile() {
  const qs = ofKind("question", "questions");
  const open = live("question").filter((q) => !q.resolved).length;
  return tile("questions", "Open questions", open, [
    addForm("add-question", "Ask a question", (v) => sendOp("add", { kind: "question", fields: { text: v } })),
    el("ul", { class: "list" }, qs.map((q) => {
      const answers = state.board.items.filter((a) => a.kind === "answer" && a.question_id === q.id && (state.showArchived.questions || !a.archived));
      const input = el("input", { maxlength: "500", placeholder: "Answer", "data-key": `answer-${q.id}` });
      return el("li", { class: `item ${q.resolved ? "done" : ""} ${q.archived ? "archived" : ""}` },
        el("div", { class: "text", text: q.text }),
        el("div", { class: "meta", text: `Asked by ${q.created_by}${q.resolved ? " · Resolved" : ""}` }),
        answers.map((a) => el("div", { class: `answer ${a.archived ? "archived" : ""}` },
          el("span", { text: a.text }), el("span", { class: "meta", text: ` · ${a.created_by}` }))),
        q.resolved || q.archived ? null : el("form", {
          class: "row",
          onsubmit: (e) => {
            e.preventDefault();
            submitText(`answer-${q.id}`, (v) => sendOp("add", { kind: "answer", fields: { question_id: q.id, text: v } }));
          },
        }, input, el("button", { type: "submit", text: "Answer" })),
        el("div", { class: "actions" },
          el("button", { type: "button", class: "small", text: q.resolved ? "Reopen" : "Resolve", onclick: () => sendOp("resolve", { id: q.id, resolved: !q.resolved }) }),
          editBtn(q, "text"), archiveBtn(q)));
    })),
    archivedToggle("questions"),
  ]);
}

function suppliesTile() {
  const items = ofKind("supply", "supplies");
  const needed = live("supply").filter((s) => s.status === "needed").length;
  return tile("supplies", "Supplies needed", needed, [
    addForm("add-supply", "Something we need", (v) => sendOp("add", { kind: "supply", fields: { text: v } })),
    el("ul", { class: "list" }, items.map((s) => {
      const got = s.status === "got";
      return el("li", { class: `item ${got ? "done" : ""} ${s.archived ? "archived" : ""}` },
        el("div", { class: "line" },
          el("button", {
            type: "button", class: `check ${got ? "on" : ""}`, "aria-label": got ? "Mark still needed" : "Mark got it",
            text: got ? "✓" : "", disabled: s.archived,
            onclick: () => sendOp(got ? "reopen" : "complete", { id: s.id }),
          }),
          el("div", { class: "text" }, el("div", { text: s.text }),
            el("div", { class: "meta", text: got ? `Got by ${s.got_by}` : `Added by ${s.created_by}` }))),
        el("div", { class: "actions" }, editBtn(s, "text"), archiveBtn(s)));
    })),
    archivedToggle("supplies"),
  ]);
}

function logisticsTile() {
  const notes = ofKind("note", "logistics");
  return tile("logistics", "Day-of logistics", null, [
    addForm("add-note", "Who's home, pets, who walks them through…", (v) => sendOp("add", { kind: "note", fields: { text: v } })),
    el("ul", { class: "list" }, notes.map((n) => el("li", { class: `item ${n.archived ? "archived" : ""}` },
      el("div", { class: "text", text: n.text }),
      el("div", { class: "meta", text: `${n.created_by} · ${timeLabel(n.updated_at)}` }),
      el("div", { class: "actions" }, editBtn(n, "text"), archiveBtn(n))))),
    archivedToggle("logistics"),
  ]);
}

// ---------- render ----------

function render() {
  const b = state.board;
  if (!b) return;
  state.pendingRender = false;
  document.title = b.title;
  document.getElementById("title").textContent = b.title;
  document.getElementById("whoBtn").textContent = state.name ? `You are ${state.name} (change)` : "Pick your name";
  tick();

  // Keep anything half-typed across re-renders (polling would otherwise wipe it).
  const kept = {};
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.key : null;
  document.querySelectorAll("#tiles [data-key]").forEach((n) => { kept[n.dataset.key] = n.value; });

  document.getElementById("tiles").replaceChildren(
    pickTile(), areasTile(), tasksTile(), questionsTile(), suppliesTile(), logisticsTile());

  document.querySelectorAll("#tiles [data-key]").forEach((n) => {
    if (kept[n.dataset.key] !== undefined) n.value = kept[n.dataset.key];
    if (n.dataset.key === focused) n.focus();
  });
}

function tick() {
  if (!state.board) return;
  const c = document.getElementById("countdown");
  const ms = new Date(state.board.deadline) - new Date();
  if (isNaN(ms)) { c.textContent = ""; return; }
  if (ms <= 0) { c.textContent = "Deadline passed"; c.classList.add("soon"); return; }
  const m = Math.floor(ms / 60000), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60), mm = m % 60;
  c.textContent = `${d ? `${d}d ${h}h` : `${h}h ${mm}m`} left · ${timeLabel(state.board.deadline)}`;
  c.classList.toggle("soon", ms < 6 * 3600000);
}

// ---------- log ----------

const TILE_NAMES = { areas: "Areas & reviews", tasks: "Tasks", questions: "Questions", supplies: "Supplies", logistics: "Logistics" };
const VERBS = {
  add: "added", edit: "edited", archive: "archived", restore: "restored", claim: "moved to In Progress",
  unclaim: "moved back to To Do", complete: "moved to Done", reopen: "reopened", review: "reviewed",
  resolve: "resolved", unresolve: "reopened",
};

function describe(e) {
  const it = e.after || e.before || {};
  const label = it.text || it.name || (it.kind === "review" ? `${areaName(it.area_id)} (${it.verdict})` : it.id);
  if (e.action === "complete" && it.kind === "supply") return `${e.who} got “${label}”`;
  return `${e.who} ${VERBS[e.action] || e.action} “${label}”`;
}

let logEntries = [];
async function openLog() {
  const r = await fetch(`/api/projects/${encodeURIComponent(PID)}/log`, { cache: "no-store" });
  logEntries = r.ok ? await r.json() : [];
  const tileSel = document.getElementById("logTile");
  const whoSel = document.getElementById("logWho");
  tileSel.replaceChildren(el("option", { value: "", text: "All tiles" }),
    ...Object.entries(TILE_NAMES).map(([k, v]) => el("option", { value: k, text: v })));
  const people = [...new Set(logEntries.map((e) => e.who))].sort();
  whoSel.replaceChildren(el("option", { value: "", text: "Everyone" }), ...people.map((p) => el("option", { value: p, text: p })));
  renderLog();
  document.getElementById("log").hidden = false;
}

function renderLog() {
  const t = document.getElementById("logTile").value;
  const w = document.getElementById("logWho").value;
  const rows = logEntries.filter((e) => (!t || e.tile === t) && (!w || e.who === w));
  document.getElementById("logList").replaceChildren(...(rows.length ? rows.map((e) => {
    const detail = el("pre", { hidden: true, text: `before: ${JSON.stringify(e.before, null, 1)}\nafter: ${JSON.stringify(e.after, null, 1)}` });
    return el("li", {},
      el("button", { type: "button", class: "entry", onclick: () => { detail.hidden = !detail.hidden; } },
        el("div", { text: describe(e) }),
        el("div", { class: "meta", text: `${TILE_NAMES[e.tile] || e.tile} · ${timeLabel(e.at)}` })),
      detail);
  }) : [el("li", { class: "meta", text: "No changes yet." })]));
}

// ---------- boot ----------

async function boot() {
  try { state.collapsed = JSON.parse(store(`cp.collapsed.${PID}`) || "{}") || {}; } catch (_) { state.collapsed = {}; }
  state.name = store("cp.name");

  document.getElementById("whoBtn").addEventListener("click", openPicker);
  document.getElementById("otherForm").addEventListener("submit", (e) => {
    e.preventDefault();
    setName(document.getElementById("otherName").value);
  });
  document.getElementById("logBtn").addEventListener("click", openLog);
  document.getElementById("logClose").addEventListener("click", () => { document.getElementById("log").hidden = true; });
  document.getElementById("logTile").addEventListener("change", renderLog);
  document.getElementById("tiles").addEventListener("focusout", () => {
    setTimeout(() => { if (state.pendingRender && !typing()) { state.pendingRender = false; render(); } }, 0);
  });
  document.getElementById("logWho").addEventListener("change", renderLog);

  await refresh();
  if (!state.name && state.board) openPicker();

  try {
    const projects = await (await fetch("/api/projects", { cache: "no-store" })).json();
    const others = projects.filter((p) => p.id !== PID);
    if (others.length) {
      document.getElementById("otherProjects").replaceChildren("Other projects: ",
        ...others.flatMap((p, i) => [i ? ", " : "", el("a", { href: `/p/${encodeURIComponent(p.id)}`, text: p.title })]));
    }
  } catch (_) { /* optional */ }

  setInterval(() => { if (document.visibilityState === "visible") refresh(); }, POLL_MS);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") refresh(); });
  setInterval(tick, 30000);
}

boot();
