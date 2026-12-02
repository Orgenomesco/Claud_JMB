"""TESTS §1.3 · Pasos del job nocturno (reglas puras; el proceso y su estado van en la Fase 3)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from planner import rules as R
from planner.config import CalendarRef, Recurring
from planner.model import apply_ops
from tests.helpers import FRI, MON, NEXT_MON, SAT, SUN, THU, TUE, WED, ctx_on, local, make_cal, task

PREV_THU = date(2027, 1, 7)
PREV_FRI = date(2027, 1, 8)


def ids(ops):
    return {i for i, _ in ops}


# 19 + 20 · paso a
def test_step_a_only_if_not_closed():
    ctx = ctx_on(TUE)  # P = lunes
    pending = task("p", day="today")
    delegated = task("d", day="today", status="blocked", follow_up=MON)
    done = task("ok", day="today", status="completed")
    tasks = [pending, delegated, done]
    ops = R.step_a(tasks, ctx, closed=PREV_FRI)
    assert ids(ops) == {pending.id, delegated.id}
    assert dict(ops)[pending.id] == {"postponed": 1, "day": "waiting", "waiting_since": MON}
    assert dict(ops)[delegated.id] == {"postponed": 1, "day": None}
    assert R.step_a(tasks, ctx, closed=MON) == []
    assert ids(R.step_a(tasks, ctx, closed=None)) == {pending.id, delegated.id}


# 19 · paso b
def test_step_b_tomorrow_to_today():
    ctx = ctx_on(TUE)
    t = task("m", day="tomorrow")
    done = task("hecha", day="tomorrow", status="completed")
    gone = task("arch", day="tomorrow", status="archived")
    ops = dict(R.step_b([t, done, gone], ctx))
    assert ops == {t.id: {"day": "today"}, done.id: {"day": None}}


# 19 + 21 · paso c
def test_step_c_monday_collects_weekend_but_not_older():
    ctx = ctx_on(NEXT_MON)  # P = viernes 15
    sat = task("sáb", due=SAT, day="waiting", waiting_since=WED)
    sun = task("dom", due=SUN)
    mon = task("lun", due=NEXT_MON)
    old_thu = task("jue", due=THU)  # vencida antes de P: no sube
    fri = task("vie", due=FRI)  # = P: no entra en (P, T]
    in_today = task("ya", due=SUN, day="today")
    done = task("hecha", due=SUN, status="completed")
    ops = dict(R.step_c([sat, sun, mon, old_thu, fri, in_today, done], ctx))
    assert set(ops) == {sat.id, sun.id, mon.id}
    assert ops[sat.id] == {"day": "today", "waiting_since": None}


# 19 + 22 · paso d
def test_step_d_monday_collects_weekend_follow_ups():
    ctx = ctx_on(NEXT_MON)
    sat = task("sáb", status="blocked", delegated_to="Ana", follow_up=SAT)
    mon = task("lun", status="blocked", delegated_to="Ana", follow_up=NEXT_MON)
    later = task("mar", status="blocked", delegated_to="Ana", follow_up=NEXT_MON + timedelta(days=1))
    not_delegated = task("nd", status="not_started", follow_up=SAT)
    ops = R.step_d([sat, mon, later, not_delegated], ctx)
    assert ids(ops) == {sat.id, mon.id}
    after = apply_ops([sat], [o for o in ops if o[0] == sat.id])
    assert R.is_locked(after[0])


# 19 · paso e
def test_step_e_completed_lose_column():
    ctx = ctx_on(TUE)
    a = task(day="today", status="completed")
    b = task(day="waiting", status="completed")
    c = task(status="completed")
    d = task(day="today")
    assert ids(R.step_e([a, b, c, d], ctx)) == {a.id, b.id}


# 19 + 23 · paso f
def test_step_f_friday_prepares_monday():
    ctx = ctx_on(FRI)  # N = lunes 18
    mon = task("lun", due=NEXT_MON, day="waiting", waiting_since=WED)
    sat = task("sáb", due=SAT)
    delegated = task("del", due=NEXT_MON, status="blocked", follow_up=NEXT_MON)
    in_today = task("hoy", due=NEXT_MON, day="today")
    in_tomorrow = task("mañ", due=NEXT_MON, day="tomorrow")
    tue = task("mar", due=NEXT_MON + timedelta(days=1))
    done = task("hecha", due=NEXT_MON, status="completed")
    ops = dict(R.step_f([mon, sat, delegated, in_today, in_tomorrow, tue, done], ctx))
    assert set(ops) == {mon.id, sat.id}
    assert ops[mon.id] == {"day": "tomorrow", "waiting_since": None}


# 24 · paso r
@pytest.mark.parametrize(
    "tpl, today, due",
    [
        (Recurring("w", "diaria", "workday"), WED, True),
        (Recurring("k", "semanal", "weekly", weekday=2), WED, True),
        (Recurring("k", "semanal", "weekly", weekday=3), WED, False),
        (Recurring("k", "semanal sábado", "weekly", weekday=5), NEXT_MON, True),  # fin de semana → lunes
        (Recurring("m", "mensual 31", "monthly", day=31), date(2027, 4, 30), True),  # abril tiene 30
        (Recurring("m", "mensual 31", "monthly", day=31), date(2027, 4, 29), False),
        (Recurring("m", "mensual 31", "monthly", day=31), date(2027, 3, 1), True),  # 28 feb es domingo
        (Recurring("m", "mensual 30", "monthly", day=30), date(2028, 2, 29), True),  # bisiesto
        (Recurring("m", "mensual 15", "monthly", day=15), FRI, True),
        (Recurring("m", "mensual 16", "monthly", day=16), NEXT_MON, True),  # sábado 16 → lunes
    ],
)
def test_recurring_due(tpl, today, due):
    assert R.recurring_due(tpl, ctx_on(today)) is due


def test_monthly_february_last_day():
    tpl = Recurring("m", "mensual 31", "monthly", day=31)
    # 2027-02-26 viernes; 2027-03-01 lunes: (vie 26, lun 1] incluye el 28 de febrero.
    assert not R.recurring_due(tpl, ctx_on(date(2027, 2, 26)))
    assert R.recurring_due(tpl, ctx_on(date(2027, 3, 1)))


def test_step_r_no_duplicates():
    ctx = ctx_on(WED)
    tpl = Recurring("w", "Revisar correo", "workday")
    created = R.step_r([], ctx, [tpl], {})
    assert created == [("w", {"title": "Revisar correo", "status": "not_started", "day": "today"})]
    # Reintento el mismo día: no duplica.
    assert R.step_r([], ctx, [tpl], {"w": {"task": "x", "date": WED.isoformat()}}) == []
    # La de ayer sigue abierta: no crea otra.
    prev_open = task("Revisar correo", id="x", day="today")
    assert R.step_r([prev_open], ctx, [tpl], {"w": {"task": "x", "date": TUE.isoformat()}}) == []
    # La de ayer está hecha: crea.
    prev_done = prev_open.apply({"status": "completed"})
    assert len(R.step_r([prev_done], ctx, [tpl], {"w": {"task": "x", "date": TUE.isoformat()}})) == 1


# 25 · paso h
def test_step_h_sets_completed_on_from_last_edited():
    cal = make_cal(day_change="04:00")
    ctx = ctx_on(WED, cal)
    edited = local(WED, 2).astimezone(timezone.utc)  # 02:00 del miércoles = día lógico martes
    a = task(status="completed", last_edited=edited)
    b = task(status="completed", completed_on=MON, last_edited=edited)
    c = task(status="not_started", last_edited=edited)
    assert R.step_h([a, b, c], ctx) == [(a.id, {"completed_on": TUE})]


def test_steps_b_to_f_are_safe_to_repeat():
    """--rerun-today: los pasos b–f aplicados dos veces dejan lo mismo."""
    ctx = ctx_on(FRI)
    tasks = [
        task("m", day="tomorrow"),
        task("c", due=THU + timedelta(days=1)),
        task("d", status="blocked", delegated_to="Ana", follow_up=FRI),
        task("e", day="today", status="completed"),
        task("f", due=NEXT_MON),
        task("w", day="waiting", waiting_since=MON),
    ]

    auto_tomorrow: set[str] = set()

    def run(ts):
        ts = apply_ops(ts, R.step_b(ts, ctx, keep=auto_tomorrow))
        for step in (R.step_c, R.step_d, R.step_e):
            ts = apply_ops(ts, step(ts, ctx))
        f_ops = R.step_f(ts, ctx)
        auto_tomorrow.update(ids(f_ops))
        return apply_ops(ts, f_ops)

    once = run(tasks)
    assert run(once) == once
    cols = {t.title: R.column(t) for t in once}
    assert cols == {"m": "today", "c": "today", "d": "today", "e": None, "f": "tomorrow",
                    "w": "waiting"}


def test_holiday_monday_job_window():
    """Lunes 7 y martes 8 de diciembre de 2026 festivos en Madrid: el miércoles recoge desde el viernes."""
    cal = make_cal(calendars=(CalendarRef("ES", "MD"),))
    ctx = R.DayCtx.of(cal, date(2026, 12, 9))
    assert ctx.prev == date(2026, 12, 4)
    t = task(due=date(2026, 12, 8))
    assert ids(R.step_c([t], ctx)) == {t.id}
