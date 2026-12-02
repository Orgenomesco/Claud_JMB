"""TESTS §1.5 · Privacidad: registro de uso, logs sin contenido y retención."""

from __future__ import annotations

import io
import json
import stat
from datetime import date, datetime, timezone

import pytest

from planner.events import EventLog, sanitize
from planner.log import Logger, log
from planner.ux_report import report
from tests.apiutil import make_env, token
from tests.helpers import MON, WED, local

SENTINEL = "Título Centinela Secreto 7f3a"


# 46
def test_events_drop_unknown_and_long_fields(tmp_path):
    env = make_env(tmp_path, local(WED, 10))
    body = {"events": [
        {"ev": "click", "el": "menu:tomorrow", "x": 12.345, "y": 80, "title": SENTINEL,
         "dev": "iphone", "sid": "abc123", "n_today": 4, "extra": {"a": 1}},
        {"ev": "action", "op": "move", "via": "drag", "el": "x" * 61, "code": SENTINEL},
        {"ev": "INVALID EV", "x": 1},
        {"ev": "session", "standalone": True, "os": "iOS"},
        "no es un objeto",
    ]}
    r = env.post("/api/events", body)
    assert r.json() == {"stored": 3}
    lines = [json.loads(l) for l in
             (tmp_path / "events" / f"{datetime(2027, 1, 13):%Y-%m}.jsonl").read_text().splitlines()]
    assert lines[0]["ev"] == "click" and lines[0]["el"] == "menu:tomorrow"
    assert lines[0]["x"] == 12.35 and lines[0]["n_today"] == 4
    assert "title" not in lines[0] and "extra" not in lines[0]
    assert "el" not in lines[1] and "code" not in lines[1]  # demasiado largo / no es un identificador
    assert lines[2]["standalone"] == 1
    assert SENTINEL not in json.dumps(lines)
    f = tmp_path / "events" / f"{datetime(2027, 1, 13):%Y-%m}.jsonl"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_events_limits(tmp_path):
    env = make_env(tmp_path, local(WED, 10))
    assert env.post("/api/events", {"events": [{"ev": "x"}] * 201}).status_code == 400
    assert env.post("/api/events", {"events": "x"}).status_code == 400
    assert env.post("/api/events", {"events": [{"ev": "x"}] * 200}).json() == {"stored": 200}


def test_sanitize_rejects_spaces_in_text_fields():
    assert sanitize({"ev": "click", "el": "Comprar pan"}) == {"ev": "click"}
    assert sanitize({"ev": "a" * 41}) is None
    assert sanitize({"ev": "ok", "x": float("nan"), "y": True}) == {"ev": "ok", "y": 1}


# 47 · ningún log contiene títulos, notas, nombres ni tokens
def test_logs_never_contain_content(tmp_path, capsys):
    env = make_env(tmp_path, local(WED, 10))
    lines: list[str] = []
    log.sinks.append(lines.append)
    try:
        tok = token()
        note = env.post("/api/inbox", {"title": SENTINEL, "notes": SENTINEL}).json()
        t = env.post("/api/tasks", {"title": SENTINEL, "inbox_id": note["id"]}).json()
        env.post(f"/api/tasks/{t['id']}", {"op": "edit", "title": SENTINEL + " 2", "due": None})
        env.post(f"/api/tasks/{t['id']}", {"op": "delegate", "name": "Persona Centinela",
                                           "date": "2027-01-20"})
        env.post("/api/batch", {"ops": [{"kind": "create", "tmp": "tmp-1", "body": {"title": SENTINEL}}]})
        env.post("/api/settings", {"recurring": [{"id": "r1", "title": SENTINEL, "freq": "workday"}]})
        env.client.get("/api/board", headers={"Cf-Access-Jwt-Assertion": "x" + tok})
        env.get("/api/board")
        env.get("/api/history?weeks=4")
        env.post("/api/close", {"date": WED.isoformat()})
    finally:
        log.sinks.remove(lines.append)
    out = "\n".join(lines) + capsys.readouterr().out
    assert lines, "debería haber logs"
    for needle in (SENTINEL, "Centinela", "Persona", tok[:20], t["id"], note["id"], "persona@"):
        assert needle not in out, needle
    assert "[task_action] op=delegate" in out
    assert "path=/api/tasks/{id}" in out


def test_logger_masks_unsafe_values():
    buf = io.StringIO()
    Logger(buf)("x", title="Comprar pan", n=3, d=date(2027, 1, 1), ok=True, empty=None)
    assert buf.getvalue().strip() == "[x] title=? n=3 d=2027-01-01 ok=true empty=-"


# 48 · retención
def test_retention_six_months(tmp_path):
    ev = EventLog(tmp_path)
    for name in ("2026-06.jsonl", "2026-07.jsonl", "2026-12.jsonl", "2027-01.jsonl", "notas.txt"):
        (tmp_path / "events").mkdir(exist_ok=True)
        (tmp_path / "events" / name).write_text("")
    removed = ev.purge(date(2027, 1, 13))
    assert sorted(removed) == ["2026-06.jsonl", "2026-07.jsonl"]
    left = sorted(p.name for p in (tmp_path / "events").iterdir())
    assert left == ["2026-12.jsonl", "2027-01.jsonl", "notas.txt"]
    # Seis meses incluido el actual: de agosto de 2026 a enero de 2027.
    (tmp_path / "events" / "2026-08.jsonl").write_text("")
    assert ev.purge(date(2027, 1, 13)) == []


def test_ux_report():
    events = [
        {"ev": "close_done", "dur_ms": 240000, "sid": "a"},
        {"ev": "close_done", "dur_ms": 420000, "sid": "a"},
        {"ev": "close_abandon", "sid": "b"},
        {"ev": "action", "via": "drag"}, {"ev": "action", "via": "menu"},
        {"ev": "undo"}, {"ev": "click", "el": "menu:tomorrow"},
        {"ev": "click", "el": "none", "x": 10, "y": 90},
    ]
    r = report(events)
    assert "≤ 5 min: 1/2" in r and "arrastre 1 · menú 1" in r and "menu:tomorrow (1)" in r
    assert "abandonados: 1" in r and "Toques en zona muerta" in r


def test_events_reject_id_like_values():
    tid = "3f2b8c1e-9a7d-4e21-b0c4-5d6e7f8a9b0c"
    assert sanitize({"ev": "click", "el": tid}) == {"ev": "click"}
    assert sanitize({"ev": "click", "el": "card:" + tid[:13]}) == {"ev": "click"}
    assert sanitize({"ev": "click", "code": "tmp-k3j2"}) == {"ev": "click"}
    assert sanitize({"ev": "click", "code": "deadbeefcafe1234"}) == {"ev": "click"}
    assert sanitize({"ev": "click", "el": "menu:tomorrow", "sid": "a1b2c3d4e5f60718"}) == {
        "ev": "click", "el": "menu:tomorrow", "sid": "a1b2c3d4e5f60718"}
    assert sanitize({"ev": "click", "el": "attempt-1"}) == {"ev": "click", "el": "attempt-1"}
