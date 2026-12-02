// Planificador · interfaz (SPEC §4–§8, DESIGN). Sin framework ni compilación.
import { S } from "./strings.js";
import { icon } from "./icons.js";
import {
  $, $$, h, addDays, fmtDate, fmtDayMonth, fmtLongDate, hhmm, relDate, store, isTyping, isDesktop,
  mondayOf, weekday,
} from "./util.js";
import { column, isLocked, isScheduled, section, applyPending } from "./model.js";
import { request, ApiError, Sync, newTmpId } from "./api.js";
import { track, startTracking, flush as flushEvents, isStandalone } from "./track.js";

const Sortable = window.Sortable;

// --- Estado ----------------------------------------------------------------------------------

const app = {
  board: null,
  tab: "today",
  lastSync: null,
  syncError: false,
  inbox: null,
  inboxSel: null,
  history: null,
  settings: null,
  done: null,
  close: null, // flujo de cierre en curso
  focus: null, // {id, list, index} para devolver el foco tras una acción
  loading: false,
};

const sync = new Sync({
  onChange: () => {
    renderStatus();
    renderUndo();
    if (app.board) renderScreen();
  },
  onFailed: (e, a) => {
    const code = e instanceof ApiError ? e.code || String(e.status) : "error";
    track("save_fail", { code: String(code).slice(0, 40), kind: a.kind, op: a.body && a.body.op });
    showNotice(e.status === 502 || e.status === 0 ? S.storeDown : e.code === "locked" ? S.locked : S.saveFailed);
    loadBoard();
  },
  onDrained: () => {
    loadBoard();
    if (app.tab === "inbox") loadInbox();
  },
});

const ctx = () => ({ today: app.board.today, next: app.board.next });

/** Tareas visibles: las del servidor con las acciones pendientes aplicadas. */
function tasks() {
  const base = app.board.tasks.map((t, i) => ({ ...t, _order: i }));
  return applyPending(base, sync.visible, ctx()).filter((t) => column(t) !== null || t.status === "completed");
}

const byOrder = (a, b) => a._order - b._order;

// --- Acciones -------------------------------------------------------------------------------

function rememberFocus(id) {
  const card = id && document.querySelector(`[data-id="${CSS.escape(id)}"]`);
  const list = card && card.parentElement;
  app.focus = card
    ? { id, list: list && list.id, index: Array.prototype.indexOf.call(list.children, card) }
    : null;
}

function restoreFocus() {
  const f = app.focus;
  if (!f) return;
  app.focus = null;
  let el = f.id && document.querySelector(`[data-id="${CSS.escape(f.id)}"]`);
  if (!el && f.list) {
    const list = document.getElementById(f.list);
    if (list && list.children.length) el = list.children[Math.min(f.index, list.children.length - 1)];
    else if (list) el = list.closest("section, details")?.querySelector("h2, summary");
  }
  if (el) {
    if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
    el.focus({ preventScroll: false });
  }
}

const colName = (to) => ({ today: S.today, tomorrow: app.board.next_label, waiting: S.waiting }[to] || to);

function act(t, body, via, { undo = true, label } = {}) {
  if (isLocked(t) && body.op !== "complete") {
    showNotice(S.locked);
    return;
  }
  rememberFocus(t.id);
  const a = sync.add("act", { id: t.id, body, via });
  if (!undo) a.state = "ready";
  track("action", { op: body.op, via, to: body.to || "" });
  const msg = label || announceFor(body);
  announce(msg);
  if (undo) showUndo(a, msg);
  sync._promote();
}

function announceFor(body) {
  const A = S.announce;
  switch (body.op) {
    case "move": return A.moved(colName(body.to));
    case "complete": return body.done ? A.done : A.reopened;
    case "mit": return A.mit;
    case "unmit": return A.unmit;
    case "schedule": return A.scheduled(fmtDate(body.date));
    case "delegate": return A.delegated(body.name);
    case "edit": return A.edited;
    case "delete": return A.deleted;
    default: return "";
  }
}

function create(body, via) {
  const tmp = newTmpId();
  const a = sync.add("create", { tmp, body, via });
  const to = body.to === "today" || body.due === app.board.today ? S.today : S.waiting;
  track("action", { op: "create", via, to: body.to || "waiting" });
  const msg = S.announce.created(to);
  announce(msg);
  showUndo(a, msg);
  return tmp;
}

// --- Avisos, deshacer y barra de estado ----------------------------------------------------------

let undoAction = null;
let undoTimer = null;

function showUndo(a, text) {
  undoAction = a;
  const bar = $("#undo");
  $("#undo-text").textContent = text;
  bar.hidden = false;
  clearTimeout(undoTimer);
}

function renderUndo() {
  const bar = $("#undo");
  if (!undoAction || undoAction.state !== "undoable" || !sync.actions.includes(undoAction)) {
    if (!bar.hidden && !sync.paused) {
      bar.hidden = true;
      undoAction = null;
    }
  }
}

function doUndo() {
  if (!undoAction) return;
  const a = undoAction;
  const id = a.kind === "create" ? null : a.id;
  if (sync.undo(a)) {
    track("undo", { op: a.kind === "create" ? "create" : a.body.op, age_ms: Date.now() - a.at });
    announce(S.announce.undone);
    if (id) app.focus = { id, list: null, index: 0 };
  }
  $("#undo").hidden = true;
  undoAction = null;
  sync.resume();
  renderScreen();
}

let noticeTimer = null;
function showNotice(text) {
  const n = $("#notice");
  n.textContent = text;
  n.hidden = false;
  track("error_shown", { code: text === S.storeDown ? "store" : text === S.dayChanged ? "day" : "save" });
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => (n.hidden = true), 6000);
}

function announce(text) {
  const live = $("#live");
  live.textContent = "";
  setTimeout(() => (live.textContent = text), 30);
}

function renderStatus() {
  const s = $("#status-text");
  const n = sync.pendingCount;
  if (n) s.textContent = S.saving(n);
  else if (app.syncError) s.textContent = S.offline;
  else if (app.lastSync) s.textContent = S.lastSync(hhmm(app.lastSync));
  const job = $("#status-job");
  const warn = app.board && app.board.job && app.board.job.warn;
  job.hidden = !warn;
  job.textContent = warn ? S.jobLate : "";
}

// --- Carga ----------------------------------------------------------------------------------------

async function loadBoard() {
  if (app.loading) return;
  app.loading = true;
  const started = Date.now();
  try {
    const b = await request("GET", "/api/board");
    app.board = b;
    sync.prune(started);
    app.lastSync = new Date();
    app.syncError = false;
    if (!app.tracking) {
      app.tracking = true;
      const all = b.tasks;
      startTracking({
        n_today: all.filter((t) => t.col === "today").length,
        n_waiting: all.filter((t) => t.col === "waiting").length,
      });
    }
  } catch (e) {
    app.syncError = true;
    track("sync_fail", { code: e.code || String(e.status) });
  } finally {
    app.loading = false;
  }
  renderStatus();
  if (app.board) renderScreen();
}

async function loadInbox() {
  try {
    app.inbox = await request("GET", "/api/inbox");
  } catch {
    app.syncError = true;
  }
  if (app.tab === "inbox") renderScreen();
}

async function loadHistory() {
  const weeks = store.get("history-weeks", 4) === 2 ? 2 : 4;
  try {
    app.history = await request("GET", `/api/history?weeks=${weeks}`);
  } catch {
    app.syncError = true;
  }
  if (app.tab === "history") renderScreen();
}

async function loadSettings() {
  try {
    app.settings = await request("GET", "/api/settings");
  } catch {
    app.syncError = true;
  }
  if (app.tab === "settings") renderScreen();
}

// --- Navegación ------------------------------------------------------------------------------------

const TABS = ["today", "tomorrow", "inbox", "history", "settings"];

function go(tab) {
  if (app.tab === "close" && tab !== "close" && app.close && !app.close.finished) {
    track("close_abandon", { step: app.close.step, dur_ms: Date.now() - app.close.started });
    app.close = null;
  }
  app.tab = tab;
  document.body.dataset.screen = tab;
  $$("[data-tab]").forEach((b) => {
    const on = b.dataset.tab === tab;
    b.setAttribute("aria-current", on ? "page" : "false");
  });
  $("#main").replaceChildren();
  app.skeleton = null;
  if (tab === "inbox") loadInbox();
  if (tab === "history") loadHistory();
  if (tab === "settings") loadSettings();
  if (app.board) renderScreen();
  $("#main").focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

function renderScreen() {
  if (!app.board) return;
  if (app.dragging || app.pressing) {
    app.renderAfterDrag = true; // repintar en mitad de un arrastre le quitaría la tarjeta a SortableJS
    return;
  }
  const fn = { today: renderToday, tomorrow: renderTomorrow, inbox: renderInbox, history: renderHistory,
    settings: renderSettings, close: renderClose }[app.tab];
  const active = document.activeElement;
  fn();
  renderTabLabels();
  if (app.focus) restoreFocus();
  else if (active && active !== document.activeElement && document.contains(active)) active.focus();
}

function renderTabLabels() {
  $$('[data-tab="tomorrow"] .tab-label').forEach((el) => (el.textContent = app.board.next_label));
}

// --- Tarjeta ----------------------------------------------------------------------------------------

function tagList(t, { showDecide = true } = {}) {
  const today = app.board.today;
  const tags = [];
  if (t.mit_of && t.mit_of !== today && column(t) !== "today") tags.push(h("span", { class: "tag tag-accent" }, `${S.mit} · ${fmtDayMonth(t.mit_of)}`));
  if (showDecide && t.decidir) tags.push(h("span", { class: "tag tag-warn", html: icon("warn") + `<span>${S.decideDays(t.decide_days)}</span>` }));
  if (t.status === "blocked" && t.delegated_to) {
    const tg = h("span", { class: "tag", html: icon("user") });
    tg.append(h("span", {}, `${t.delegated_to}${t.follow_up ? " · " + fmtDayMonth(t.follow_up) : ""}`));
    tags.push(tg);
  }
  if (t.due) tags.push(h("span", { class: "tag" + (t.due < today && t.status !== "completed" ? " tag-danger" : "") }, S.due(relDate(t.due, today))));
  if (t.effort) tags.push(h("span", { class: "tag tag-effort", title: { S: "0,5 h", M: "1,5 h", L: "3 h" }[t.effort] }, t.effort));
  return tags.length ? h("div", { class: "tags" }, tags) : null;
}

function card(t, opts = {}) {
  const locked = isLocked(t);
  const done = t.status === "completed";
  const cls = ["card", done && "done", locked && "locked", t.mit_of === app.board.today && column(t) === "today" && "mit",
    t.pending && "pending", opts.compact && "compact"].filter(Boolean).join(" ");
  const li = h("li", { class: cls, "data-id": t.id, tabindex: "-1" });
  const check = h("button", {
    class: "check", type: "button", role: "checkbox", "aria-checked": done ? "true" : "false",
    "aria-label": `${done ? S.reopen : S.markDone}: ${t.title}`, "data-ev": "card:check",
    html: icon("check"),
  });
  check.addEventListener("click", () => act(t, { op: "complete", done: !done }, "check"));
  const body = h("div", { class: "card-body" }, h("span", { class: "card-title" }, t.title), tagList(t, opts));
  const actions = h("div", { class: "card-actions" });
  if (locked) actions.append(h("span", { class: "lock", title: S.locked, html: icon("lock") }));
  if (opts.doButton) {
    const b = h("button", { class: "btn btn-small", type: "button", "data-ev": "decide:do" }, S.doIt);
    b.addEventListener("click", () => act(t, { op: "move", to: "tomorrow" }, "decide"));
    actions.append(b);
  }
  if (opts.todayButton && !locked) {
    const b = h("button", { class: "btn btn-small", type: "button", "data-ev": "card:today", "aria-label": `${S.moveToday}: ${t.title}` }, S.moveToday);
    b.addEventListener("click", () => act(t, { op: "move", to: "today" }, "button"));
    actions.append(b);
  }
  const menuBtn = h("button", { class: "icon-btn", type: "button", "aria-label": `${S.menu}: ${t.title}`, "aria-haspopup": "dialog", "data-ev": "card:menu", html: icon("more") });
  menuBtn.addEventListener("click", () => openMenu(t, menuBtn));
  actions.append(menuBtn);
  li.append(check, body, actions);
  if (!locked && opts.drag) li.prepend(h("span", { class: "grip", "aria-hidden": "true", title: "Arrastrar", html: icon("grip") }));
  return li;
}

function fillList(ul, list, opts = {}) {
  ul.replaceChildren(...list.map((t) => card(t, opts)));
  if (opts.empty && !list.length) ul.append(h("li", { class: "empty" }, opts.empty));
}

// --- Arrastrar (SPEC §8.3) --------------------------------------------------------------------------

const coarse = () => window.matchMedia && window.matchMedia("(pointer: coarse)").matches;

function endPress() {
  if (!app.pressing) return;
  app.pressing = false;
  if (!app.dragging && app.renderAfterDrag) {
    app.renderAfterDrag = false;
    setTimeout(renderScreen, 0);
  }
}

function makeSortable(ul, col) {
  if (!Sortable || ul._sortable) return;
  ul.dataset.col = col;
  // SortableJS elige la tarjeta al pulsar, pero no avisa hasta pasado el retardo:
  // desde la pulsación no se repinta la lista.
  ul.addEventListener("pointerdown", (e) => { if (e.target.closest(".card")) app.pressing = true; });
  if (!app.pressListeners) {
    app.pressListeners = true;
    for (const t of ["pointerup", "pointercancel"]) document.addEventListener(t, () => setTimeout(endPress, 0));
  }
  ul._sortable = Sortable.create(ul, {
    group: "tasks",
    animation: 150,
    forceFallback: true,
    fallbackOnBody: true,
    delay: 220,
    delayOnTouchOnly: true,
    touchStartThreshold: 6,
    filter: ".locked, .empty, button",
    preventOnFilter: false,
    draggable: ".card:not(.locked)",
    // En táctil se arrastra desde el asa (no desplaza la página); con ratón, desde toda la tarjeta.
    handle: coarse() ? ".grip" : undefined,
    ghostClass: "drag-ghost",
    chosenClass: "drag-chosen",
    onChoose: () => { app.dragging = true; },
    onUnchoose: () => {
      app.dragging = false;
      if (app.renderAfterDrag) {
        app.renderAfterDrag = false;
        setTimeout(renderScreen, 0);
      }
    },
    onEnd: (evt) => {
      app.dragging = false;
      const id = evt.item.dataset.id;
      const from = evt.from.dataset.col;
      const to = evt.to.dataset.col;
      track("drag_end", { from, to });
      if (from === to || !id) {
        renderScreen();
        return;
      }
      const t = tasks().find((x) => x.id === id);
      if (t) act(t, { op: "move", to }, "drag");
      else renderScreen();
    },
  });
}

// --- Menú de tarjeta y diálogos ------------------------------------------------------------------------

function dialog(title, content, { onClose, sheet = true } = {}) {
  const dlg = h("dialog", { class: "dialog" + (sheet ? " sheet" : ""), "aria-label": title });
  const head = h("div", { class: "dialog-head" }, h("h2", { class: "dialog-title" }, title));
  const x = h("button", { class: "icon-btn", type: "button", "aria-label": S.close, "data-ev": "dialog:close", html: icon("x") });
  x.addEventListener("click", () => dlg.close());
  head.append(x);
  dlg.append(head, content);
  dlg.addEventListener("close", () => {
    dlg.remove();
    if (onClose) onClose();
  });
  dlg.addEventListener("click", (e) => {
    if (e.target === dlg) dlg.close(); // clic en el fondo
  });
  document.body.append(dlg);
  dlg.showModal();
  return dlg;
}

function openMenu(t, opener) {
  const locked = isLocked(t);
  const done = t.status === "completed";
  const items = [];
  const item = (label, ev, fn, cls = "") => {
    const b = h("button", { class: "menu-item " + cls, type: "button", "data-ev": "menu:" + ev }, label);
    b.addEventListener("click", fn);
    items.push(b);
    return b;
  };
  let dlg;
  const run = (body, via = "menu") => {
    dlg.close();
    act(t, body, via);
  };
  if (!locked) item(S.edit, "edit", () => { dlg.close(); editDialog(t); });
  item(done ? S.reopen : S.markDone, done ? "reopen" : "done", () => run({ op: "complete", done: !done }));
  if (!locked) {
    const col = column(t);
    if (col !== "today") item(S.moveToday, "today", () => run({ op: "move", to: "today" }));
    if (col !== "tomorrow") item(app.board.next_label, "tomorrow", () => run({ op: "move", to: "tomorrow" }));
    if (col !== "waiting") item(S.moveWaiting, "waiting", () => run({ op: "move", to: "waiting" }));
    if (t.mit_of !== app.board.today) item(S.mitToday, "mit-today", () => run({ op: "mit", date: app.board.today }));
    if (t.mit_of !== app.board.next) item(S.mitFor(app.board.next_label), "mit-next", () => run({ op: "mit", date: app.board.next }));
    if (t.mit_of) item(S.unmit, "unmit", () => run({ op: "unmit" }));
    item(S.schedule, "schedule", () => { dlg.close(); dateDialog(t, "schedule"); });
    item(S.delegate, "delegate", () => { dlg.close(); dateDialog(t, "delegate"); });
    let armed = false;
    const del = item(S.del, "delete", () => {
      if (!armed) {
        armed = true;
        del.textContent = S.delConfirm;
        del.classList.add("armed");
        return;
      }
      run({ op: "delete" });
    }, "danger");
  }
  const list = h("div", { class: "menu", role: "group" }, items);
  dlg = dialog(t.title, list, {
    onClose: () => {
      if (!app.focus) {
        const again = document.querySelector(`[data-id="${CSS.escape(t.id)}"] [data-ev="card:menu"]`);
        (again || opener).focus();
      }
    },
  });
  items[0] && items[0].focus();
}

function field(label, input) {
  const id = input.id || "f-" + Math.random().toString(36).slice(2, 8);
  input.id = id;
  return h("div", { class: "field" }, h("label", { for: id }, label), input);
}

function formDialog(title, fields, onSubmit, submitLabel = S.save) {
  const err = h("p", { class: "field-error", role: "alert", hidden: true });
  const form = h("form", { class: "form", novalidate: true }, fields, err,
    h("div", { class: "form-actions" },
      h("button", { class: "btn", type: "button", "data-ev": "form:cancel", onclick: () => dlg.close() }, S.cancel),
      h("button", { class: "btn btn-primary", type: "submit", "data-ev": "form:save" }, submitLabel)));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const msg = onSubmit();
    if (msg) {
      err.textContent = msg;
      err.hidden = false;
      return;
    }
    dlg.close();
  });
  const dlg = dialog(title, form);
  const first = form.querySelector("input, select, textarea");
  if (first) first.focus();
  return dlg;
}

function editDialog(t) {
  const title = h("input", { type: "text", value: t.title, maxlength: 500, required: true, autocomplete: "off" });
  const due = h("input", { type: "date", value: t.due || "" });
  rememberFocus(t.id);
  formDialog(S.edit.replace("…", ""), [field(S.title, title), field(S.dueDate, due)], () => {
    const v = title.value.trim();
    if (!v) return S.invalid;
    act(t, { op: "edit", title: v, due: due.value || null }, "menu", { undo: false });
    return null;
  });
}

function dateDialog(t, kind) {
  const date = h("input", { type: "date", value: kind === "delegate" ? (t.follow_up || addDays(app.board.today, 7)) : (t.due || app.board.next), required: true });
  const fields = [];
  let name;
  if (kind === "delegate") {
    name = h("input", { type: "text", value: t.delegated_to || "", maxlength: 100, required: true, autocomplete: "off" });
    fields.push(field(S.person, name));
  }
  fields.push(field(kind === "delegate" ? S.followUp : S.date, date));
  rememberFocus(t.id);
  formDialog(kind === "delegate" ? S.delegate.replace("…", "") : S.schedule.replace("…", ""), fields, () => {
    if (!date.value) return S.invalid;
    if (kind === "delegate") {
      const who = name.value.trim();
      if (!who) return S.invalid;
      act(t, { op: "delegate", name: who, date: date.value }, "menu");
    } else act(t, { op: "schedule", date: date.value }, "menu");
    return null;
  });
}

// --- Pantalla Hoy ---------------------------------------------------------------------------------------

function collapsible(key, defaultOpen, onToggle) {
  const d = h("details", { class: "collapsible", "data-key": key });
  const stored = store.get("open:" + key, null);
  d.open = stored === null ? defaultOpen : stored;
  const sum = h("summary", { "data-ev": "fold:" + key }, h("span", { class: "sum-text" }), h("span", { class: "chev", html: icon("chevron") }));
  d.append(sum);
  d.addEventListener("toggle", () => {
    store.set("open:" + key, d.open);
    if (onToggle) onToggle(d.open);
  });
  return d;
}

function todaySkeleton() {
  const main = $("#main");
  const head = h("header", { class: "screen-head" },
    h("div", {}, h("h1", { class: "screen-title" }, S.today), h("p", { class: "screen-sub", id: "today-date" })),
    h("button", { class: "btn btn-primary", type: "button", id: "close-btn", "data-ev": "close:open" }, S.closeDay));
  head.querySelector("#close-btn").addEventListener("click", openClose);

  const carried = h("div", { id: "carried" });
  const mit = h("section", { class: "block", "aria-labelledby": "h-mit" }, h("h2", { id: "h-mit", class: "label" }, S.mit), h("ul", { id: "mit-list", class: "list" }));
  const starter = h("section", { class: "block", id: "starter", "aria-labelledby": "h-start" }, h("h2", { id: "h-start", class: "label" }, S.getStarted), h("ul", { id: "starter-list", class: "list" }));
  const decide = h("section", { class: "block", id: "decide", "aria-labelledby": "h-decide" }, h("h2", { id: "h-decide", class: "label", html: icon("warn") + `<span>${S.decide}</span>` }), h("ul", { id: "decide-list", class: "list" }));
  const sched = h("section", { class: "block", id: "sched", "aria-labelledby": "h-sched" }, h("h2", { id: "h-sched", class: "label" }, S.scheduledToday), h("ul", { id: "sched-list", class: "list" }));
  const rest = h("section", { class: "block", "aria-labelledby": "h-rest" }, h("h2", { id: "h-rest", class: "label" }, S.today), h("ul", { id: "today-list", class: "list dnd" }));

  const input = h("input", { type: "text", id: "quick-input", maxlength: 500, autocomplete: "off", enterkeyhint: "done", placeholder: S.quickAddPlaceholder, "aria-label": S.quickAddLabel, "data-ev": "quick:input" });
  const todayBtn = h("button", { class: "btn", type: "button", id: "quick-today", "data-ev": "quick:today" }, S.addToday);
  const quick = h("form", { class: "quick", id: "quick", "aria-label": S.quickAddLabel }, input, todayBtn);
  const submit = (to) => {
    const v = input.value.trim();
    if (!v) return;
    input.value = ""; // antes de repintar
    input.focus();
    create(to ? { title: v, to } : { title: v }, "quick");
  };
  quick.addEventListener("submit", (e) => { e.preventDefault(); submit(null); });
  todayBtn.addEventListener("click", () => submit("today"));

  const deleg = collapsible("delegated", false);
  deleg.append(h("ul", { id: "deleg-list", class: "list" }));
  const waiting = collapsible("waiting", true);
  waiting.append(h("ul", { id: "waiting-list", class: "list dnd" }));
  const done = collapsible("done", false, (open) => { if (open) loadDone(); });
  done.append(h("ul", { id: "done-list", class: "list" }));

  const mainCol = h("div", { class: "col-main" }, carried, mit, starter, sched, rest);
  const side = h("aside", { class: "col-side" }, decide, quick);
  const lower = h("div", { class: "col-lower" }, deleg, waiting, done);
  const grid = h("div", { class: "today-grid" }, mainCol, side, lower);
  main.replaceChildren(head, grid);
  // En móvil, el orden visual sigue SPEC §4: Decidir tras «Para empezar» y añadir rápido tras Hoy (CSS order).
  makeSortable($("#today-list"), "today");
  makeSortable($("#waiting-list"), "waiting");
  app.skeleton = "today";
}

async function loadDone() {
  try {
    app.done = await request("GET", "/api/done");
  } catch {
    app.done = null;
  }
  if (app.tab === "today") renderToday();
}

function renderToday() {
  if (app.skeleton !== "today") todaySkeleton();
  const b = app.board;
  const today = b.today;
  const all = tasks();
  $("#today-date").textContent = fmtLongDate(today) + (b.closed ? ` · ${S.dayClosed}` : "");

  // Aviso «No cerraste el día anterior»
  const carriedBox = $("#carried");
  const dismissed = store.get("carried-dismissed", null) === today;
  const carriedTasks = (b.carried || []).map((id) => all.find((t) => t.id === id)).filter((t) => t && ["waiting", "delegated"].includes(column(t)));
  if (carriedTasks.length && !dismissed) {
    const bring = h("button", { class: "btn btn-primary btn-small", type: "button", "data-ev": "carried:bring" }, S.bringToday);
    const leave = h("button", { class: "btn btn-small", type: "button", "data-ev": "carried:leave" }, S.leaveWaiting);
    bring.addEventListener("click", () => carriedTasks.forEach((t) => act(t, { op: "move", to: "today" }, "carried")));
    leave.addEventListener("click", () => { store.set("carried-dismissed", today); renderToday(); });
    carriedBox.replaceChildren(h("div", { class: "banner", role: "status" },
      h("div", {}, h("strong", {}, S.carriedTitle), h("p", {}, S.carriedBody(carriedTasks.length))),
      h("div", { class: "banner-actions" }, bring, leave)));
  } else carriedBox.replaceChildren();

  const inToday = all.filter((t) => column(t) === "today").sort(byOrder);
  const sec = (s) => inToday.filter((t) => section(t, today) === s);
  const mits = sec("mit");
  const mitList = $("#mit-list");
  if (mits.length) fillList(mitList, mits);
  else mitList.replaceChildren(h("li", { class: "mit-slot" }, S.chooseMit));

  const pendingToday = inToday.filter((t) => t.status !== "completed");
  const waiting = sortWaiting(all.filter((t) => column(t) === "waiting"));
  const starter = $("#starter");
  const showStarter = !pendingToday.length && !b.closed;
  starter.hidden = !showStarter;
  if (showStarter) fillList($("#starter-list"), waiting.filter((t) => !isScheduled(t, today)).slice(0, 3), { todayButton: true, compact: true });

  const decide = waiting.filter((t) => t.decidir);
  $("#decide").hidden = !decide.length;
  fillList($("#decide-list"), decide, { doButton: true, showDecide: true, compact: true });

  const sched = sec("scheduled");
  $("#sched").hidden = !sched.length;
  fillList($("#sched-list"), sched);
  fillList($("#today-list"), [...sec("rest"), ...sec("done")], { empty: S.emptyToday, drag: true });

  // Delegadas y agendadas
  const delegated = all.filter((t) => column(t) === "delegated").sort((a, c) => (a.follow_up || "").localeCompare(c.follow_up || ""));
  const scheduled = waiting.filter((t) => isScheduled(t, today)).sort((a, c) => a.due.localeCompare(c.due));
  const ds = [...delegated, ...scheduled];
  const nextDate = ds.map((t) => (column(t) === "delegated" ? t.follow_up : t.due)).filter(Boolean).sort()[0];
  $('details[data-key="delegated"] .sum-text').textContent =
    `${S.delegatedScheduled} · ${ds.length}` + (nextDate ? ` · ${S.next}: ${fmtDate(nextDate)}` : "");
  fillList($("#deleg-list"), ds, { compact: true });

  // En espera (sin agendadas)
  const waitingOnly = waiting.filter((t) => !isScheduled(t, today));
  const monday = mondayOf(today);
  const thisWeek = waitingOnly.filter((t) => (t.waiting_since || (t.created || "").slice(0, 10)) >= monday).length;
  $('details[data-key="waiting"] .sum-text').textContent = `${S.waiting} · ${waitingOnly.length} · +${thisWeek} ${S.thisWeek}`;
  fillList($("#waiting-list"), waitingOnly, { todayButton: true, empty: S.emptyWaiting, drag: true });
  const wd = $('details[data-key="waiting"]');
  if (store.get("open:waiting", null) === null) wd.open = waitingOnly.length <= 8;

  const doneBox = $("#done-list");
  const doneDetails = $('details[data-key="done"]');
  const doneTasks = app.done ? app.done.tasks : [];
  doneDetails.querySelector(".sum-text").textContent = `${S.doneThisWeek}` + (app.done ? ` · ${doneTasks.length}` : "");
  if (doneDetails.open) {
    doneBox.replaceChildren(...doneTasks.map((t) => h("li", { class: "done-row" },
      h("span", { class: "done-date" }, fmtDate(t.completed_on)), h("span", {}, t.title))));
  }
}

function sortWaiting(list) {
  const today = app.board.today;
  return list.slice().sort((a, b) => {
    const ga = isScheduled(a, today) ? 2 : a.decidir ? 0 : 1;
    const gb = isScheduled(b, today) ? 2 : b.decidir ? 0 : 1;
    if (ga !== gb) return ga - gb;
    return a._order - b._order;
  });
}

// --- Pantalla Mañana ----------------------------------------------------------------------------------------

function renderTomorrow() {
  const b = app.board;
  const all = tasks();
  const list = all.filter((t) => column(t) === "tomorrow").sort(byOrder);
  const mit = list.filter((t) => t.mit_of === b.next);
  const rest = list.filter((t) => t.mit_of !== b.next);
  if (app.skeleton !== "tomorrow") {
    $("#main").replaceChildren(
      h("header", { class: "screen-head" }, h("div", {}, h("h1", { class: "screen-title", id: "tm-title" }), h("p", { class: "screen-sub", id: "tm-sub" }))),
      h("section", { class: "block" }, h("h2", { class: "label" }, S.mit), h("ul", { id: "tm-mit", class: "list" })),
      h("section", { class: "block" }, h("h2", { class: "label" }, b.next_label), h("ul", { id: "tm-list", class: "list" })));
    app.skeleton = "tomorrow";
  }
  $("#tm-title").textContent = b.next_label;
  $("#tm-sub").textContent = fmtLongDate(b.next) + (b.closed ? ` · ${S.dayClosed}` : "");
  if (mit.length) fillList($("#tm-mit"), mit);
  else $("#tm-mit").replaceChildren(h("li", { class: "mit-slot" }, S.chooseMit));
  fillList($("#tm-list"), rest, { empty: S.emptyTomorrow });
}

// --- Cerrar el día (SPEC §6) -----------------------------------------------------------------------------------

async function openClose() {
  if (app.close) return;
  const btn = $("#close-btn");
  if (btn) btn.disabled = true;
  try {
    await sync.flushAll();
    const b = await request("POST", "/api/close/start", { date: app.board.today });
    app.board = b;
    app.close = { step: 1, started: Date.now(), choices: new Map(), mit: null, actions: 0, finished: false };
    track("close_open", {});
    go("close");
  } catch (e) {
    if (e.status === 409) {
      showNotice(S.dayChanged);
      await loadBoard();
      go("today");
    } else showNotice(S.storeDown);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/** Destino de cada tarea en el cierre: el elegido o el de por defecto. */
function closeTarget(t) {
  const c = app.close.choices.get(t.id);
  if (c) return c;
  const col = column(t);
  if (col === "today") return isLocked(t) ? "delegated" : "waiting";
  return col;
}

function closeChoose(t, to) {
  app.close.choices.set(t.id, to);
  app.close.actions++;
  track("action", { op: "close_pick", via: "close", to });
  renderClose();
}

function renderClose() {
  const b = app.board;
  const c = app.close;
  if (!c) return go("today");
  const all = tasks();
  const leftover = all.filter((t) => column(t) === "today" && t.status !== "completed").sort(byOrder);
  const tomorrow = all.filter((t) => closeTarget(t) === "tomorrow").sort(byOrder);
  const waiting = sortWaiting(all.filter((t) => column(t) === "waiting" || column(t) === "tomorrow"))
    .filter((t) => closeTarget(t) === "waiting" && column(t) !== "today");
  const main = $("#main");
  app.skeleton = "close";
  const desktop = isDesktop();

  if (c.finished) {
    main.replaceChildren(h("section", { class: "close-final" },
      h("h1", { class: "screen-title" }, S.closeDone), h("p", {}, S.closeDoneBody), weekMits(),
      h("button", { class: "btn btn-primary", type: "button", "data-ev": "close:finish", onclick: () => { app.close = null; go("today"); } }, S.today)));
    return;
  }

  const seg = (t) => {
    const cur = closeTarget(t);
    const opts = [["tomorrow", b.next_label], ["waiting", S.closeWaiting], ["delete", S.closeDelete]];
    if (isLocked(t)) return h("span", { class: "tag", html: icon("lock") + `<span>${S.delegatedScheduled}</span>` });
    return h("div", { class: "seg", role: "radiogroup", "aria-label": t.title },
      opts.map(([v, label]) => {
        const btn = h("button", { type: "button", role: "radio", class: "seg-btn" + (v === "delete" ? " danger" : ""), "aria-checked": cur === v ? "true" : "false", "data-ev": "close:pick-" + v }, label);
        btn.addEventListener("click", () => closeChoose(t, v));
        return btn;
      }));
  };
  const row = (t, extra) => h("li", { class: "close-row", "data-id": t.id, tabindex: "-1" }, h("span", { class: "card-title" }, t.title), extra);

  const mitPick = (t) => {
    const on = (c.mit || (b.tasks.find((x) => x.mit_of === b.next) || {}).id) === t.id;
    const btn = h("button", { type: "button", class: "icon-btn star" + (on ? " on" : ""), "aria-pressed": on ? "true" : "false", "aria-label": `${S.tomorrowMit}: ${t.title}`, "data-ev": "close:mit", html: icon("star") });
    btn.addEventListener("click", () => { c.mit = t.id; c.actions++; renderClose(); });
    return btn;
  };
  const toWaitingBtn = (t) => {
    const btn = h("button", { type: "button", class: "btn btn-small", "data-ev": "close:to-waiting" }, S.closeWaiting);
    btn.addEventListener("click", () => closeChoose(t, "waiting"));
    return btn;
  };
  const toTomorrowBtn = (t) => {
    const btn = h("button", { type: "button", class: "btn btn-small", "data-ev": "close:to-tomorrow" }, b.next_label);
    btn.addEventListener("click", () => closeChoose(t, "tomorrow"));
    return btn;
  };

  const step1 = h("section", { class: "close-col", "aria-labelledby": "cl1" },
    h("h2", { id: "cl1", class: "label" }, S.closeLeft),
    leftover.length
      ? h("ul", { class: "list close-list", id: "close-left", "data-col": "waiting" }, leftover.filter((t) => !desktop || !["tomorrow", "delete"].includes(closeTarget(t))).map((t) => row(t, seg(t))))
      : h("p", { class: "empty" }, S.closeNothing));
  const mitTask = tomorrow.find((t) => (c.mit ? t.id === c.mit : t.mit_of === b.next));
  const step2 = h("section", { class: "close-col", "aria-labelledby": "cl2" },
    h("h2", { id: "cl2", class: "label" }, b.next_label === S.closeTomorrow ? S.closeTomorrow : `${S.closeTomorrow} · ${b.next_label}`),
    h("div", { class: "mit-slot" + (mitTask ? " filled" : "") }, mitTask ? `${S.tomorrowMit}: ${mitTask.title}` : S.chooseMit),
    h("ul", { class: "list close-list", id: "close-tomorrow", "data-col": "tomorrow" }, tomorrow.map((t) => row(t, h("div", { class: "row-actions" }, mitPick(t), toWaitingBtn(t))))));
  const waitingFold = h("details", { class: "collapsible", open: desktop });
  waitingFold.append(h("summary", { "data-ev": "close:fold-waiting" }, h("span", { class: "sum-text" }, `${S.closeWaiting} · ${waiting.length}`), h("span", { class: "chev", html: icon("chevron") })),
    h("ul", { class: "list close-list", id: "close-waiting", "data-col": "waiting" }, waiting.map((t) => row(t, toTomorrowBtn(t)))));
  const step3 = h("section", { class: "close-col close-confirm" },
    h("h2", { class: "label" }, S.closeWeek), weekMits());

  const confirm = h("button", { class: "btn btn-primary", type: "button", id: "close-confirm", "data-ev": "close:confirm" }, S.closeConfirm);
  confirm.addEventListener("click", doClose);
  const cancel = h("button", { class: "btn", type: "button", "data-ev": "close:cancel" }, S.cancel);
  cancel.addEventListener("click", () => go("today"));

  if (desktop) {
    const toDelete = leftover.filter((t) => closeTarget(t) === "delete");
    const delZone = h("div", { class: "del-zone-wrap" },
      h("div", { class: "del-label", html: icon("trash") + `<span>${S.closeDelete}${toDelete.length ? " · " + toDelete.length : ""}</span>` }),
      h("ul", { class: "list close-list del-zone", id: "close-delete", "data-col": "delete" }, toDelete.map((t) => row(t, seg(t)))));
    main.replaceChildren(
      h("header", { class: "screen-head" }, h("h1", { class: "screen-title" }, S.closeDay), h("div", { class: "head-actions" }, cancel, confirm)),
      h("div", { class: "close-grid" }, step1, step2, h("div", { class: "close-col" }, waitingFold, delZone)),
      step3);
    for (const id of ["close-left", "close-tomorrow", "close-waiting", "close-delete"]) {
      const el = document.getElementById(id);
      if (!el || !Sortable) continue;
      Sortable.create(el, {
        group: "close", forceFallback: true, fallbackOnBody: true, animation: 120, draggable: ".close-row",
        emptyInsertThreshold: 24,
        filter: "button", preventOnFilter: false,
        onChoose: () => { app.dragging = true; },
        onUnchoose: () => { app.dragging = false; },
        onEnd: (evt) => {
          app.dragging = false;
          const id2 = evt.item.dataset.id;
          const to = evt.to.dataset.col;
          const t = all.find((x) => x.id === id2);
          track("drag_end", { from: evt.from.dataset.col, to, scr: "close" });
          if (t && evt.from !== evt.to) closeChoose(t, to);
          else renderClose();
        },
      });
    }
    return;
  }
  // Móvil: 3 pasos
  const steps = h("ol", { class: "steps", "aria-label": S.closeDay },
    S.closeSteps.map((label, i) => h("li", { class: i + 1 === c.step ? "on" : "", "aria-current": i + 1 === c.step ? "step" : "false" }, label)));
  const back = h("button", { class: "btn", type: "button", "data-ev": "close:back" }, S.closeBack);
  back.addEventListener("click", () => { c.step = Math.max(1, c.step - 1); renderClose(); });
  const next = h("button", { class: "btn btn-primary", type: "button", "data-ev": "close:next" }, S.closeNext);
  next.addEventListener("click", () => { c.step++; track("close_step", { step: c.step }); renderClose(); $("#main").focus(); });
  const body = c.step === 1 ? step1 : c.step === 2 ? h("div", {}, step2, waitingFold) : step3;
  main.replaceChildren(
    h("header", { class: "screen-head" }, h("h1", { class: "screen-title" }, S.closeDay), cancel),
    steps, body,
    h("div", { class: "step-actions" }, c.step > 1 ? back : h("span"), c.step < 3 ? next : confirm));
}

function weekMits() {
  const b = app.board;
  return h("ul", { class: "week-mits" }, (b.week || []).map((d) => {
    const ok = d.mit && d.mit.done;
    return h("li", { class: ok ? "ok" : "" },
      h("span", { class: "wm-day" }, S.weekdays[weekday(d.date)].slice(0, 3)),
      h("span", { class: "wm-mark", html: ok ? icon("check") : "" }),
      h("span", { class: "wm-title" }, d.mit ? d.mit.title : "—"));
  }));
}

async function doClose() {
  const c = app.close;
  const b = app.board;
  const btn = $("#close-confirm");
  if (btn) btn.disabled = true;
  try {
    await sync.flushAll();
    const all = tasks();
    for (const t of all) {
      const to = c.choices.get(t.id);
      if (!to) continue;
      const col = column(t);
      if (to === "delete") await request("POST", `/api/tasks/${t.id}`, { op: "delete" });
      else if (to === "tomorrow" && col !== "tomorrow") await request("POST", `/api/tasks/${t.id}`, { op: "move", to: "tomorrow" });
      else if (to === "waiting" && col === "tomorrow") await request("POST", `/api/tasks/${t.id}`, { op: "move", to: "waiting" });
    }
    if (c.mit) await request("POST", `/api/tasks/${c.mit}`, { op: "mit", date: b.next });
    app.board = await request("POST", "/api/close", { date: b.today });
    c.finished = true;
    track("close_done", { dur_ms: Date.now() - c.started, actions: c.actions });
    renderClose();
    $("#main").focus();
  } catch (e) {
    if (e.status === 409) {
      showNotice(S.dayChanged);
      app.close = null;
      await loadBoard();
      go("today");
    } else {
      showNotice(S.storeDown);
      await loadBoard();
      if (btn) btn.disabled = false;
    }
  }
}

// --- Inbox ---------------------------------------------------------------------------------------------------

function renderInbox() {
  const main = $("#main");
  const data = app.inbox;
  if (app.skeleton !== "inbox") {
    const title = h("input", { type: "text", maxlength: 500, autocomplete: "off", id: "note-title", "data-ev": "inbox:capture-title" });
    const notes = h("textarea", { rows: 2, maxlength: 10000, id: "note-notes" });
    const capture = h("form", { class: "form capture", id: "capture" }, field(S.title, title), field(S.inboxNotes, notes),
      h("div", { class: "form-actions" }, h("button", { class: "btn btn-primary", type: "submit", "data-ev": "inbox:capture" }, S.add)));
    capture.addEventListener("submit", async (e) => {
      e.preventDefault();
      const v = title.value.trim();
      if (!v) return;
      try {
        const n = await request("POST", "/api/inbox", { title: v, notes: notes.value.trim() || null });
        title.value = "";
        notes.value = "";
        app.inboxSel = n.id;
        loadInbox();
      } catch {
        showNotice(S.saveFailed);
      }
    });
    main.replaceChildren(
      h("header", { class: "screen-head" }, h("h1", { class: "screen-title" }, S.tabs.inbox)),
      h("div", { class: "inbox-grid" },
        h("div", { class: "inbox-left" }, h("details", { class: "collapsible", id: "capture-fold" },
          h("summary", { "data-ev": "fold:capture" }, h("span", { class: "sum-text" }, S.inboxCapture), h("span", { class: "chev", html: icon("chevron") })), capture),
        h("ul", { class: "list notes", id: "notes" })),
        h("div", { class: "inbox-right", id: "note-detail" })));
    app.skeleton = "inbox";
  }
  if (!data) return;
  const list = $("#notes");
  list.replaceChildren(...data.notes.map((n) => {
    const b = h("button", { type: "button", class: "note" + (n.id === app.inboxSel ? " on" : ""), "data-ev": "inbox:note", "aria-current": n.id === app.inboxSel ? "true" : "false" },
      h("span", { class: "note-title" }, n.title), h("span", { class: "note-meta" }, n.tasks.length ? `${n.tasks.length} · ${S.inboxTasks.toLowerCase()}` : ""));
    b.addEventListener("click", () => {
      app.inboxSel = n.id;
      renderInbox();
      if (!isDesktop()) noteSheet(n);
    });
    return h("li", {}, b);
  }));
  if (!data.notes.length) list.append(h("li", { class: "empty" }, S.inboxEmpty));
  const sel = data.notes.find((n) => n.id === app.inboxSel);
  const detail = $("#note-detail");
  if (isDesktop()) detail.replaceChildren(sel ? noteDetail(sel) : h("p", { class: "empty" }, S.inboxPick));
  else detail.replaceChildren();
}

function noteDetail(n) {
  const title = h("input", { type: "text", maxlength: 500, autocomplete: "off", required: true, "data-ev": "inbox:task-title" });
  const due = h("input", { type: "date" });
  const effort = h("select", {}, h("option", { value: "" }, S.none), ...["S", "M", "L"].map((e) => h("option", { value: e }, e)));
  const err = h("p", { class: "field-error", role: "alert", hidden: true });
  const form = h("form", { class: "form", novalidate: true }, field(S.title, title), field(S.dueDate, due), field(S.effort, effort), err,
    h("div", { class: "form-actions" }, h("button", { class: "btn btn-primary", type: "submit", "data-ev": "inbox:create" }, S.inboxToTask)));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const v = title.value.trim();
    if (!v) {
      err.textContent = S.invalid;
      err.hidden = false;
      title.focus();
      return;
    }
    create({ title: v, due: due.value || undefined, effort: effort.value || undefined, inbox_id: n.id }, "inbox");
    n.tasks.push({ id: "tmp", title: v, status: "not_started", col: "waiting" });
    title.value = "";
    due.value = "";
    effort.value = "";
    err.hidden = true;
    const dlg = form.closest("dialog");
    if (dlg) dlg.close();
    else renderInbox();
  });
  return h("article", { class: "note-detail" },
    h("h2", { class: "note-h" }, n.title),
    n.notes ? h("p", { class: "note-text" }, n.notes) : null,
    n.tasks.length ? h("div", {}, h("h3", { class: "label" }, S.inboxTasks), h("ul", { class: "note-tasks" }, n.tasks.map((t) => h("li", {}, t.title)))) : null,
    form);
}

function noteSheet(n) {
  dialog(n.title, noteDetail(n), { onClose: () => renderInbox() });
}

// --- Historial (SPEC §8.1) ---------------------------------------------------------------------------------------

function renderHistory() {
  const main = $("#main");
  const weeks = store.get("history-weeks", 4) === 2 ? 2 : 4;
  const toggle = h("div", { class: "seg", role: "radiogroup", "aria-label": S.historyTitle }, [4, 2].map((n) => {
    const b = h("button", { type: "button", role: "radio", class: "seg-btn", "aria-checked": n === weeks ? "true" : "false", "data-ev": "history:weeks-" + n }, S.weeks(n));
    b.addEventListener("click", () => { store.set("history-weeks", n); loadHistory(); });
    return b;
  }));
  const head = h("header", { class: "screen-head" }, h("h1", { class: "screen-title" }, S.historyTitle), toggle);
  app.skeleton = "history";
  const hist = app.history;
  if (!hist) {
    main.replaceChildren(head);
    return;
  }
  const today = hist.today;
  const cell = (d) => {
    const items = [];
    for (const t of d.tasks) {
      items.push(h("li", { class: "h-done" + (t.mit ? " h-mit" : "") }, h("span", { class: "h-mark", html: icon("check") }),
        h("span", {}, t.title), t.mit ? h("span", { class: "tag tag-accent" }, S.mit) : null,
        t.weekend ? h("span", { class: "tag" }, S.weekdays[weekday(t.day)].slice(0, 3).toLowerCase()) : null));
    }
    for (const u of d.upcoming) {
      const label = u.kind === "today" ? S.pending : u.kind === "delegated" ? `${S.delegatedTo(u.who || "")}` : "";
      items.push(h("li", { class: "h-up" }, h("span", { class: "h-arrow", html: icon("arrow") }), h("em", {}, u.title), label ? h("span", { class: "tag" }, label) : null));
    }
    return h("div", { class: "h-cell" + (d.date === today ? " today" : "") + (d.off ? " off" : "") + (d.future ? " future" : "") },
      h("div", { class: "h-date" }, fmtDate(d.date)), items.length ? h("ul", { class: "h-items" }, items) : h("p", { class: "empty" }, S.historyEmpty));
  };
  const byWeek = new Map();
  for (const d of hist.days) {
    const m = mondayOf(d.date);
    if (!byWeek.has(m)) byWeek.set(m, []);
    byWeek.get(m).push(d);
  }
  const thisMonday = mondayOf(today);
  const weeksDesc = Array.from(byWeek.keys()).sort().reverse();
  let content;
  if (isDesktop()) {
    content = h("div", { class: "h-grid" }, weeksDesc.map((m) =>
      h("section", { class: "h-week" + (m > thisMonday ? " upcoming" : "") },
        h("h2", { class: "label" }, m > thisMonday ? S.upcoming : `${fmtDayMonth(m)} – ${fmtDayMonth(addDays(m, 4))}`),
        h("div", { class: "h-row" }, byWeek.get(m).map(cell)))));
  } else {
    const future = hist.days.filter((d) => d.date > today && d.upcoming.length);
    // En móvil, los días pasados sin nada no aportan: solo se ven hoy y los que tienen algo.
    const past = hist.days.filter((d) => d.date <= today && (d.date === today || d.tasks.length || d.upcoming.length)).reverse();
    content = h("div", { class: "h-list" },
      h("section", { class: "h-week upcoming" }, h("h2", { class: "label" }, S.upcoming), future.length ? future.map(cell) : h("p", { class: "empty" }, S.historyEmpty)),
      h("section", { class: "h-week" }, past.map(cell)));
  }
  const dragged = hist.dragged.length
    ? h("section", { class: "block" }, h("h2", { class: "label" }, S.dragged), h("ul", { class: "list dragged" }, hist.dragged.map((t) => h("li", { class: "dragged-row" }, h("span", {}, t.title), h("span", { class: "tag tag-warn" }, S.times(t.postponed))))))
    : null;
  main.replaceChildren(head, content, dragged);
}

// --- Ajustes ----------------------------------------------------------------------------------------------------------

function applyTheme() {
  const t = store.get("theme", "auto");
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
  const meta = $('meta[name="theme-color"]:not([media])');
  if (meta) meta.content = getComputedStyle(document.body).getPropertyValue("--bg").trim() || "#F7F7F8";
}

function renderSettings() {
  const main = $("#main");
  app.skeleton = "settings";
  const data = app.settings;
  const theme = store.get("theme", "auto");
  const themeSeg = h("div", { class: "seg", role: "radiogroup", "aria-label": S.theme }, [["auto", S.themeAuto], ["light", S.themeLight], ["dark", S.themeDark]].map(([v, label]) => {
    const b = h("button", { type: "button", role: "radio", class: "seg-btn", "aria-checked": v === theme ? "true" : "false", "data-ev": "settings:theme-" + v }, label);
    b.addEventListener("click", () => { store.set("theme", v); applyTheme(); renderSettings(); });
    return b;
  }));
  const head = h("header", { class: "screen-head" }, h("h1", { class: "screen-title" }, S.settingsTitle));
  if (!data) {
    main.replaceChildren(head, h("section", { class: "block" }, h("h2", { class: "label" }, S.theme), themeSeg));
    return;
  }
  const draft = app.settingsDraft || (app.settingsDraft = JSON.parse(JSON.stringify(data.settings)));
  const zones = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [draft.tz];
  if (!zones.includes(draft.tz)) zones.unshift(draft.tz);
  const tz = h("select", { "data-ev": "settings:tz" }, zones.map((z) => h("option", { value: z, selected: z === draft.tz }, z)));
  tz.addEventListener("change", () => (draft.tz = tz.value));

  const countries = data.countries;
  const calRows = draft.calendars.map((c, i) => h("li", { class: "set-row" }, h("span", {}, `${c.country}${c.subdiv ? " · " + c.subdiv : ""}`),
    h("button", { class: "btn btn-small", type: "button", "data-ev": "settings:cal-remove", onclick: () => { draft.calendars.splice(i, 1); renderSettings(); } }, S.remove)));
  const country = h("select", { "data-ev": "settings:country" }, Object.keys(countries).map((k) => h("option", { value: k, selected: k === "ES" }, k)));
  const subdiv = h("select", { "data-ev": "settings:subdiv" });
  const fillSub = () => subdiv.replaceChildren(h("option", { value: "" }, S.noRegion), ...(countries[country.value] || []).map((s) => h("option", { value: s }, s)));
  fillSub();
  country.addEventListener("change", fillSub);
  const addCal = h("button", { class: "btn", type: "button", "data-ev": "settings:cal-add" }, S.add);
  addCal.addEventListener("click", () => { draft.calendars.push({ country: country.value, subdiv: subdiv.value || null }); renderSettings(); });

  const offRows = draft.days_off.map((d, i) => h("li", { class: "set-row" }, h("span", {}, `${fmtDate(d.from)} – ${fmtDate(d.to)}${d.label ? " · " + d.label : ""}`),
    h("button", { class: "btn btn-small", type: "button", "data-ev": "settings:off-remove", onclick: () => { draft.days_off.splice(i, 1); renderSettings(); } }, S.remove)));
  const offFrom = h("input", { type: "date" });
  const offTo = h("input", { type: "date" });
  const offLabel = h("input", { type: "text", maxlength: 100, autocomplete: "off" });
  const addOff = h("button", { class: "btn", type: "button", "data-ev": "settings:off-add" }, S.add);
  addOff.addEventListener("click", () => {
    if (!offFrom.value) return;
    draft.days_off.push({ from: offFrom.value, to: offTo.value || offFrom.value, label: offLabel.value.trim() });
    renderSettings();
  });

  const freqName = { workday: S.freqWorkday, weekly: S.freqWeekly, monthly: S.freqMonthly };
  const recRows = draft.recurring.map((r, i) => h("li", { class: "set-row" },
    h("span", {}, `${r.title} · ${freqName[r.freq]}${r.freq === "weekly" ? " · " + S.weekdays[r.weekday] : r.freq === "monthly" ? " · " + r.day : ""}`),
    h("button", { class: "btn btn-small", type: "button", "data-ev": "settings:rec-remove", onclick: () => { draft.recurring.splice(i, 1); renderSettings(); } }, S.remove)));
  const recTitle = h("input", { type: "text", maxlength: 500, autocomplete: "off" });
  const recFreq = h("select", {}, Object.entries(freqName).map(([v, l]) => h("option", { value: v }, l)));
  const recWd = h("select", {}, S.weekdays.map((w, i) => h("option", { value: i }, w)));
  const recDay = h("input", { type: "number", min: 1, max: 31, value: 1 });
  const addRec = h("button", { class: "btn", type: "button", "data-ev": "settings:rec-add" }, S.add);
  addRec.addEventListener("click", () => {
    const t = recTitle.value.trim();
    if (!t) return;
    const r = { id: "r" + Date.now().toString(36), title: t, freq: recFreq.value };
    if (r.freq === "weekly") r.weekday = Number(recWd.value);
    if (r.freq === "monthly") r.day = Math.min(31, Math.max(1, Number(recDay.value) || 1));
    draft.recurring.push(r);
    renderSettings();
  });

  const saveBtn = h("button", { class: "btn btn-primary", type: "button", "data-ev": "settings:save" }, S.save);
  const msg = h("p", { class: "field-msg", role: "status" });
  saveBtn.addEventListener("click", async () => {
    try {
      app.settings = await request("POST", "/api/settings", draft);
      app.settingsDraft = null;
      msg.textContent = S.saved;
      await loadBoard();
      renderSettings();
      $(".field-msg").textContent = S.saved;
    } catch {
      msg.textContent = S.invalid;
    }
  });

  main.replaceChildren(head,
    h("section", { class: "block" }, h("h2", { class: "label" }, S.theme), themeSeg),
    h("section", { class: "block" }, field(S.timezone, tz)),
    h("section", { class: "block" }, h("h2", { class: "label" }, S.calendars), h("ul", { class: "list set-list" }, calRows),
      h("div", { class: "set-add" }, field(S.country, country), field(S.region, subdiv), addCal)),
    h("section", { class: "block" }, h("h2", { class: "label" }, S.daysOff), h("ul", { class: "list set-list" }, offRows),
      h("div", { class: "set-add" }, field(S.from, offFrom), field(S.to, offTo), field(S.label, offLabel), addOff)),
    h("section", { class: "block" }, h("h2", { class: "label" }, S.recurring), h("ul", { class: "list set-list" }, recRows),
      h("div", { class: "set-add" }, field(S.title, recTitle), field(S.freq, recFreq), field(S.weekday, recWd), field(S.dayOfMonth, recDay), addRec)),
    h("div", { class: "form-actions" }, msg, saveBtn),
    h("section", { class: "block" }, h("h2", { class: "label" }, S.upcomingHolidays),
      h("ul", { class: "list holidays" }, data.upcoming_holidays.map((x) => h("li", { class: "set-row" }, h("span", {}, fmtDate(x.date) + (x.to ? " – " + fmtDate(x.to) : "")), h("span", {}, x.name || ""))))));
}

// --- Aviso «Tenla como app» (iPhone/iPad en Safari) ----------------------------------------------------------------

function installNotice() {
  const ua = navigator.userAgent;
  const ios = /iPhone|iPad|iPod/.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const safari = /Safari/.test(ua) && !/CriOS|FxiOS|EdgiOS/.test(ua);
  if (!ios || !safari || isStandalone() || store.get("install-ok", false)) return;
  const ok = h("button", { class: "btn btn-small", type: "button", "data-ev": "install:ok" }, S.installOk);
  const box = h("div", { class: "banner install", id: "install", role: "note" },
    h("div", {}, h("strong", {}, S.installTitle), h("p", {}, S.installBody)), ok);
  ok.addEventListener("click", () => { store.set("install-ok", true); box.remove(); });
  $("#top").after(box);
}

// --- Teclado (PC) ------------------------------------------------------------------------------------------------------

function onKey(e) {
  if (e.ctrlKey || e.metaKey || e.altKey || isTyping(e.target) || document.querySelector("dialog[open]")) return;
  const k = e.key.toLowerCase();
  const map = { h: () => go("today"), m: () => go("tomorrow"), i: () => go("inbox"), c: () => { if (app.tab !== "today") go("today"); openClose(); },
    n: () => { if (app.tab !== "today") go("today"); $("#quick-input").focus(); } };
  if (!map[k]) return;
  e.preventDefault();
  track("key", { k });
  map[k]();
}

// --- Arranque --------------------------------------------------------------------------------------------------------------

function init() {
  applyTheme();
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);
  $$("[data-tab]").forEach((b) => b.addEventListener("click", () => go(b.dataset.tab)));
  const undoBar = $("#undo");
  $("#undo-btn").addEventListener("click", doUndo);
  // Ratón encima → no se oculta ni se envía. Solo con ratón: en táctil, el «hover» que deja
  // un toque en el mismo sitio dejaría la cola pausada para siempre.
  undoBar.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") sync.pause(); });
  undoBar.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") { sync.resume(); renderUndo(); } });
  undoBar.addEventListener("focusin", () => sync.pause());
  undoBar.addEventListener("focusout", () => { sync.resume(); setTimeout(renderUndo, 0); });
  document.addEventListener("keydown", onKey);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      sync.sendBatchOnHide();
      flushEvents(true);
    } else {
      if (sync.expireBatched()) showNotice(S.reloaded);
      loadBoard();
    }
  });
  window.addEventListener("pagehide", () => sync.sendBatchOnHide());
  window.matchMedia("(min-width: 900px)").addEventListener("change", () => { app.skeleton = null; renderScreen(); });
  setInterval(() => { if (app.tab !== "close" && document.visibilityState === "visible") loadBoard(); }, 60000);
  installNotice();
  go("today");
  loadBoard();
}

init();
