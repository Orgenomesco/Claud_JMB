"""La API con el adaptador SQLite real (como en producción), servida desde el pool de hilos.

Detectado en la prueba del contenedor: la conexión SQLite se creaba en un hilo y se usaba desde otros.
"""

from __future__ import annotations

import threading
from datetime import date

import pytest

from tests.apiutil import make_env
from tests.helpers import MON, WED, local

NOW = local(WED, 10)


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path, NOW, sqlite=True)


def test_health_and_board(env):
    assert env.client.get("/health").json() == {"ok": True, "store": "ok"}
    assert env.get("/api/board").status_code == 200


def test_full_flow_on_sqlite(env):
    note = env.post("/api/inbox", {"title": "Nota"}).json()
    t = env.post("/api/tasks", {"title": "Tarea", "inbox_id": note["id"]}).json()
    tid = t["id"]
    for body in ({"op": "move", "to": "today"}, {"op": "mit", "date": WED.isoformat()},
                 {"op": "complete", "done": True}, {"op": "complete", "done": False},
                 {"op": "schedule", "date": "2027-01-20"}, {"op": "delegate", "name": "Ana", "date": "2027-01-18"}):
        assert env.post(f"/api/tasks/{tid}", body).status_code == 200, body
    row = env.store.get(tid)
    assert (row["status"], row["delegated_to"], row["follow_up"]) == ("blocked", "Ana", date(2027, 1, 18))
    assert env.get("/api/inbox").json()["notes"][0]["tasks"][0]["id"] == tid
    assert env.get("/api/history?weeks=2").status_code == 200
    a = env.post("/api/tasks", {"title": "Para cerrar", "to": "today"}).json()["id"]
    assert env.post("/api/close", {"date": WED.isoformat()}).json()["closed"] is True
    assert env.store.get(a)["day"] == "waiting"


def test_concurrent_requests_on_sqlite(env):
    ids = [env.post("/api/tasks", {"title": f"t{i}"}).json()["id"] for i in range(8)]
    barrier = threading.Barrier(len(ids))
    codes = []

    def go(tid):
        barrier.wait()
        codes.append(env.post(f"/api/tasks/{tid}", {"op": "mit", "date": WED.isoformat()}).status_code)

    threads = [threading.Thread(target=go, args=(i,)) for i in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [200] * len(ids)
    rows = env.store.query("tasks", {"field": "mit_of", "op": "eq", "value": WED})
    assert len(rows) == 1


def test_production_app_is_built_once(tmp_path, monkeypatch):
    import planner.main as m

    emails = tmp_path / "emails"
    emails.write_text("persona@example.org\n")
    for k, v in {"PLANNER_DATA_DIR": str(tmp_path / "data"), "PLANNER_ACCESS_TEAM_DOMAIN": "x.cloudflareaccess.com",
                 "PLANNER_ACCESS_AUD": "a" * 40, "PLANNER_ALLOWED_EMAILS_FILE": str(emails),
                 "PLANNER_PUBLIC_ORIGIN": "https://plan.example.org"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("PLANNER_TEST_MODE", raising=False)
    monkeypatch.setattr(m, "_APP", None)
    assert m.app is m.app
    monkeypatch.setattr(m, "_APP", None)
    monkeypatch.setenv("PLANNER_PUBLIC_ORIGIN", "http://plan.example.org")
    with pytest.raises(RuntimeError):
        m.build_app()
    monkeypatch.setenv("PLANNER_TEST_MODE", "1")
    with pytest.raises(RuntimeError):
        m.build_app()
