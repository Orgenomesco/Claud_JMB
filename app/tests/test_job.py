"""TESTS §1.3 (26–32) · El proceso del job: estado, reanudación, ponerse al día, reintentos y avisos."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from time import time as _t

import pytest

from planner.clock import FixedClock
from planner.config import AppConfig, Recurring, Settings, SettingsFile
from planner.job import Job, retry_delay_min
from planner.state import StateFile, WriteLock
from planner.store.base import StoreError
from planner.store.memory import MemoryStore
from tests.helpers import FRI, MON, NEXT_MON, SAT, THU, TUE, WED, local


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, key, state):
        self.sent.append((key, state))
        return True


class FailOnQuery:
    """Envuelve el almacén y falla en la consulta número ``n`` (1 = primera)."""

    def __init__(self, inner, n, error=StoreError(503, "down")):
        self.inner, self.n, self.error, self.count = inner, n, error, 0

    def query(self, *a, **kw):
        self.count += 1
        if self.count == self.n:
            raise self.error
        return self.inner.query(*a, **kw)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def make_job(tmp_path, at: datetime, *, installed="2020-01-01", recurring=(), store=None):
    clock = FixedClock(at)
    store = store or MemoryStore(now=clock.now)
    state = StateFile(tmp_path)
    if installed:
        state.update(lambda s: s.__setitem__("installed", installed))
    sf = SettingsFile(tmp_path / "settings.json")
    sf.save(Settings(recurring=tuple(recurring)))
    job = Job(store=store, config=AppConfig(data_dir=tmp_path), clock=clock, state=state,
              settings_file=sf, lock=WriteLock(tmp_path), notifier=Recorder(),
              heartbeat_path=tmp_path / "heartbeat")
    return job, store, clock


def seed(store, **f):
    f.setdefault("title", "t")
    return store.seed("tasks", [f])[0]["id"]


def snapshot(store):
    return sorted((r["id"], r["day"], r["status"], r["waiting_since"], r["postponed"])
                  for r in store.all("tasks"))


def test_job_runs_at_00_05_not_before(tmp_path):
    job, store, clock = make_job(tmp_path, local(TUE, 0, 4))
    assert job.tick() == "early"
    clock.set(local(TUE, 0, 5))
    assert job.tick() == "done"
    st = job.state.load()["job"]
    assert st["date"] == TUE.isoformat() and st["steps"] == list("abcdefrh")
    assert (tmp_path / "heartbeat").exists()


# 26 · idempotencia
def test_running_twice_leaves_same(tmp_path):
    job, store, clock = make_job(tmp_path, local(FRI, 0, 10),
                                 recurring=[Recurring("r", "Correo", "workday")])
    seed(store, day="tomorrow")
    seed(store, day="today")
    seed(store, due=NEXT_MON)
    seed(store, status="blocked", delegated_to="Ana", follow_up=FRI)
    assert job.tick() == "done"
    first = snapshot(store)
    assert job.tick() == "done"
    assert snapshot(store) == first
    # Rehacerlo entero (pasado el día ya cerrado por el paso a) tampoco cambia nada.
    assert job.tick(rerun=True) == "done"
    assert snapshot(store) == first


# 27 · reanudación desde el paso que falló
def test_resume_from_failed_step(tmp_path):
    inner = MemoryStore()
    wrapped = FailOnQuery(inner, n=3)  # a=1, b=2, c=3
    job, _, clock = make_job(tmp_path, local(TUE, 0, 10), store=wrapped)
    t = seed(inner, day="tomorrow")
    assert job.tick() == "failed"
    st = job.state.load()["job"]
    assert st["steps"] == ["a", "b"] and st["attempts"] == 1 and st["error"] == "down"
    assert inner.get(t)["day"] == "today"
    assert job.tick() == "waiting_retry"
    clock.advance(minutes=5)
    assert job.tick() == "done"
    assert job.state.load()["job"]["steps"] == list("abcdefrh")
    assert wrapped.count == 3 + 6  # se reanudó en c: c, d, e, f, r, h


# 28 · ponerse al día
def test_catch_up_until_noon(tmp_path):
    job, store, clock = make_job(tmp_path, local(TUE, 9, 0))
    seed(store, day="tomorrow")
    assert job.tick() == "done"
    job2, store2, _ = make_job(tmp_path / "b", local(TUE, 12, 1))
    t = seed(store2, day="tomorrow")
    assert job2.tick() == "expired"
    assert store2.get(t)["day"] == "tomorrow"  # no aplicado
    assert job2.state.load()["job"]["expired"] is True
    assert job2.tick() == "expired"


# 29 · primera instalación
def test_not_on_install_day(tmp_path):
    job, store, clock = make_job(tmp_path, local(TUE, 0, 10), installed=None)
    t = seed(store, day="tomorrow")
    assert job.tick() == "install_day"
    assert job.state.load()["installed"] == TUE.isoformat()
    assert store.get(t)["day"] == "tomorrow"
    clock.set(local(WED, 0, 10))
    assert job.tick() == "done"


# 30 · fines de semana y festivos
def test_no_job_on_weekend_or_holiday(tmp_path):
    job, store, clock = make_job(tmp_path, local(SAT, 9))
    assert job.tick() == "off"
    clock.set(local(date(2026, 12, 8), 9))  # Inmaculada (festivo en Madrid)
    assert job.tick() == "off"
    clock.set(local(date(2026, 12, 9), 0, 10))
    assert job.tick() == "done"


# 31 · reintentos
def test_retry_schedule():
    assert [retry_delay_min(n, False) for n in range(1, 9)] == [5, 5, 5, 15, 15, 30, 30, 30]
    assert retry_delay_min(1, True) == 30


def test_retry_timing_in_job(tmp_path):
    inner = MemoryStore()
    job, _, clock = make_job(tmp_path, local(TUE, 0, 10), store=inner)
    inner.fail_always(StoreError(503, "down"))
    waits = []
    for _ in range(7):
        assert job.tick() == "failed"
        nr = datetime.fromisoformat(job.state.load()["job"]["next_retry"])
        waits.append(round((nr - clock.now()).total_seconds() / 60))
        clock.set(nr)
    assert waits == [5, 5, 5, 15, 15, 30, 30]
    inner.fail_always(StoreError(400, "rejected"))
    assert job.tick() == "failed"
    nr = datetime.fromisoformat(job.state.load()["job"]["next_retry"])
    assert round((nr - clock.now()).total_seconds() / 60) == 30


# 32 · rehacer el día
def test_rerun_today_after_noon(tmp_path):
    job, store, clock = make_job(tmp_path, local(TUE, 13, 0))
    t = seed(store, day="tomorrow")
    assert job.tick() == "expired"
    assert job.tick(rerun=True) == "done"
    assert store.get(t)["day"] == "today"


def test_step_a_and_carried(tmp_path):
    job, store, clock = make_job(tmp_path, local(TUE, 0, 10))
    p = seed(store, day="today")
    assert job.tick() == "done"
    assert store.get(p)["day"] == "waiting" and store.get(p)["postponed"] == 1
    assert store.get(p)["waiting_since"] == MON
    assert job.state.load()["carried"] == {"date": TUE.isoformat(), "ids": [p], "done": True}


def test_step_a_skipped_when_closed(tmp_path):
    job, store, clock = make_job(tmp_path, local(TUE, 0, 10))
    job.state.update(lambda s: s.__setitem__("closed", MON.isoformat()))
    p = seed(store, day="today")
    job.tick()
    assert store.get(p)["day"] == "today"


def test_step_f_records_auto_tomorrow_and_rerun_keeps_it(tmp_path):
    job, store, clock = make_job(tmp_path, local(FRI, 0, 10))
    t = seed(store, due=NEXT_MON, day="waiting", waiting_since=MON)
    job.tick()
    assert store.get(t)["day"] == "tomorrow"
    assert job.state.load()["auto_tomorrow"]["ids"] == [t]
    job.tick(rerun=True)
    assert store.get(t)["day"] == "tomorrow"  # no sube a Hoy al repetir


def test_recurring_created_once(tmp_path):
    job, store, clock = make_job(tmp_path, local(TUE, 0, 10),
                                 recurring=[Recurring("r", "Correo", "workday")])
    job.tick()
    job.tick(rerun=True)
    rows = [r for r in store.all("tasks") if r["title"] == "Correo"]
    assert len(rows) == 1 and rows[0]["day"] == "today"
    assert job.state.load()["recur"]["r"]["task"] == rows[0]["id"]


# Avisos (SPEC §8.5): solo al cambiar de estado
def test_job_alert_on_state_change(tmp_path):
    inner = MemoryStore()
    job, _, clock = make_job(tmp_path, local(TUE, 0, 10), store=inner)
    inner.fail(StoreError(503, "down"), times=1)
    job.tick()
    clock.set(local(TUE, 0, 29))
    job.check_alerts()
    assert job.notifier.sent == []
    clock.set(local(TUE, 0, 30))
    job.check_alerts()
    job.check_alerts()
    assert job.notifier.sent == [("job", "fail")]
    job.tick()  # el reintento termina
    job.check_alerts()
    assert job.notifier.sent == [("job", "fail"), ("job", "ok")]


def test_store_alert_after_30_min(tmp_path):
    inner = MemoryStore()
    job, _, clock = make_job(tmp_path, local(SAT, 10), store=inner)
    inner.fail_always(StoreError(503, "down"))
    job.check_alerts()
    clock.advance(minutes=29)
    job.check_alerts()
    assert job.notifier.sent == []
    clock.advance(minutes=1)
    job.check_alerts()
    assert job.notifier.sent == [("store", "fail")]
    inner.fail_always(None)
    job.check_alerts()
    assert job.notifier.sent[-1] == ("store", "ok")


def test_auth_alert_from_web_marker(tmp_path):
    job, _, clock = make_job(tmp_path, local(SAT, 10))
    since = (clock.now() - timedelta(minutes=31)).isoformat()
    job.state.update(lambda s: s.__setitem__("auth_down_since", since))
    job.check_alerts()
    assert ("auth", "fail") in job.notifier.sent


def test_alerts_disabled_without_channel(tmp_path):
    from planner.notify import NullNotifier, load_notifier

    assert isinstance(load_notifier(None), NullNotifier)
    assert isinstance(load_notifier(tmp_path / "nada.json"), NullNotifier)


# --- Correcciones de la revisión independiente -------------------------------------------


class FailOnUpdate:
    """Falla en la actualización número ``n``."""

    def __init__(self, inner, n):
        self.inner, self.n, self.count = inner, n, 0

    def update(self, *a, **kw):
        self.count += 1
        if self.count == self.n:
            raise StoreError(503, "down")
        return self.inner.update(*a, **kw)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_step_a_partial_failure_records_each_id_and_resumes(tmp_path):
    inner = MemoryStore()
    job, _, clock = make_job(tmp_path, local(TUE, 0, 10), store=FailOnUpdate(inner, 2))
    a = seed(inner, title="a", day="today")
    b = seed(inner, title="b", day="today")
    assert job.tick() == "failed"
    carried = job.state.load()["carried"]
    assert carried["done"] is False and len(carried["ids"]) == 1
    clock.advance(minutes=5)
    assert job.tick() == "done"
    carried = job.state.load()["carried"]
    assert carried["done"] is True and sorted(carried["ids"]) == sorted([a, b])
    assert inner.get(a)["day"] == "waiting" and inner.get(b)["day"] == "waiting"


def test_step_r_crash_between_create_and_record_does_not_duplicate(tmp_path):
    job, store, clock = make_job(tmp_path, local(TUE, 0, 10),
                                 recurring=[Recurring("r", "Correo", "workday")])
    # Simula un corte: quedó apuntada como pendiente y la tarea sí se creó.
    store.create("tasks", {"title": "Correo", "status": "not_started", "day": "today"})
    job.state.update(lambda s: s.__setitem__("recur", {"r": {"task": None, "date": TUE.isoformat(),
                                                             "pending": True}}))
    assert job.tick() == "done"
    rows = [r for r in store.all("tasks") if r["title"] == "Correo"]
    assert len(rows) == 1
    assert job.state.load()["recur"]["r"] == {"task": rows[0]["id"], "date": TUE.isoformat()}


def test_step_r_pending_without_task_creates_it(tmp_path):
    job, store, clock = make_job(tmp_path, local(TUE, 0, 10),
                                 recurring=[Recurring("r", "Correo", "workday")])
    job.state.update(lambda s: s.__setitem__("recur", {"r": {"task": None, "date": TUE.isoformat(),
                                                             "pending": True}}))
    job.tick()
    assert len([r for r in store.all("tasks") if r["title"] == "Correo"]) == 1


class FlakyNotifier:
    enabled = True

    def __init__(self):
        self.ok = False
        self.calls = []

    def send(self, key, state):
        self.calls.append((key, state))
        return self.ok


def test_alert_retried_until_sent(tmp_path):
    inner = MemoryStore()
    job, _, clock = make_job(tmp_path, local(SAT, 10), store=inner)
    job.notifier = FlakyNotifier()
    inner.fail_always(StoreError(503, "down"))
    job.check_alerts()
    clock.advance(minutes=30)
    job.check_alerts()
    job.check_alerts()
    assert job.notifier.calls == [("store", "fail"), ("store", "fail")]
    assert (job.state.load()["alerts"] or {}).get("store") is None
    job.notifier.ok = True
    job.check_alerts()
    job.check_alerts()
    assert job.notifier.calls[-1] == ("store", "fail") and len(job.notifier.calls) == 3
    assert job.state.load()["alerts"]["store"] == "fail"


def test_disabled_channel_still_records_state(tmp_path):
    from planner.notify import NullNotifier

    inner = MemoryStore()
    job, _, clock = make_job(tmp_path, local(SAT, 10), store=inner)
    job.notifier = NullNotifier()
    inner.fail_always(StoreError(503, "down"))
    job.check_alerts()
    clock.advance(minutes=30)
    job.check_alerts()
    assert job.state.load()["alerts"]["store"] == "fail"
