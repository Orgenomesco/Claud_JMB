// Reglas en el navegador para mostrar cada acción al instante (las mismas que planner/rules.py).
// El servidor manda: tras confirmar se recarga el tablero.

export function column(t) {
  if (t.status === "archived") return null;
  if (t.day === "today") return "today";
  if (t.day === "tomorrow") return "tomorrow";
  if (t.status === "completed") return null;
  if (t.status === "blocked" && t.follow_up) return "delegated";
  return "waiting";
}

export const isLocked = (t) => column(t) === "today" && t.status === "blocked";
export const isScheduled = (t, today) => column(t) === "waiting" && !!t.due && t.due > today;

export function section(t, today) {
  if (t.status === "completed") return "done";
  if (t.mit_of === today) return "mit";
  if (t.due === today || isLocked(t)) return "scheduled";
  return "rest";
}

const leaveWaiting = (t) => (t.waiting_since ? { waiting_since: null } : {});

/** Cambios de una acción sobre una tarea (o ``null`` si no cambia nada). ``all`` para la MIT única. */
export function changesFor(t, body, ctx, all = []) {
  const { today, next } = ctx;
  switch (body.op) {
    case "move": {
      const ch = { day: body.to };
      if (body.to === "waiting") {
        if (!t.waiting_since) ch.waiting_since = today;
      } else Object.assign(ch, leaveWaiting(t));
      if (t.status === "blocked" && body.to !== "today") ch.status = "not_started";
      return [[t.id, ch]];
    }
    case "complete":
      if (body.done) return [[t.id, { status: "completed", completed_on: today }]];
      if (t.status !== "completed") return [];
      return [[t.id, { status: "not_started", completed_on: null }]];
    case "mit": {
      const ops = all
        .filter((o) => o.id !== t.id && o.mit_of === body.date && o.status !== "archived")
        .map((o) => [o.id, { mit_of: null }]);
      const ch = { mit_of: body.date };
      if (body.date === today) Object.assign(ch, { day: "today" }, leaveWaiting(t));
      else if (body.date === next) {
        Object.assign(ch, { day: "tomorrow" }, leaveWaiting(t));
        if (t.status === "blocked") ch.status = "not_started";
      }
      ops.push([t.id, ch]);
      return ops;
    }
    case "unmit":
      return [[t.id, { mit_of: null }]];
    case "schedule":
      return [[t.id, { due: body.date, day: body.date === today ? "today" : null, ...leaveWaiting(t) }]];
    case "delegate":
      return [[t.id, {
        status: "blocked", delegated_to: body.name, follow_up: body.date,
        day: body.date === today ? "today" : null, ...leaveWaiting(t),
      }]];
    case "edit":
      return [[t.id, { title: body.title, due: body.due || null }]];
    case "delete":
      return [[t.id, { status: "archived" }]];
    default:
      return [];
  }
}

export function newTask(tmp, body, ctx) {
  const t = {
    id: tmp, title: body.title.trim(), status: "not_started", day: "waiting", waiting_since: ctx.today,
    mit_of: null, due: body.due || null, effort: body.effort || null, delegated_to: null, follow_up: null,
    inbox_source: body.inbox_id || null, created: new Date().toISOString(), completed_on: null,
    postponed: 0, decidir: false, decide_days: 0, pending: true,
  };
  if (body.to === "today" || (body.due && body.due === ctx.today)) {
    t.day = "today";
    t.waiting_since = null;
  }
  return t;
}

/** Aplica la lista de acciones pendientes sobre las tareas del servidor. */
export function applyPending(tasks, pending, ctx) {
  let list = tasks.map((t) => ({ ...t }));
  let seq = 1e6;
  for (const a of pending) {
    if (a.kind === "create") {
      const t = newTask(a.tmp, a.body, ctx);
      t._order = seq++;
      list.push(t);
      continue;
    }
    const t = list.find((x) => x.id === a.id);
    if (!t) continue;
    for (const [id, ch] of changesFor(t, a.body, ctx, list)) {
      const target = list.find((x) => x.id === id);
      if (!target) continue;
      const movedCol = "day" in ch && ch.day !== target.day;
      Object.assign(target, ch);
      if (movedCol) target._order = seq++;
      if (id === t.id) target.pending = true;
      if (column(target) !== "waiting") target.decidir = false;
    }
  }
  return list;
}
