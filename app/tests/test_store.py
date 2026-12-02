"""TESTS §1.6 · Adaptador: el mismo contrato para SQLite y el almacén falso."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from planner.model import Task
from planner.store.base import RateLimiter, RetryingStore, StoreError
from planner.store.memory import MemoryStore
from planner.store.sqlite import SqliteStore

T0 = datetime(2027, 1, 11, 9, 30, 15, 123000, tzinfo=timezone.utc)


class Tick:
    def __init__(self):
        self.t = T0

    def __call__(self):
        self.t += timedelta(seconds=1)
        return self.t


@pytest.fixture(params=["sqlite", "memory"])
def store(request, tmp_path):
    tick = Tick()
    if request.param == "sqlite":
        s = SqliteStore(tmp_path / "planner.db", now=tick)
        yield s
        s.close()
    else:
        yield MemoryStore(now=tick)


# 49 · ida y vuelta de cada tipo de campo
def test_round_trip_all_field_types(store):
    note = store.create("inbox", {"title": "nota", "notes": "texto", "status": "to_triage"})
    fields = {
        "title": "Título con acentos ñ",
        "status": "blocked",  # select
        "day": "waiting",
        "waiting_since": date(2027, 1, 11),  # fecha
        "mit_of": date(2027, 1, 12),
        "due": date(2027, 1, 13),
        "effort": "L",
        "delegated_to": "Ana",  # texto
        "follow_up": date(2027, 1, 14),
        "inbox_source": note["id"],  # relación
        "completed_on": None,
        "postponed": 3,  # número
    }
    row = store.create("tasks", fields)
    got = store.get(row["id"])
    assert got["_db"] == "tasks"
    for k, v in fields.items():
        assert got[k] == v, k
    assert isinstance(got["created"], datetime) and got["created"].tzinfo is not None
    assert isinstance(got["last_edited"], datetime)
    t = Task.from_row(got)
    assert t.due == date(2027, 1, 13) and t.postponed == 3
    # Relación inversa en Inbox.
    n = store.get(note["id"])
    assert n["_db"] == "inbox" and n["tasks"] == [row["id"]]
    assert n["notes"] == "texto" and n["status"] == "to_triage"


def test_update_and_clear_fields(store):
    row = store.create("tasks", {"title": "a", "due": date(2027, 1, 13), "day": "today"})
    before = row["last_edited"]
    upd = store.update(row["id"], {"due": None, "day": None, "postponed": 1})
    assert upd["due"] is None and upd["day"] is None and upd["postponed"] == 1
    assert upd["last_edited"] > before


def test_archive_keeps_row(store):
    row = store.create("tasks", {"title": "a"})
    store.archive(row["id"])
    assert store.get(row["id"])["status"] == "archived"


def test_unknown_and_readonly_fields_rejected(store):
    with pytest.raises(StoreError) as e:
        store.create("tasks", {"title": "a", "secret": 1})
    assert e.value.status == 400
    row = store.create("tasks", {"title": "a"})
    for bad in ({"id": "x"}, {"created": T0}, {"last_edited": T0}):
        with pytest.raises(StoreError):
            store.update(row["id"], bad)


def test_validation_errors_are_store_errors(store):
    for bad in ({"title": ""}, {"title": "x" * 501}, {"title": "a", "status": "nope"},
                {"title": "a", "effort": "XL"}, {"title": "a", "inbox_source": "0" * 36}):
        with pytest.raises(StoreError) as e:
            store.create("tasks", bad)
        assert e.value.status == 400


def test_mit_conflict(store):
    store.create("tasks", {"title": "a", "mit_of": date(2027, 1, 11)})
    with pytest.raises(StoreError) as e:
        store.create("tasks", {"title": "b", "mit_of": date(2027, 1, 11)})
    assert e.value.status == 409


def test_get_missing(store):
    with pytest.raises(StoreError) as e:
        store.get("00000000-0000-0000-0000-000000000000")
    assert e.value.status == 404


# 50 · filtros soportados y orden
@pytest.fixture
def seeded(store):
    s = store
    note = s.create("inbox", {"title": "n"})
    rows = {
        "a": s.create("tasks", {"title": "a", "day": "today", "due": date(2027, 1, 12)}),
        "b": s.create("tasks", {"title": "b", "day": "waiting", "due": date(2027, 1, 10)}),
        "c": s.create("tasks", {"title": "c", "status": "completed", "inbox_source": note["id"]}),
        "d": s.create("tasks", {"title": "d", "day": "tomorrow", "due": date(2027, 1, 14)}),
    }
    return s, rows


def titles(rows):
    return [r["title"] for r in rows]


def test_filters(seeded):
    s, rows = seeded
    q = lambda f, sort=None: titles(s.query("tasks", f, sort))  # noqa: E731
    by = [("title", "asc")]
    assert q({"field": "day", "op": "eq", "value": "today"}) == ["a"]
    assert q({"field": "status", "op": "ne", "value": "completed"}, by) == ["a", "b", "d"]
    assert q({"field": "day", "op": "empty"}) == ["c"]
    assert q({"field": "due", "op": "not_empty"}, by) == ["a", "b", "d"]
    assert q({"field": "due", "op": "gte", "value": date(2027, 1, 12)}, by) == ["a", "d"]
    assert q({"field": "due", "op": "eq", "value": date(2027, 1, 10)}) == ["b"]
    assert q({"field": "inbox_source", "op": "not_empty"}) == ["c"]
    cutoff = rows["b"]["last_edited"]
    assert q({"field": "last_edited", "op": "gte", "value": cutoff}, by) == ["b", "c", "d"]
    both = {"and": [{"field": "status", "op": "ne", "value": "completed"},
                    {"or": [{"field": "day", "op": "eq", "value": "today"},
                            {"field": "day", "op": "eq", "value": "tomorrow"}]}]}
    assert q(both, by) == ["a", "d"]
    assert q(None, by) == ["a", "b", "c", "d"]


def test_sort_empty_last(seeded):
    s, _ = seeded
    assert titles(s.query("tasks", None, [("due", "asc")])) == ["b", "a", "d", "c"]
    assert titles(s.query("tasks", None, [("due", "desc")])) == ["d", "a", "b", "c"]
    assert titles(s.query("tasks", None, [("day", "asc"), ("title", "desc")])) == ["a", "d", "b", "c"]


@pytest.mark.parametrize(
    "f",
    [
        {"field": "title; DROP TABLE tasks", "op": "eq", "value": 1},
        {"field": "day", "op": "like", "value": "%"},
        {"field": "day", "op": "eq"},
        {"and": "x"},
        {"and": [], "or": []},
    ],
)
def test_bad_filters_rejected(store, f):
    with pytest.raises(StoreError) as e:
        store.query("tasks", f)
    assert e.value.status == 400


def test_bad_sort_and_db_rejected(store):
    with pytest.raises(StoreError):
        store.query("tasks", None, [("title", "sideways")])
    with pytest.raises(StoreError):
        store.query("users")


def test_inbox_query(store):
    a = store.create("inbox", {"title": "a"})
    store.create("inbox", {"title": "b", "status": "archived"})
    store.create("tasks", {"title": "t1", "inbox_source": a["id"]})
    store.create("tasks", {"title": "t2", "inbox_source": a["id"]})
    visible = store.query("inbox", {"or": [{"field": "status", "op": "empty"},
                                           {"field": "status", "op": "eq", "value": "to_triage"}]})
    assert titles(visible) == ["a"] and len(visible[0]["tasks"]) == 2


def test_health(store):
    assert store.health() == "ok"


# 51 · reintentos, Retry-After y error común
class Flaky:
    """Store de mentira que falla con los errores dados y después responde."""

    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0

    def _go(self):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return {"ok": True}

    def query(self, db, filter=None, sort=None):
        return self._go()

    def get(self, id, consistent=True):
        return self._go()

    def create(self, db, fields):
        return self._go()

    def update(self, id, fields):
        return self._go()

    def archive(self, id):
        return self._go()

    def health(self):
        return "ok"


def make_retrying(inner, sleeps):
    return RetryingStore(inner, retries=4, base_delay=0.5, sleep=sleeps.append, rate=0)


def test_retry_after_is_respected():
    sleeps: list[float] = []
    inner = Flaky([StoreError(429, "rate_limited", retry_after=7.0)])
    assert make_retrying(inner, sleeps).query("tasks") == {"ok": True}
    assert sleeps == [7.0] and inner.calls == 2


def test_5xx_and_network_retried_with_backoff():
    sleeps: list[float] = []
    inner = Flaky([StoreError(503, "down"), StoreError(0, "timeout"), StoreError(500, "x")])
    assert make_retrying(inner, sleeps).update("id", {}) == {"ok": True}
    assert sleeps == [0.5, 1.0, 2.0]


def test_gives_up_after_retries():
    sleeps: list[float] = []
    inner = Flaky([StoreError(503, "down")] * 10)
    with pytest.raises(StoreError) as e:
        make_retrying(inner, sleeps).get("id")
    assert e.value.status == 503 and inner.calls == 5


def test_4xx_not_retried():
    sleeps: list[float] = []
    inner = Flaky([StoreError(400, "validation")])
    with pytest.raises(StoreError):
        make_retrying(inner, sleeps).update("id", {})
    assert inner.calls == 1 and sleeps == []


@pytest.mark.parametrize("err", [StoreError(0, "timeout"), StoreError(502, "bad_gateway")])
def test_create_not_retried_after_timeout_or_5xx(err):
    sleeps: list[float] = []
    inner = Flaky([err])
    with pytest.raises(StoreError):
        make_retrying(inner, sleeps).create("tasks", {"title": "x"})
    assert inner.calls == 1


@pytest.mark.parametrize("err", [StoreError(429, "rate_limited"), StoreError(0, "connect")])
def test_create_retried_when_surely_not_processed(err):
    sleeps: list[float] = []
    inner = Flaky([err])
    assert make_retrying(inner, sleeps).create("tasks", {"title": "x"}) == {"ok": True}
    assert inner.calls == 2


def test_rate_limiter_spaces_calls():
    now = [0.0]
    slept: list[float] = []

    def sleep(s):
        slept.append(round(s, 6))
        now[0] += s

    rl = RateLimiter(3, monotonic=lambda: now[0], sleep=sleep)
    for _ in range(4):
        rl.wait()
    assert slept == [round(1 / 3, 6)] * 3


def test_memory_store_failure_injection_and_stale_queries():
    m = MemoryStore()
    row = m.create("tasks", {"title": "a", "day": "today"})
    m.freeze_queries()
    m.update(row["id"], {"day": "waiting"})
    assert m.query("tasks")[0]["day"] == "today"  # consulta desfasada
    assert m.get(row["id"])["day"] == "waiting"  # lectura consistente
    m.thaw_queries()
    m.fail(StoreError(503, "down"))
    with pytest.raises(StoreError):
        m.query("tasks")
    assert m.query("tasks")[0]["day"] == "waiting"
    m.fail_always(StoreError(0, "connect"))
    assert m.health() == "error"
