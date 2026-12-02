"""Reglas de negocio puras (SPEC §2, §4–§7).

Reciben tareas (``Task``) y un contexto de día, y devuelven operaciones ``(id, {campo: valor})``.
No leen el reloj ni el almacén: eso lo hacen la API y el job.
"""

from __future__ import annotations

import calendar as _cal
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Iterable

from planner.clock import Calendar
from planner.config import Recurring
from planner.model import Fields, Op, Task

DECIDE_AFTER_DAYS = 3
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)

# Columnas (SPEC §4)
TODAY, TOMORROW, DELEGATED, WAITING = "today", "tomorrow", "delegated", "waiting"


@dataclass(frozen=True)
class DayCtx:
    today: date  # T: día lógico
    next: date  # N: siguiente laborable
    prev: date  # P: laborable anterior
    cal: Calendar

    @classmethod
    def of(cls, cal: Calendar, today: date) -> "DayCtx":
        return cls(today, cal.next_workday(today), cal.prev_workday(today), cal)


# --- Clasificación y señales ----------------------------------------------------------


def column(t: Task) -> str | None:
    """Columna de una tarea; ``None`` = no se muestra (archivada, o completada sin columna)."""
    if t.is_archived:
        return None
    if t.day == "today":
        return TODAY
    if t.day == "tomorrow":
        return TOMORROW
    if t.is_completed:
        return None
    if t.is_delegated:
        return DELEGATED
    return WAITING


def is_scheduled(t: Task, ctx: DayCtx) -> bool:
    """Abierta, con ``due`` futuro, y fuera de Hoy y Mañana (las delegadas van aparte)."""
    return column(t) == WAITING and t.due is not None and t.due > ctx.today


def is_locked(t: Task) -> bool:
    """Delegada que ha vuelto a Hoy: solo se completa o se reabre."""
    return column(t) == TODAY and t.status == "blocked"


def waiting_start(t: Task, ctx: DayCtx) -> date:
    if t.waiting_since is not None:
        return t.waiting_since
    if t.created is not None:
        return ctx.cal.logical_day(t.created)
    return ctx.today


def waiting_days(t: Task, ctx: DayCtx) -> int:
    """Días en En espera sin contar festivos ni días libres (los fines de semana sí)."""
    return ctx.cal.count_counted_days(waiting_start(t, ctx), ctx.today)


def needs_decision(t: Task, ctx: DayCtx) -> bool:
    return (
        column(t) == WAITING
        and not is_scheduled(t, ctx)
        and waiting_days(t, ctx) >= DECIDE_AFTER_DAYS
    )


def sort_waiting(tasks: Iterable[Task], ctx: DayCtx) -> list[Task]:
    """Decidir (más días arriba) · por ``due`` (sin fecha al final; más antiguas; título) · agendadas."""

    def key(t: Task):
        created = t.created or _EPOCH
        if is_scheduled(t, ctx):
            return (2, 0, t.due, created, t.title)
        if needs_decision(t, ctx):
            return (0, -waiting_days(t, ctx), date.min, created, t.title)
        return (1, t.due is None, t.due or date.max, created, t.title)

    return sorted((t for t in tasks if column(t) == WAITING), key=key)


def today_section(t: Task, ctx: DayCtx) -> str:
    """Sección dentro de Hoy (SPEC §4): mit · scheduled · rest · done."""
    if t.is_completed:
        return "done"
    if t.mit_of == ctx.today:
        return "mit"
    if t.due == ctx.today or is_locked(t):
        return "scheduled"
    return "rest"


# --- Acciones (SPEC §5) -----------------------------------------------------------------


def _entering_waiting(t: Task, ctx: DayCtx) -> Fields:
    return {} if t.waiting_since is not None else {"waiting_since": ctx.today}


def _leaving_waiting(t: Task) -> Fields:
    return {"waiting_since": None} if t.waiting_since is not None else {}


def move(t: Task, to: str, ctx: DayCtx) -> list[Op]:
    if to not in ("today", "tomorrow", "waiting"):
        raise ValueError("destino no válido")
    ch: Fields = {"day": to}
    ch |= _entering_waiting(t, ctx) if to == "waiting" else _leaving_waiting(t)
    if t.status == "blocked" and to != "today":
        ch["status"] = "not_started"  # una delegada movida a mano deja de serlo
    return [(t.id, ch)]


def do_now(t: Task, ctx: DayCtx) -> list[Op]:
    """«Hacer» desde Decidir = mover a Mañana."""
    return move(t, "tomorrow", ctx)


def schedule(t: Task, when: date, ctx: DayCtx) -> list[Op]:
    ch: Fields = {"due": when, "day": "today" if when == ctx.today else None}
    ch |= _leaving_waiting(t)
    return [(t.id, ch)]


def delegate(t: Task, name: str, when: date, ctx: DayCtx) -> list[Op]:
    ch: Fields = {
        "status": "blocked",
        "delegated_to": name,
        "follow_up": when,
        "day": "today" if when == ctx.today else None,
    }
    ch |= _leaving_waiting(t)
    return [(t.id, ch)]


def complete(t: Task, done: bool, ctx: DayCtx) -> list[Op]:
    if done:
        return [(t.id, {"status": "completed", "completed_on": ctx.today})]
    if not t.is_completed:
        return []  # reabrir algo que no está hecho no cambia nada (ni quita una delegación)
    return [(t.id, {"status": "not_started", "completed_on": None})]


def set_mit(t: Task, when: date, tasks: Iterable[Task], ctx: DayCtx) -> list[Op]:
    """MIT única por fecha: primero se quita la anterior y después se pone la nueva."""
    ops: list[Op] = [
        (o.id, {"mit_of": None})
        for o in tasks
        if o.id != t.id and o.mit_of == when and not o.is_archived
    ]
    ch: Fields = {"mit_of": when}
    if when == ctx.today:
        ch |= {"day": "today"} | _leaving_waiting(t)
    elif when == ctx.next:
        ch |= {"day": "tomorrow"} | _leaving_waiting(t)
        if t.status == "blocked":
            ch["status"] = "not_started"
    ops.append((t.id, ch))
    return ops


def unset_mit(t: Task) -> list[Op]:
    return [(t.id, {"mit_of": None})]


def edit(t: Task, title: str, due: date | None) -> list[Op]:
    """Título y fecha; no cambia la columna."""
    return [(t.id, {"title": title, "due": due})]


def delete(t: Task) -> list[Op]:
    return [(t.id, {"status": "archived"})]


def new_task(
    title: str,
    ctx: DayCtx,
    *,
    due: date | None = None,
    effort: str | None = None,
    inbox_id: str | None = None,
    to: str | None = None,
) -> Fields:
    """Campos de una tarea nueva: En espera por defecto; Hoy con ``to='today'`` o ``due`` = hoy."""
    f: Fields = {"title": title, "status": "not_started", "due": due, "effort": effort}
    if inbox_id is not None:
        f["inbox_source"] = inbox_id
    if to == "today" or due == ctx.today:
        f["day"] = "today"
    else:
        f |= {"day": "waiting", "waiting_since": ctx.today}
    return f


# --- Cerrar el día (SPEC §6) -------------------------------------------------------------


def _carry_out(t: Task, day: date) -> Fields:
    """Sacar de Hoy algo no hecho: delegadas → Delegadas; el resto → En espera; ``postponed + 1``."""
    ch: Fields = {"postponed": t.postponed + 1}
    if t.is_delegated:
        ch["day"] = None
    else:
        ch["day"] = "waiting"
        if t.waiting_since is None:
            ch["waiting_since"] = day
    return ch


def pending_today(tasks: Iterable[Task]) -> list[Task]:
    return [t for t in tasks if column(t) == TODAY and t.is_open]


def close_day(tasks: Iterable[Task], ctx: DayCtx) -> list[Op]:
    return [(t.id, _carry_out(t, ctx.today)) for t in pending_today(tasks)]


def _due_next(t: Task, today: date, nxt: date) -> bool:
    return (
        t.is_open
        and t.status != "blocked"
        and t.due is not None
        and today < t.due <= nxt
        and t.day not in ("today", "tomorrow")
    )


def close_start(tasks: Iterable[Task], ctx: DayCtx, already: set[str]) -> list[Op]:
    """Al abrir el cierre: lo que vence el siguiente laborable entra en Mañana, una vez por tarea y día."""
    return [
        (t.id, {"day": "tomorrow"} | _leaving_waiting(t))
        for t in tasks
        if t.id not in already and _due_next(t, ctx.today, ctx.next)
    ]


# --- Job nocturno (SPEC §7) ----------------------------------------------------------------


def step_a(tasks: Iterable[Task], ctx: DayCtx, closed: date | None) -> list[Op]:
    """Si el laborable anterior no se cerró, lo pendiente de Hoy sale de Hoy (como al cerrar)."""
    if closed is not None and closed >= ctx.prev:
        return []
    return [(t.id, _carry_out(t, ctx.prev)) for t in pending_today(tasks)]


def step_b(tasks: Iterable[Task], ctx: DayCtx, keep: Iterable[str] = ()) -> list[Op]:
    """Mañana → Hoy; las completadas que estaban en Mañana pierden la columna.

    ``keep``: ids que el paso f (o abrir el cierre) ya metió hoy en Mañana para el siguiente
    laborable; no se suben al repetir el día (``--rerun-today``).
    """
    keep = set(keep)
    ops: list[Op] = []
    for t in tasks:
        if t.is_archived or t.day != "tomorrow" or t.id in keep:
            continue
        if t.is_completed:
            ops.append((t.id, {"day": None}))
        else:
            ops.append((t.id, {"day": "today"} | _leaving_waiting(t)))
    return ops


def step_c(tasks: Iterable[Task], ctx: DayCtx) -> list[Op]:
    """Abiertas con ``due`` en (P, T] fuera de Hoy → Hoy. Lo vencido antes de P no sube."""
    return [
        (t.id, {"day": "today"} | _leaving_waiting(t))
        for t in tasks
        if t.is_open and t.due is not None and ctx.prev < t.due <= ctx.today and t.day != "today"
    ]


def step_d(tasks: Iterable[Task], ctx: DayCtx) -> list[Op]:
    """Delegadas con ``follow_up`` en (P, T] → Hoy (con candado)."""
    return [
        (t.id, {"day": "today"} | _leaving_waiting(t))
        for t in tasks
        if t.is_delegated and ctx.prev < t.follow_up <= ctx.today and t.day != "today"
    ]


def step_e(tasks: Iterable[Task], ctx: DayCtx) -> list[Op]:
    """Completadas: quitar la columna."""
    return [(t.id, {"day": None}) for t in tasks if t.is_completed and t.day is not None]


def step_f(tasks: Iterable[Task], ctx: DayCtx) -> list[Op]:
    """Abiertas no delegadas con ``due`` en (T, N] fuera de Hoy y Mañana → Mañana."""
    return [
        (t.id, {"day": "tomorrow"} | _leaving_waiting(t))
        for t in tasks
        if _due_next(t, ctx.today, ctx.next)
    ]


def step_h(tasks: Iterable[Task], ctx: DayCtx) -> list[Op]:
    """Completadas a mano en el almacén sin ``completed_on``: el día lógico de su última edición."""
    return [
        (t.id, {"completed_on": ctx.cal.logical_day(t.last_edited)})
        for t in tasks
        if t.is_completed and t.completed_on is None and t.last_edited is not None
    ]


def _last_dom(d: date) -> int:
    return _cal.monthrange(d.year, d.month)[1]


def recurring_hits(tpl: Recurring, d: date, ctx: DayCtx) -> bool:
    if tpl.freq == "workday":
        return ctx.cal.is_workday(d)
    if tpl.freq == "weekly":
        return d.weekday() == tpl.weekday
    if tpl.freq == "monthly":
        return d.day == min(tpl.day or 1, _last_dom(d))
    return False


def recurring_due(tpl: Recurring, ctx: DayCtx) -> bool:
    """¿Toca la plantilla en la ventana (P, T]? (lo del fin de semana o festivo sale el siguiente laborable)."""
    return any(recurring_hits(tpl, d, ctx) for d in ctx.cal.iter_days(ctx.prev, ctx.today) if d > ctx.prev)


def step_r(
    tasks: Iterable[Task],
    ctx: DayCtx,
    templates: Iterable[Recurring],
    recur: dict[str, dict[str, str]],
) -> list[tuple[str, Fields]]:
    """Repetitivas que tocan hoy → ``[(id de plantilla, campos de la tarea nueva)]``.

    ``recur`` = ``{plantilla: {"task": id, "date": "AAAA-MM-DD"}}`` (``state.json``) evita duplicados en
    reintentos; tampoco se crea otra si la anterior de esa plantilla sigue abierta.
    """
    by_id = {t.id: t for t in tasks}
    out: list[tuple[str, Fields]] = []
    for tpl in templates:
        if not recurring_due(tpl, ctx):
            continue
        last = recur.get(tpl.id) or {}
        if last.get("date") == ctx.today.isoformat() and not last.get("pending"):
            continue
        prev = by_id.get(last.get("task", ""))
        if prev is not None and prev.is_open:
            continue
        out.append((tpl.id, {"title": tpl.title, "status": "not_started", "day": "today"}))
    return out


JOB_STEPS = ("a", "b", "c", "d", "e", "f", "r", "h")
