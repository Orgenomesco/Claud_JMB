// Peticiones al servidor y cola de acciones con deshacer (SPEC §5.1, §5.2).

export class ApiError extends Error {
  constructor(status, code) {
    super(code || String(status));
    this.status = status;
    this.code = code;
  }
}

export const TIMEOUT_MS = 20000;
export const UNDO_MS = 2000;
const BATCH_CONFIRM_MS = 15000;

export async function request(method, path, body, { timeout = TIMEOUT_MS, keepalive = false } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  try {
    const res = await fetch(path, {
      method,
      credentials: "same-origin",
      cache: "no-store",
      keepalive,
      signal: ctrl.signal,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (!res.ok) throw new ApiError(res.status, data && data.error);
    return data;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(0, e && e.name === "AbortError" ? "timeout" : "network");
  } finally {
    clearTimeout(timer);
  }
}

let tmpSeq = 0;
export const newTmpId = () => `tmp-${Date.now().toString(36)}${(tmpSeq++).toString(36)}`;

/**
 * Cola de acciones: cada una se ve al momento, se envía a los 2 s si no se deshace,
 * en serie y en el orden en que se hicieron. Al ocultar la página, lo pendiente sale en un lote.
 */
export class Sync {
  constructor({ onChange, onFailed, onDrained, now = () => Date.now() }) {
    this.actions = [];
    this.onChange = onChange;
    this.onFailed = onFailed;
    this.onDrained = onDrained;
    this.now = now;
    this.paused = false;
    this.sending = null;
    this.tmpMap = new Map();
    this.seq = 0;
    this._waiters = [];
    this._tick = setInterval(() => this._promote(), 250);
  }

  /** Acciones que aún afectan a la vista (incluidas las confirmadas hasta la próxima recarga). */
  get visible() {
    return this.actions;
  }

  get pendingCount() {
    return this.actions.filter((a) => a.state !== "done").length;
  }

  add(kind, { id, tmp, body, via }) {
    const a = { seq: ++this.seq, kind, id, tmp, body, via, state: "undoable", at: this.now() };
    if (kind === "act" && this.tmpMap.has(id)) a.id = this.tmpMap.get(id);
    this.actions.push(a);
    this.onChange();
    return a;
  }

  /** Deshacer: la acción no se envía nunca (no hay escrituras inversas). */
  undo(a) {
    if (a.state !== "undoable") return false;
    this._drop(a);
    this.onChange();
    return true;
  }

  _drop(a) {
    this.actions = this.actions.filter((x) => x !== a);
    if (a.kind === "create") {
      // Las acciones que dependían de la tarea nueva se descartan sin aviso.
      this.actions = this.actions.filter((x) => !(x.kind === "act" && x.id === a.tmp));
    }
  }

  pause() {
    this.paused = true;
  }

  resume() {
    if (!this.paused) return;
    this.paused = false;
    const t = this.now();
    for (const a of this.actions) if (a.state === "undoable") a.at = t; // otros 2 s
  }

  _promote(force = false) {
    if (this.paused && !force) return;
    const t = this.now();
    let changed = false;
    for (const a of this.actions) {
      if (a.state === "undoable" && (force || t - a.at >= UNDO_MS)) {
        a.state = "ready";
        changed = true;
      }
    }
    if (changed) this.onChange();
    this._pump();
  }

  /** Envía ya todo lo pendiente (antes de cerrar el día) y espera a que termine. */
  flushAll() {
    this.paused = false;
    this._promote(true);
    if (!this.pendingCount) return Promise.resolve();
    return new Promise((resolve) => this._waiters.push(resolve));
  }

  _resolveWaiters() {
    if (this.pendingCount) return;
    const w = this._waiters;
    this._waiters = [];
    w.forEach((f) => f());
    // Solo al terminar de enviar algo (no en cada vuelta del temporizador).
    if (this._sentSinceDrain) {
      this._sentSinceDrain = false;
      if (this.onDrained) this.onDrained();
    }
  }

  async _pump() {
    if (this.sending) return;
    const a = this.actions.find((x) => x.state !== "done");
    if (!a || a.state !== "ready") {
      if (!a) this._resolveWaiters();
      return; // en orden: si la primera aún se puede deshacer, se espera
    }
    this.sending = a;
    a.state = "sending";
    this.onChange();
    try {
      if (a.kind === "create") {
        const created = await request("POST", "/api/tasks", a.body);
        this.tmpMap.set(a.tmp, created.id);
        a.realId = created.id;
        for (const x of this.actions) if (x.kind === "act" && x.id === a.tmp) x.id = created.id;
      } else {
        if (String(a.id).startsWith("tmp-")) throw new ApiError(0, "dependency");
        await request("POST", `/api/tasks/${a.id}`, a.body);
      }
      a.state = "done";
      a.doneAt = this.now();
    } catch (e) {
      this._drop(a);
      if (!(e instanceof ApiError && e.code === "dependency")) this.onFailed(e, a);
    } finally {
      this.sending = null;
      this._sentSinceDrain = true;
      this.onChange();
    }
    this._pump();
  }

  /** Tras recargar el tablero: las confirmadas antes de pedirlo ya vienen en él. */
  prune(fetchStartedAt) {
    const before = this.actions.length;
    this.actions = this.actions.filter((a) => !(a.state === "done" && a.doneAt <= fetchStartedAt));
    return before !== this.actions.length;
  }

  /** Al ocultar o cerrar la página: un lote ordenado con ``keepalive``. */
  sendBatchOnHide() {
    const todo = this.actions.filter((a) => a.state === "undoable" || a.state === "ready");
    if (!todo.length) return;
    const chunk = todo.slice(0, 50);
    const at = this.now();
    for (const a of chunk) {
      a.state = "batched";
      a.batchAt = at;
    }
    const ops = chunk.map((a) =>
      a.kind === "create"
        ? { kind: "create", tmp: a.tmp, body: a.body }
        : { kind: "act", id: this.tmpMap.get(a.id) || a.id, body: a.body });
    request("POST", "/api/batch", { ops }, { keepalive: true })
      .then((res) => {
        const results = (res && res.results) || [];
        chunk.forEach((a, i) => {
          if (a.state !== "batched") return;
          const r = results[i];
          if (r && r.ok) {
            a.state = "done";
            a.doneAt = this.now();
            if (a.kind === "create" && r.id) this.tmpMap.set(a.tmp, r.id);
          } else {
            this._drop(a);
            if (!(r && r.skipped)) this.onFailed(new ApiError(r ? r.status || 400 : 0, r && r.error), a);
          }
        });
        this._sentSinceDrain = true;
        this.onChange();
        this._resolveWaiters();
      })
      .catch(() => {
        /* se resuelve al volver: lo no confirmado en 15 s se descarta */
      });
    this.onChange();
  }

  /** Al volver a la página: lo del lote sin confirmar tras 15 s se descarta (y se recarga). */
  expireBatched() {
    const t = this.now();
    const stale = this.actions.filter((a) => a.state === "batched" && t - a.batchAt >= BATCH_CONFIRM_MS);
    stale.forEach((a) => this._drop(a));
    if (stale.length) this.onChange();
    return stale.length;
  }

  hasBatched() {
    return this.actions.some((a) => a.state === "batched");
  }
}
