"""TESTS §1.2 · Reglas."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from planner import rules as R
from planner.config import DayOff
from planner.model import apply_ops
from tests.helpers import FRI, MON, NEXT_MON, SAT, THU, TUE, WED, ctx_on, local, make_cal, task


def one(ops):
    assert len(ops) == 1
    return ops[0][1]


# 9
@pytest.mark.parametrize(
    "kw, col",
    [
        ({"day": "today"}, R.TODAY),
        ({"day": "today", "status": "completed"}, R.TODAY),
        ({"day": "tomorrow"}, R.TOMORROW),
        ({"status": "blocked", "follow_up": FRI}, R.DELEGATED),
        ({"status": "completed"}, None),
        ({"status": "completed", "day": "waiting"}, None),
        ({"status": "archived", "day": "today"}, None),
        ({}, R.WAITING),
        ({"day": "waiting"}, R.WAITING),
        ({"status": "blocked"}, R.WAITING),  # bloqueada sin seguimiento no es delegada
        ({"status": "doing"}, R.WAITING),
    ],
)
def test_classification(kw, col):
    assert R.column(task(**kw)) == col


# 10
def test_decide_after_three_days():
    ctx = ctx_on(THU)
    assert R.needs_decision(task(day="waiting", waiting_since=MON), ctx)  # mar, mié, jue = 3
    assert not R.needs_decision(task(day="waiting", waiting_since=TUE), ctx)  # 2
    assert not R.needs_decision(task(waiting_since=MON, due=NEXT_MON), ctx)  # agendada
    assert not R.needs_decision(task(day="today", waiting_since=MON), ctx)


def test_decide_uses_created_when_no_waiting_since():
    ctx = ctx_on(THU)
    # Creada el lunes a las 10:00 (Madrid) → 3 días.
    t = task(created=local(MON, 10).astimezone(timezone.utc))
    assert R.waiting_days(t, ctx) == 3 and R.needs_decision(t, ctx)
    # Creada el lunes a las 02:00 con cambio de día a las 04:00 → cuenta como domingo → 4.
    t2 = task(created=local(MON, 2).astimezone(timezone.utc))
    assert R.waiting_days(t2, ctx) == 4


# 11
def test_decide_skips_holidays_and_days_off_but_counts_weekends():
    cal = make_cal(days_off=(DayOff(WED, WED),))
    ctx = ctx_on(THU, cal)
    t = task(waiting_since=MON)
    assert R.waiting_days(t, ctx) == 2 and not R.needs_decision(t, ctx)
    weekend = task(waiting_since=FRI)
    assert R.waiting_days(weekend, ctx_on(NEXT_MON)) == 3  # sáb, dom, lun


# 12
def test_waiting_order():
    ctx = ctx_on(NEXT_MON)
    t0 = datetime(2027, 1, 1, tzinfo=timezone.utc)
    d5 = task("d5", waiting_since=NEXT_MON - timedelta(days=5))
    d3 = task("d3", waiting_since=NEXT_MON - timedelta(days=3))
    due_early = task("due1", waiting_since=SAT, due=MON)
    due_late = task("due2", waiting_since=SAT, due=WED)
    nodate_old = task("old", waiting_since=SAT, created=t0)
    nodate_new_b = task("b", waiting_since=SAT, created=t0 + timedelta(days=1))
    nodate_new_a = task("a", waiting_since=SAT, created=t0 + timedelta(days=1))
    sched_far = task("s2", waiting_since=SAT, due=NEXT_MON + timedelta(days=9))
    sched_near = task("s1", waiting_since=SAT, due=NEXT_MON + timedelta(days=2))
    today_t = task("hoy", day="today")
    shuffled = [sched_far, nodate_new_b, today_t, d3, due_late, nodate_old, sched_near, d5,
                nodate_new_a, due_early]
    got = [t.title for t in R.sort_waiting(shuffled, ctx)]
    assert got == ["d5", "d3", "due1", "due2", "old", "a", "b", "s1", "s2"]


# 13
def test_waiting_since_on_enter_and_leave():
    ctx = ctx_on(WED)
    t = task(day="today")
    assert one(R.move(t, "waiting", ctx)) == {"day": "waiting", "waiting_since": WED}
    w = task(day="waiting", waiting_since=MON)
    assert one(R.move(w, "waiting", ctx)) == {"day": "waiting"}  # no cambia
    assert one(R.move(w, "today", ctx)) == {"day": "today", "waiting_since": None}
    assert one(R.move(w, "tomorrow", ctx)) == {"day": "tomorrow", "waiting_since": None}
    with pytest.raises(ValueError):
        R.move(w, "yesterday", ctx)


# 14
def test_schedule():
    ctx = ctx_on(WED)
    w = task(day="waiting", waiting_since=MON)
    assert one(R.schedule(w, WED, ctx)) == {"due": WED, "day": "today", "waiting_since": None}
    ch = one(R.schedule(w, NEXT_MON, ctx))
    assert ch == {"due": NEXT_MON, "day": None, "waiting_since": None}
    [after] = apply_ops([w], R.schedule(w, NEXT_MON, ctx))
    assert R.column(after) == R.WAITING and R.is_scheduled(after, ctx)


# 15
def test_delegate_and_manual_move_out():
    ctx = ctx_on(WED)
    w = task(day="waiting", waiting_since=MON)
    ch = one(R.delegate(w, "Ana", FRI, ctx))
    assert ch == {"status": "blocked", "delegated_to": "Ana", "follow_up": FRI, "day": None,
                  "waiting_since": None}
    [d] = apply_ops([w], R.delegate(w, "Ana", FRI, ctx))
    assert R.column(d) == R.DELEGATED
    assert one(R.delegate(w, "Ana", WED, ctx))["day"] == "today"
    locked = d.apply({"day": "today"})
    assert R.is_locked(locked)
    assert one(R.move(locked, "waiting", ctx))["status"] == "not_started"
    assert one(R.move(locked, "tomorrow", ctx))["status"] == "not_started"
    assert "status" not in one(R.move(d, "today", ctx))


# 16
def test_mit_unique_per_date():
    ctx = ctx_on(WED)
    a = task("a", mit_of=WED, day="today")
    b = task("b", day="waiting", waiting_since=MON)
    archived = task("x", mit_of=WED, status="archived")
    ops = R.set_mit(b, WED, [a, b, archived], ctx)
    assert ops[0] == (a.id, {"mit_of": None})  # primero se quita
    assert ops[-1] == (b.id, {"mit_of": WED, "day": "today", "waiting_since": None})
    assert len(ops) == 2
    after = apply_ops([a, b], ops)
    assert [t.mit_of for t in after] == [None, WED]


def test_mit_for_next_workday_on_delegated_becomes_not_started():
    ctx = ctx_on(WED)
    d = task(status="blocked", delegated_to="Ana", follow_up=NEXT_MON)
    ch = one(R.set_mit(d, THU, [d], ctx))
    assert ch == {"mit_of": THU, "day": "tomorrow", "status": "not_started"}
    other = one(R.set_mit(d, NEXT_MON, [d], ctx))
    assert other == {"mit_of": NEXT_MON}  # otra fecha: solo pone mit_of
    assert one(R.unset_mit(d)) == {"mit_of": None}


# 17
def test_complete_uses_logical_day():
    cal = make_cal(day_change="04:00")
    at_2am_thursday = local(THU, 2)
    today = cal.logical_day(at_2am_thursday)
    assert today == WED
    ctx = ctx_on(today, cal)
    t = task(day="today")
    assert one(R.complete(t, True, ctx)) == {"status": "completed", "completed_on": WED}
    done = t.apply({"status": "completed", "completed_on": WED})
    assert one(R.complete(done, False, ctx)) == {"status": "not_started", "completed_on": None}
    # Reabrir algo que no está hecho no hace nada (no le quita la delegación).
    delegated = task(status="blocked", delegated_to="Ana", follow_up=FRI)
    assert R.complete(delegated, False, ctx) == []


# 18
def test_close_day():
    ctx = ctx_on(WED)
    pending = task("p", day="today", postponed=1)
    delegated = task("d", day="today", status="blocked", delegated_to="Ana", follow_up=WED)
    done = task("ok", day="today", status="completed", completed_on=WED)
    other = task("w", day="waiting", waiting_since=MON)
    ops = dict(R.close_day([pending, delegated, done, other], ctx))
    assert ops == {
        pending.id: {"postponed": 2, "day": "waiting", "waiting_since": WED},
        delegated.id: {"postponed": 1, "day": None},
    }
    after = {t.title: t for t in apply_ops([pending, delegated], list(ops.items()))}
    assert R.column(after["p"]) == R.WAITING and R.column(after["d"]) == R.DELEGATED


def test_close_start_moves_due_next_once():
    ctx = ctx_on(FRI)
    due_mon = task("lunes", day="waiting", waiting_since=MON, due=NEXT_MON)
    due_sat = task("sábado", due=SAT)
    delegated = task("del", status="blocked", follow_up=NEXT_MON, due=NEXT_MON)
    later = task("luego", due=NEXT_MON + timedelta(days=1))
    already = task("ya", due=NEXT_MON)
    ops = dict(R.close_start([due_mon, due_sat, delegated, later, already], ctx, {already.id}))
    assert set(ops) == {due_mon.id, due_sat.id}
    assert ops[due_mon.id] == {"day": "tomorrow", "waiting_since": None}


def test_new_task_fields():
    ctx = ctx_on(WED)
    assert R.new_task("x", ctx) == {"title": "x", "status": "not_started", "due": None,
                                    "effort": None, "day": "waiting", "waiting_since": WED}
    assert R.new_task("x", ctx, to="today")["day"] == "today"
    f = R.new_task("x", ctx, due=WED, effort="S", inbox_id="n1")
    assert f["day"] == "today" and "waiting_since" not in f and f["inbox_source"] == "n1"


def test_edit_and_delete_do_not_change_column():
    t = task(day="today")
    assert one(R.edit(t, "nuevo", None)) == {"title": "nuevo", "due": None}
    assert one(R.delete(t)) == {"status": "archived"}


def test_today_sections():
    ctx = ctx_on(WED)
    assert R.today_section(task(day="today", mit_of=WED), ctx) == "mit"
    assert R.today_section(task(day="today", due=WED), ctx) == "scheduled"
    assert R.today_section(task(day="today", status="blocked", follow_up=WED), ctx) == "scheduled"
    assert R.today_section(task(day="today"), ctx) == "rest"
    assert R.today_section(task(day="today", status="completed"), ctx) == "done"
