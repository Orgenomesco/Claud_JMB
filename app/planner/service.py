"""Casos de uso de la API (SPEC §5, §6, §8). Sin HTTP: lo usa ``web.py`` y se prueba directamente."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable

import holidays

from planner import rules as R
from planner.clock import Calendar, Clock, holiday_names
from planner.config import AppConfig, Settings, SettingsFile
from planner.events import EventLog, EventsError
from planner.log import log
from planner.model import EFFORTS, Op, Task
from planner.state import StateFile, WriteLock, add_id, ids_for
from planner.store.base import Store, StoreError

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
TMP = re.compile(r"^tmp-[A-Za-z0-9_-]{1,40}$")
MAX_BATCH = 50
MAX_TITLE = 500
MAX_NAME = 100
MAX_NOTES = 10000
OPS = ("move", "complete", "mit", "unmit", "schedule", "delegate", "edit", "delete")
MOVE_TO = ("today", "tomorrow", "waiting")

VISIBLE = {
    "or": [
        {"and": [{"field": "status", "op": "ne", "value": "completed"},
                 {"field": "status", "op": "ne", "value": "archived"}]},
        {"and": [{"field": "status", "op": "eq", "value": "completed"},
                 {"or": [{"field": "day", "op": "eq", "value": "today"},
                         {"field": "day", "op": "eq", "value": "tomorrow"}]}]},
    ]
}
OPEN = {"and": [{"field": "status", "op": "ne", "value": "completed"},
                {"field": "status", "op": "ne", "value": "archived"}]}


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def bad(code: str) -> ApiError:
    return ApiError(400, code)


# --- Validación de entrada -------------------------------------------------------------


def v_obj(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise bad("body")
    return body


def v_title(v: Any, code: str = "title") -> str:
    if not isinstance(v, str):
        raise bad(code)
    v = v.strip()
    if not 1 <= len(v) <= MAX_TITLE:
        raise bad(code)
    return v


def v_name(v: Any) -> str:
    if not isinstance(v, str) or not 1 <= len(v.strip()) <= MAX_NAME:
        raise bad("name")
    return v.strip()


def v_date(v: Any, today: date, code: str = "date", *, optional: bool = False) -> date | None:
    if v is None or v == "":
        if optional:
            return None
        raise bad(code)
    if not isinstance(v, str) or len(v) != 10:
        raise bad(code)
    try:
        d = date.fromisoformat(v)
    except ValueError:
        raise bad(code) from None
    if not today - timedelta(days=365) <= d <= today + timedelta(days=5 * 365 + 1):
        raise bad(code)
    return d


def v_id(v: Any) -> str:
    if not isinstance(v, str) or not UUID.match(v):
        raise bad("id")
    return v


def iso(v: Any) -> Any:
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


# --- Servicio ---------------------------------------------------------------------------------


@dataclass
class Planner:
    store: Store
    config: AppConfig
    clock: Clock
    state: StateFile
    settings_file: SettingsFile
    events: EventLog
    lock: WriteLock
    local_store: bool = True  # SQLite: hay captura propia del Inbox
    _settings: Settings | None = field(default=None, init=False)
    _health: tuple[float, str] | None = field(default=None, init=False)
    _hlock: threading.Lock = field(default_factory=threading.Lock, init=False)
    monotonic: Callable[[], float] | None = None

    # --- calendario y día ----------------------------------------------------------

    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = self.settings_file.load()
        return self._settings

    def calendar(self) -> Calendar:
        return Calendar(self.config, self.settings())

    def now(self) -> datetime:
        return self.clock.now()

    def ctx(self) -> R.DayCtx:
        cal = self.calendar()
        return R.DayCtx.of(cal, cal.logical_day(self.now()))

    def check_day(self, body: Any, ctx: R.DayCtx) -> None:
        d = v_obj(body).get("date")
        if not isinstance(d, str):
            raise bad("date")
        try:
            given = date.fromisoformat(d)
        except ValueError:
            raise bad("date") from None
        if given != ctx.today:
            raise ApiError(409, "day_changed")

    # --- lectura ---------------------------------------------------------------------

    def _tasks(self, f: dict | None = VISIBLE) -> list[Task]:
        return [Task.from_row(r) for r in self.store.query("tasks", f)]

    def task_json(self, t: Task, ctx: R.DayCtx) -> dict[str, Any]:
        col = R.column(t)
        out = {
            "id": t.id, "title": t.title, "status": t.status, "day": t.day,
            "waiting_since": iso(t.waiting_since), "mit_of": iso(t.mit_of), "due": iso(t.due),
            "effort": t.effort, "delegated_to": t.delegated_to, "follow_up": iso(t.follow_up),
            "inbox_source": t.inbox_source, "created": iso(t.created),
            "completed_on": iso(t.completed_on), "postponed": t.postponed,
            "col": col,
            "decidir": R.needs_decision(t, ctx),
            "decide_days": R.waiting_days(t, ctx) if col == R.WAITING else 0,
            "scheduled": R.is_scheduled(t, ctx),
            "locked": R.is_locked(t),
            "section": R.today_section(t, ctx) if col == R.TODAY else None,
        }
        return out

    def board(self) -> dict[str, Any]:
        ctx = self.ctx()
        cal = ctx.cal
        tasks = [t for t in self._tasks() if R.column(t) is not None]
        state = self.state.load()
        section_order = {"mit": 0, "scheduled": 1, "rest": 2, "done": 3}
        today = sorted(
            (t for t in tasks if R.column(t) == R.TODAY),
            key=lambda t: (section_order[R.today_section(t, ctx)], t.due or date.max,
                           t.created or datetime.min.replace(tzinfo=ctx.cal.tz), t.title),
        )
        tomorrow = sorted((t for t in tasks if R.column(t) == R.TOMORROW),
                          key=lambda t: (t.mit_of != ctx.next, t.due or date.max, t.title))
        delegated = sorted((t for t in tasks if R.column(t) == R.DELEGATED),
                           key=lambda t: (t.follow_up, t.title))
        waiting = R.sort_waiting(tasks, ctx)
        ordered = today + tomorrow + delegated + waiting
        monday = cal.week_monday(ctx.today)
        mits = self._tasks({"and": [{"field": "mit_of", "op": "gte", "value": monday},
                                    {"field": "status", "op": "ne", "value": "archived"}]})
        week = []
        for i in range(7):
            d = monday + timedelta(days=i)
            if d.weekday() not in self.config.workdays:
                continue
            m = next((t for t in mits if t.mit_of == d), None)
            week.append({
                "date": d.isoformat(), "off": cal.is_off(d),
                "mit": None if m is None else {"id": m.id, "title": m.title, "done": m.is_completed},
            })
        carried = [
            i for i in ids_for(state, "carried", ctx.today)
            if any(t.id == i and R.column(t) in (R.WAITING, R.DELEGATED) for t in tasks)
        ]
        return {
            "today": ctx.today.isoformat(),
            "next": ctx.next.isoformat(),
            "next_label": cal.next_label(ctx.today),
            "closed": state.get("closed") == ctx.today.isoformat(),
            "tasks": [self.task_json(t, ctx) for t in ordered],
            "week": week,
            "carried": sorted(carried),
            "off_dates": [d.isoformat() for d in cal.off_dates(ctx.today - timedelta(days=60),
                                                               ctx.today + timedelta(days=120))],
            "job": self.job_status(state, ctx),
        }

    def job_status(self, state: dict[str, Any], ctx: R.DayCtx) -> dict[str, Any]:
        cal, now, today = ctx.cal, self.now(), ctx.today
        if not cal.is_workday(today) or state.get("installed") in (None, today.isoformat()):
            return {"state": "none", "warn": False}
        job = state.get("job") or {}
        if job.get("date") != today.isoformat():
            st = "pending"
        elif job.get("done"):
            st = "ok"
        elif job.get("expired"):
            st = "expired"
        elif job.get("error"):
            st = "failed"
        else:
            st = "running"
        warn = st not in ("ok",) and now >= cal.web_alert_time(today)
        return {"state": st, "warn": warn}

    def done_this_week(self) -> dict[str, Any]:
        ctx = self.ctx()
        monday = ctx.cal.week_monday(ctx.today)
        rows = self._tasks({"and": [{"field": "status", "op": "eq", "value": "completed"},
                                    {"field": "completed_on", "op": "gte", "value": monday}]})
        rows.sort(key=lambda t: (t.completed_on, t.title), reverse=True)
        return {"from": monday.isoformat(), "tasks": [self.task_json(t, ctx) for t in rows]}

    # --- escritura --------------------------------------------------------------------

    def _apply(self, ops: list[Op]) -> None:
        for tid, changes in ops:
            self.store.update(tid, changes)

    def _load_task(self, tid: str) -> Task:
        row = self.store.get(tid)
        if row.get("_db") != "tasks":
            raise bad("not_a_task")
        t = Task.from_row(row)
        if t.is_archived:
            raise ApiError(404, "not_found")
        return t

    def act(self, tid: str, body: Any) -> dict[str, Any]:
        tid = v_id(tid)
        body = v_obj(body)
        op = body.get("op")
        if op not in OPS:
            raise bad("op")
        ctx = self.ctx()
        # Validar la entrada antes de tocar nada.
        args: dict[str, Any] = {}
        if op == "move":
            if body.get("to") not in MOVE_TO:
                raise bad("to")
            args["to"] = body["to"]
        elif op == "complete":
            if not isinstance(body.get("done"), bool):
                raise bad("done")
            args["done"] = body["done"]
        elif op in ("mit", "schedule"):
            args["date"] = v_date(body.get("date"), ctx.today)
        elif op == "delegate":
            args["name"] = v_name(body.get("name"))
            args["date"] = v_date(body.get("date"), ctx.today)
        elif op == "edit":
            args["title"] = v_title(body.get("title"))
            args["due"] = v_date(body.get("due"), ctx.today, "due", optional=True)
        with self.lock():
            t = self._load_task(tid)
            if R.is_locked(t) and op != "complete":
                raise ApiError(409, "locked")  # con candado: solo completar o reabrir
            if op == "move":
                ops = R.move(t, args["to"], ctx)
            elif op == "complete":
                ops = R.complete(t, args["done"], ctx)
            elif op == "mit":
                same = self._tasks({"field": "mit_of", "op": "eq", "value": args["date"]})
                ops = R.set_mit(t, args["date"], same, ctx)
            elif op == "unmit":
                ops = R.unset_mit(t)
            elif op == "schedule":
                ops = R.schedule(t, args["date"], ctx)
            elif op == "delegate":
                ops = R.delegate(t, args["name"], args["date"], ctx)
            elif op == "edit":
                ops = R.edit(t, args["title"], args["due"])
            else:
                ops = R.delete(t)
            self._apply(ops)
        log("task_action", op=op, to=args.get("to"))
        return {"ok": True}

    def create(self, body: Any) -> dict[str, Any]:
        body = v_obj(body)
        ctx = self.ctx()
        title = v_title(body.get("title"))
        due = v_date(body.get("due"), ctx.today, "due", optional=True)
        effort = body.get("effort")
        if effort in ("", None):
            effort = None
        elif effort not in EFFORTS:
            raise bad("effort")
        to = body.get("to")
        if to not in (None, "today"):
            raise bad("to")
        inbox_id = body.get("inbox_id")
        if inbox_id is not None:
            inbox_id = v_id(inbox_id)
        fields = R.new_task(title, ctx, due=due, effort=effort, inbox_id=inbox_id, to=to)
        with self.lock():
            if inbox_id is not None:
                try:
                    note = self.store.get(inbox_id)
                except StoreError as e:
                    if e.status == 404:
                        raise bad("inbox_id") from None
                    raise
                if note.get("_db") != "inbox":
                    raise bad("inbox_id")
            row = self.store.create("tasks", fields)
        log("task_action", op="create", to=fields["day"], inbox=inbox_id is not None)
        return self.task_json(Task.from_row(row), ctx)

    def batch(self, body: Any) -> dict[str, Any]:
        ops = v_obj(body).get("ops")
        if not isinstance(ops, list) or len(ops) > MAX_BATCH:
            raise bad("ops")
        tmp_ids: dict[str, str | None] = {}
        results: list[dict[str, Any]] = []
        for item in ops:
            try:
                if not isinstance(item, dict):
                    raise bad("op")
                kind = item.get("kind")
                if kind == "create":
                    tmp = item.get("tmp")
                    if not isinstance(tmp, str) or not TMP.match(tmp) or tmp in tmp_ids:
                        raise bad("tmp")
                    tmp_ids[tmp] = None
                    created = self.create(item.get("body"))
                    tmp_ids[tmp] = created["id"]
                    results.append({"ok": True, "id": created["id"], "tmp": tmp})
                elif kind == "act":
                    ref = item.get("id")
                    if isinstance(ref, str) and TMP.match(ref):
                        real = tmp_ids.get(ref)
                        if real is None:
                            results.append({"ok": False, "error": "dependency", "skipped": True})
                            continue
                        ref = real
                    self.act(ref, item.get("body"))
                    results.append({"ok": True, "id": ref})
                else:
                    raise bad("kind")
            except ApiError as e:
                results.append({"ok": False, "error": e.code, "status": e.status})
            except StoreError as e:
                status = 404 if e.status == 404 else 400 if e.rejected else 502
                results.append({"ok": False, "error": "store", "status": status})
        return {"results": results}

    # --- cerrar el día ------------------------------------------------------------------

    def close_start(self, body: Any) -> dict[str, Any]:
        ctx = self.ctx()
        self.check_day(body, ctx)
        with self.lock():
            state = self.state.load()
            already = ids_for(state, "auto_tomorrow", ctx.today)
            ops = R.close_start(self._tasks(OPEN), ctx, already)
            for tid, changes in ops:
                self.store.update(tid, changes)
                self.state.update(lambda s, i=tid: add_id(s, "auto_tomorrow", ctx.today, i))
            moved = [i for i, _ in ops]
        log("close_start", date=ctx.today, moved=len(moved))
        return self.board()

    def close(self, body: Any) -> dict[str, Any]:
        ctx = self.ctx()
        self.check_day(body, ctx)
        with self.lock():
            candidates = self._tasks({"field": "day", "op": "eq", "value": "today"})
            moved = 0
            for c in candidates:
                fresh = Task.from_row(self.store.get(c.id, consistent=True))  # relectura
                ops = R.close_day([fresh], ctx)
                self._apply(ops)
                moved += len(ops)
            self.state.update(lambda s: s.__setitem__("closed", ctx.today.isoformat()))
        log("close_done", date=ctx.today, moved=moved)
        return self.board()

    # --- historial (SPEC §8.1) -------------------------------------------------------------

    def history(self, weeks: Any) -> dict[str, Any]:
        try:
            weeks = int(weeks)
        except (TypeError, ValueError):
            raise bad("weeks") from None
        if weeks not in (2, 4):
            raise bad("weeks")
        ctx = self.ctx()
        cal, today = ctx.cal, ctx.today
        monday = cal.week_monday(today)
        start = monday - timedelta(weeks=weeks - 1)
        end_next_week = monday + timedelta(days=13)
        done = self._tasks({"and": [{"field": "status", "op": "eq", "value": "completed"},
                                    {"field": "completed_on", "op": "gte", "value": start}]})
        open_tasks = self._tasks(OPEN)

        def bucket(d: date) -> date:
            """Lo del fin de semana va al día laboral de la semana anterior más cercano (el viernes)."""
            while d.weekday() not in self.config.workdays:
                d -= timedelta(days=1)
            return d

        def landing(d: date) -> date:
            """Laborable en que la tarea vuelve a Hoy."""
            return d if cal.is_workday(d) else cal.next_workday(d)

        days: dict[date, dict[str, Any]] = {}
        d = start
        while d <= end_next_week:
            if d.weekday() in self.config.workdays:
                days[d] = {"date": d.isoformat(), "off": cal.is_off(d), "future": d > today,
                           "tasks": [], "upcoming": []}
            d += timedelta(days=1)
        total = 0
        for t in sorted(done, key=lambda t: (t.completed_on, t.title)):
            b = bucket(t.completed_on)
            if b in days and t.completed_on <= today:
                days[b]["tasks"].append({"id": t.id, "title": t.title, "mit": t.mit_of == t.completed_on,
                                         "weekend": t.completed_on.weekday() not in self.config.workdays,
                                         "day": t.completed_on.isoformat()})
                total += 1
        for t in open_tasks:
            col = R.column(t)
            entry: tuple[date, str, str | None] | None = None
            if col == R.TODAY:
                entry = (today, "today", None)
            elif col == R.TOMORROW:
                entry = (ctx.next, "tomorrow", None)
            elif col == R.DELEGATED:
                when = t.due if t.due is not None and t.due < t.follow_up else landing(t.follow_up)
                entry = (landing(when), "delegated", t.delegated_to)
            elif R.is_scheduled(t, ctx):
                entry = (landing(t.due), "scheduled", None)
            if entry is None:
                continue
            when, kind, who = entry
            if when < today or when not in days:
                continue
            days[when]["upcoming"].append({"id": t.id, "title": t.title, "kind": kind, "who": who})
        dragged = sorted((t for t in open_tasks if t.postponed >= 3),
                         key=lambda t: (-t.postponed, t.title))[:15]
        return {
            "weeks": weeks, "from": start.isoformat(), "today": today.isoformat(), "total": total,
            "days": [days[k] for k in sorted(days)],
            "dragged": [{"id": t.id, "title": t.title, "postponed": t.postponed} for t in dragged],
        }

    # --- Inbox ---------------------------------------------------------------------------

    def inbox(self) -> dict[str, Any]:
        ctx = self.ctx()
        notes = self.store.query(
            "inbox",
            {"or": [{"field": "status", "op": "empty"},
                    {"field": "status", "op": "eq", "value": "to_triage"}]},
            [("created", "desc")],
        )
        linked = self._tasks({"field": "inbox_source", "op": "not_empty"})
        by_note: dict[str, list[Task]] = {}
        for t in linked:
            by_note.setdefault(t.inbox_source, []).append(t)
        return {"notes": [
            {"id": n["id"], "title": n["title"], "notes": n.get("notes"), "created": iso(n.get("created")),
             "tasks": [{"id": t.id, "title": t.title, "status": t.status, "col": R.column(t)}
                       for t in by_note.get(n["id"], []) if not t.is_archived]}
            for n in notes
        ], "capture": self.local_store, "today": ctx.today.isoformat()}

    def inbox_create(self, body: Any) -> dict[str, Any]:
        if not self.local_store:
            raise ApiError(404, "not_found")
        body = v_obj(body)
        title = v_title(body.get("title"))
        notes = body.get("notes")
        if notes in ("", None):
            notes = None
        elif not isinstance(notes, str) or len(notes) > MAX_NOTES:
            raise bad("notes")
        with self.lock():
            row = self.store.create("inbox", {"title": title, "notes": notes, "status": "to_triage"})
        log("inbox_create")
        return {"id": row["id"], "title": row["title"], "notes": row.get("notes"),
                "created": iso(row.get("created")), "tasks": []}

    # --- Ajustes -------------------------------------------------------------------------

    def settings_json(self) -> dict[str, Any]:
        s = self.settings()
        cal = self.calendar()
        today = cal.logical_day(self.now())
        upcoming = []
        for c in cal.calendars:
            for y in (today.year, today.year + 1):
                for d, name in holiday_names(c, y).items():
                    if today <= d <= today + timedelta(days=365):
                        upcoming.append({"date": d.isoformat(), "name": name, "country": c.country,
                                         "subdiv": c.subdiv})
        for o in s.days_off:
            if o.end >= today:
                upcoming.append({"date": o.start.isoformat(), "to": o.end.isoformat(),
                                 "name": o.label, "day_off": True})
        upcoming.sort(key=lambda h: h["date"])
        dedup, seen = [], set()
        for h in upcoming:
            k = (h["date"], h.get("name"))
            if k not in seen:
                seen.add(k)
                dedup.append(h)
        eff = s.to_json()
        eff["tz"] = cal.tz_name
        eff["calendars"] = [{"country": c.country, "subdiv": c.subdiv} for c in cal.calendars]
        return {
            "settings": eff,
            "tz_effective": cal.tz_name,
            "upcoming_holidays": dedup[:20],
            "countries": countries(),
        }

    def save_settings(self, body: Any) -> dict[str, Any]:
        try:
            s = Settings.from_json(v_obj(body))
        except ValueError:
            raise bad("settings") from None
        with self.lock():
            self.settings_file.save(s)
            self._settings = s
        log("settings_saved", calendars=len(s.calendars or ()), days_off=len(s.days_off),
            recurring=len(s.recurring))
        return self.settings_json()

    # --- Eventos y salud -------------------------------------------------------------------

    def store_events(self, body: Any) -> dict[str, Any]:
        try:
            n = self.events.store(v_obj(body).get("events"), self.now())
        except EventsError:
            raise bad("events") from None
        return {"stored": n}

    def health(self, monotonic: Callable[[], float]) -> str:
        now = monotonic()
        with self._hlock:
            if self._health and now - self._health[0] < 60:
                return self._health[1]
        status = self.store.health()
        with self._hlock:
            self._health = (now, status)
        return status


_COUNTRIES: dict[str, list[str]] | None = None


def countries() -> dict[str, list[str]]:
    global _COUNTRIES
    if _COUNTRIES is None:
        _COUNTRIES = {k: sorted(v) for k, v in sorted(holidays.list_supported_countries().items())}
    return _COUNTRIES
