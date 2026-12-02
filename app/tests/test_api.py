"""TESTS §1.4 · API."""

from __future__ import annotations

import threading
from datetime import date, timedelta

import pytest

from planner.store.base import StoreError
from tests.apiutil import AUD, ORIGIN, TEAM, USER, make_env, other_key, token
from tests.helpers import FRI, MON, NEXT_MON, SAT, THU, TUE, WED, local

# Miércoles 13 de enero de 2027, 10:00 en Madrid (semana sin festivos).
NOW = local(WED, 10)


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path, NOW)


# 33 · autenticación
def test_no_auth_403(env):
    r = env.client.get("/api/board")
    assert r.status_code == 403 and r.json() == {"error": "auth"}


@pytest.mark.parametrize(
    "tok",
    [
        lambda: token(aud="otra-app"),
        lambda: token(iss="https://otro-equipo.cloudflareaccess.com"),
        lambda: token(key=other_key()),
        lambda: token(email="intruso@example.org"),
        lambda: token(exp_in=-3600),
        lambda: token(kid="desconocida"),
        lambda: "no.es.un.jwt",
        lambda: token()[:-4] + "AAAA",
    ],
)
def test_bad_tokens_403(env, tok):
    r = env.client.get("/api/board", headers={"Cf-Access-Jwt-Assertion": tok()})
    assert r.status_code == 403


def test_hs256_token_rejected(env):
    import jwt

    forged = jwt.encode({"email": USER, "aud": AUD, "iss": f"https://{TEAM}", "exp": 9999999999,
                         "iat": 1}, "secreto", algorithm="HS256", headers={"kid": "k1"})
    assert env.client.get("/api/me", headers={"Cf-Access-Jwt-Assertion": forged}).status_code == 403


def test_cookie_and_email_case(env):
    env.client.cookies.set("CF_Authorization", token(email=USER.upper()))
    r = env.client.get("/api/me")
    assert r.status_code == 200 and r.json() == {"user": USER}


def test_keys_unavailable_503(env):
    env.jwks.fail = True
    r = env.get("/api/me")
    assert r.status_code == 503
    assert env.planner.state.load()["auth_down_since"] is not None
    env.jwks.fail = False
    env.auth._last_try = None
    env.auth._fetched_at = None
    assert env.get("/api/me").status_code == 200
    assert env.planner.state.load()["auth_down_since"] is None


def test_cached_keys_survive_outage(env):
    assert env.get("/api/me").status_code == 200
    env.jwks.fail = True
    env.auth._fetched_at = -10**9  # caducada
    assert env.get("/api/me").status_code == 200  # sigue con las de la caché


# 34 · CSRF
@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
def test_csrf_origin(env, headers):
    h = {"Cf-Access-Jwt-Assertion": token(), **headers}
    if "Origin" not in headers:
        h["Origin"] = ORIGIN
    r = env.client.post("/api/tasks", json={"title": "x"}, headers=h)
    assert r.status_code == 403 and r.json() == {"error": "csrf"}


def test_csrf_needs_json_and_some_origin_signal(env):
    h = env.headers()
    r = env.client.post("/api/tasks", content=b'{"title":"x"}',
                        headers={**h, "Content-Type": "text/plain"})
    assert r.status_code == 403
    r = env.client.post("/api/tasks", data={"title": "x"}, headers=h)
    assert r.status_code == 403
    bare = {"Cf-Access-Jwt-Assertion": token()}
    assert env.client.post("/api/tasks", json={"title": "x"}, headers=bare).status_code == 403
    assert env.post("/api/tasks", {"title": "x"}).status_code == 200


# 35 · validaciones
@pytest.mark.parametrize(
    "path, body",
    [
        ("/api/tasks", {"title": "x" * 501}),
        ("/api/tasks", {"title": "   "}),
        ("/api/tasks", {"title": "x", "due": "2032-02-01"}),  # > 5 años
        ("/api/tasks", {"title": "x", "due": "2025-12-01"}),  # < 1 año
        ("/api/tasks", {"title": "x", "due": "13/01/2027"}),
        ("/api/tasks", {"title": "x", "effort": "XL"}),
        ("/api/tasks", {"title": "x", "to": "tomorrow"}),
        ("/api/tasks", {"title": "x", "inbox_id": "no-es-un-id"}),
        ("/api/tasks", ["no", "objeto"]),
    ],
)
def test_create_validation(env, path, body):
    assert env.post(path, body).status_code == 400


def test_act_validation(env):
    tid = env.seed(day="waiting", waiting_since=MON)
    cases = [
        {"op": "fly"},
        {"op": "move", "to": "yesterday"},
        {"op": "complete", "done": "yes"},
        {"op": "delegate", "name": "x" * 101, "date": "2027-01-15"},
        {"op": "delegate", "name": "", "date": "2027-01-15"},
        {"op": "edit", "title": "x" * 501, "due": None},
        {"op": "mit", "date": "2040-01-01"},
        {"op": "schedule", "date": None},
    ]
    for body in cases:
        assert env.post(f"/api/tasks/{tid}", body).status_code == 400, body
    assert env.post("/api/tasks/123", {"op": "delete"}).status_code == 400
    note = env.store.seed("inbox", [{"title": "nota"}])[0]["id"]
    assert env.post(f"/api/tasks/{note}", {"op": "delete"}).status_code == 400  # id de otra base
    assert env.post("/api/tasks", {"title": "x", "inbox_id": tid}).status_code == 400


def test_act_not_found(env):
    r = env.post("/api/tasks/00000000-0000-4000-8000-000000000000", {"op": "delete"})
    assert r.status_code == 404


def test_create_and_actions_flow(env):
    r = env.post("/api/tasks", {"title": "  Escribir informe ", "effort": "M"})
    assert r.status_code == 200
    t = r.json()
    assert t["title"] == "Escribir informe" and t["col"] == "waiting" and t["waiting_since"] == WED.isoformat()
    tid = t["id"]
    assert env.post(f"/api/tasks/{tid}", {"op": "move", "to": "today"}).json() == {"ok": True}
    assert env.task(tid)["day"] == "today" and env.task(tid)["waiting_since"] is None
    env.post(f"/api/tasks/{tid}", {"op": "complete", "done": True})
    assert env.task(tid)["completed_on"] == WED
    env.post(f"/api/tasks/{tid}", {"op": "edit", "title": "Informe", "due": "2027-01-20"})
    assert env.task(tid)["title"] == "Informe" and env.task(tid)["due"] == date(2027, 1, 20)
    env.post(f"/api/tasks/{tid}", {"op": "delegate", "name": "Ana", "date": "2027-01-15"})
    assert env.task(tid)["status"] == "blocked"
    env.post(f"/api/tasks/{tid}", {"op": "delete"})
    assert env.task(tid)["status"] == "archived"
    assert env.post(f"/api/tasks/{tid}", {"op": "unmit"}).status_code == 404


def test_create_today_and_from_inbox(env):
    note = env.post("/api/inbox", {"title": "Llamar al banco", "notes": "antes del viernes"}).json()
    r = env.post("/api/tasks", {"title": "Llamar", "inbox_id": note["id"], "to": "today"}).json()
    assert r["col"] == "today" and r["inbox_source"] == note["id"]
    inbox = env.get("/api/inbox").json()
    assert inbox["capture"] is True
    assert inbox["notes"][0]["tasks"][0]["id"] == r["id"]  # la nota sigue y enlaza la tarea
    due_today = env.post("/api/tasks", {"title": "Hoy", "due": WED.isoformat()}).json()
    assert due_today["col"] == "today"


# 36 · cerrar con fecha
def test_close_with_wrong_day_409(env):
    tid = env.seed(day="today")
    r = env.post("/api/close", {"date": TUE.isoformat()})
    assert r.status_code == 409 and r.json() == {"error": "day_changed"}
    assert env.task(tid)["day"] == "today"
    assert env.post("/api/close", {"date": "mañana"}).status_code == 400


def test_close_moves_and_records(env):
    p = env.seed(day="today")
    d = env.seed(day="today", status="blocked", delegated_to="Ana", follow_up=WED)
    ok = env.seed(day="today", status="completed", completed_on=WED)
    b = env.post("/api/close", {"date": WED.isoformat()}).json()
    assert b["closed"] is True
    assert env.task(p)["day"] == "waiting" and env.task(p)["postponed"] == 1
    assert env.task(p)["waiting_since"] == WED
    assert env.task(d)["day"] is None and env.task(d)["postponed"] == 1
    assert env.task(ok)["day"] == "today"
    assert env.planner.state.load()["closed"] == WED.isoformat()


def test_close_at_00_30_belongs_to_new_day(tmp_path):
    """Con cambio de día a las 00:00, a las 00:30 del jueves ya no se puede cerrar el miércoles."""
    env = make_env(tmp_path, local(THU, 0, 30))
    assert env.post("/api/close", {"date": WED.isoformat()}).status_code == 409
    assert env.post("/api/close", {"date": THU.isoformat()}).status_code == 200


# 37 · relectura antes de mover
def test_close_rereads_each_task(env):
    a = env.seed(day="today")
    env.store.freeze_queries()  # la consulta seguirá viendo «a» en Hoy
    env.store.update(a, {"day": "tomorrow"})  # cambio recién hecho que la consulta aún no ve
    env.post("/api/close", {"date": WED.isoformat()})
    env.store.thaw_queries()
    assert env.task(a)["day"] == "tomorrow" and env.task(a)["postponed"] == 0


# 38 · abrir el cierre
def test_close_start_once_per_task_and_day(env):
    due_thu = env.seed(day="waiting", waiting_since=MON, due=THU)
    r = env.post("/api/close/start", {"date": WED.isoformat()}).json()
    assert env.task(due_thu)["day"] == "tomorrow"
    assert any(t["id"] == due_thu and t["col"] == "tomorrow" for t in r["tasks"])
    env.post(f"/api/tasks/{due_thu}", {"op": "move", "to": "waiting"})  # el usuario la saca
    env.post("/api/close/start", {"date": WED.isoformat()})
    assert env.task(due_thu)["day"] == "waiting"
    assert env.post("/api/close/start", {"date": TUE.isoformat()}).status_code == 409


# 39 · lote
def test_batch_in_order_independent_with_tmp(env):
    a = env.seed(day="waiting", waiting_since=MON)
    body = {"ops": [
        {"kind": "act", "id": a, "body": {"op": "move", "to": "today"}},
        {"kind": "act", "id": a, "body": {"op": "fly"}},  # falla, las demás siguen
        {"kind": "create", "tmp": "tmp-1", "body": {"title": "nueva"}},
        {"kind": "act", "id": "tmp-1", "body": {"op": "move", "to": "tomorrow"}},
        {"kind": "act", "id": "tmp-1", "body": {"op": "mit", "date": THU.isoformat()}},
        {"kind": "create", "tmp": "tmp-2", "body": {"title": ""}},  # falla
        {"kind": "act", "id": "tmp-2", "body": {"op": "move", "to": "today"}},  # se descarta
        {"kind": "act", "id": a, "body": {"op": "complete", "done": True}},
    ]}
    res = env.post("/api/batch", body).json()["results"]
    assert [r["ok"] for r in res] == [True, False, True, True, True, False, False, True]
    assert res[6]["skipped"] is True
    new_id = res[2]["id"]
    assert res[2]["tmp"] == "tmp-1"
    t = env.task(new_id)
    assert t["day"] == "tomorrow" and t["mit_of"] == THU
    assert env.task(a)["status"] == "completed"


def test_batch_limits(env):
    assert env.post("/api/batch", {"ops": [{"kind": "act"}] * 51}).status_code == 400
    assert env.post("/api/batch", {"ops": "x"}).status_code == 400
    res = env.post("/api/batch", {"ops": [{"kind": "create", "tmp": "bad id", "body": {"title": "x"}}]})
    assert res.json()["results"][0]["ok"] is False


# 40 · crear no se reintenta tras timeout/5xx (con el envoltorio de reintentos)
def test_create_not_retried_on_timeout(tmp_path):
    from planner.store.base import RetryingStore

    env = make_env(tmp_path, NOW)
    env.planner.store = RetryingStore(env.store, sleep=lambda s: None)
    env.store.fail(StoreError(0, "timeout"))
    assert env.post("/api/tasks", {"title": "x"}).status_code == 502
    assert len(env.store.all("tasks")) == 0
    env.store.fail(StoreError(429, "rate", retry_after=1))
    assert env.post("/api/tasks", {"title": "x"}).status_code == 200
    assert len(env.store.all("tasks")) == 1


# 41 · dos MIT simultáneas
def test_concurrent_mit_single_winner(env):
    ids = [env.seed(day="waiting", waiting_since=MON, title=f"t{i}") for i in range(6)]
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
    mits = [t for t in env.store.all("tasks") if t["mit_of"] == WED]
    assert len(mits) == 1


# 42 · almacén caído
def test_store_down(env):
    env.store.fail_always(StoreError(503, "down"))
    assert env.get("/api/board").status_code == 502
    assert env.client.get("/health").json() == {"ok": True, "store": "error"}
    assert env.client.get("/livez").json() == {"ok": True}


def test_health_cached_60s(env):
    assert env.client.get("/health").json()["store"] == "ok"
    env.store.fail_always(StoreError(503, "down"))
    assert env.client.get("/health").json()["store"] == "ok"  # cacheado


# 43 · cabeceras
@pytest.mark.parametrize("path", ["/api/board", "/api/me", "/api/nada", "/livez"])
def test_security_headers(env, path):
    r = env.get(path)
    h = r.headers
    assert "default-src 'self'" in h["content-security-policy"]
    assert "unsafe-inline" not in h["content-security-policy"]
    assert h["x-frame-options"] == "DENY"
    assert h["x-content-type-options"] == "nosniff"
    assert h["referrer-policy"] == "no-referrer"
    assert "camera=()" in h["permissions-policy"]
    assert h["cross-origin-opener-policy"] == "same-origin"
    assert h["cache-control"] == "no-store"


def test_headers_on_errors_too(env):
    r = env.client.get("/api/board")
    assert r.status_code == 403 and r.headers["cache-control"] == "no-store"
    r = env.client.post("/api/tasks", json={}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.headers["x-frame-options"] == "DENY"


def test_unknown_api_route_needs_auth(env):
    assert env.client.get("/api/secret").status_code == 403
    assert env.get("/api/secret").status_code == 404


# 44 · historial
def test_history(env):
    last_wk = MON - timedelta(days=7)
    env.seed(title="mit hecha", status="completed", completed_on=TUE, mit_of=TUE)
    env.seed(title="hecha sábado", status="completed", completed_on=SAT - timedelta(days=7))
    env.seed(title="vieja", status="completed", completed_on=last_wk - timedelta(days=21))
    env.seed(title="agendada", due=FRI, day=None)
    env.seed(title="agendada finde", due=SAT + timedelta(days=7))  # domingo 23? sábado 23 → lunes 25
    env.seed(title="delegada", status="blocked", delegated_to="Ana", follow_up=SAT)
    env.seed(title="delegada due", status="blocked", delegated_to="Luis", follow_up=NEXT_MON,
             due=FRI)
    env.seed(title="mañana", day="tomorrow")
    env.seed(title="pendiente hoy", day="today")
    env.seed(title="arrastrada", day="waiting", postponed=5)
    env.seed(title="arrastrada 3", day="waiting", postponed=3)
    env.seed(title="poco", day="waiting", postponed=2)
    h = env.get("/api/history?weeks=4").json()
    assert h["weeks"] == 4 and h["from"] == (MON - timedelta(weeks=3)).isoformat()
    days = {d["date"]: d for d in h["days"]}
    assert len(h["days"]) == 5 * 5  # 4 semanas + la siguiente
    assert days[TUE.isoformat()]["tasks"][0]["mit"] is True
    sat_task = days[(FRI - timedelta(days=7)).isoformat()]["tasks"][0]
    assert sat_task["weekend"] is True and sat_task["title"] == "hecha sábado"
    assert h["total"] == 2  # la vieja queda fuera de las 4 semanas
    up = {(d["date"], u["title"], u["kind"], u["who"]) for d in h["days"] for u in d["upcoming"]}
    assert (FRI.isoformat(), "agendada", "scheduled", None) in up
    assert (NEXT_MON.isoformat(), "delegada", "delegated", "Ana") in up  # sábado → lunes
    assert (FRI.isoformat(), "delegada due", "delegated", "Luis") in up  # due antes del seguimiento
    assert (THU.isoformat(), "mañana", "tomorrow", None) in up
    assert (WED.isoformat(), "pendiente hoy", "today", None) in up
    assert not any(t == "agendada finde" for _, t, _, _ in up)  # más allá de la semana que viene
    assert [d["title"] for d in h["dragged"]] == ["arrastrada", "arrastrada 3"]
    assert days[FRI.isoformat()]["future"] is True and days[TUE.isoformat()]["future"] is False
    h2 = env.get("/api/history?weeks=2").json()
    assert h2["weeks"] == 2 and len(h2["days"]) == 15
    assert env.get("/api/history?weeks=3").status_code == 400


def test_board(env):
    mit = env.seed(title="mit", day="today", mit_of=WED)
    sched = env.seed(title="programada", day="today", due=WED)
    rest = env.seed(title="resto", day="today")
    done = env.seed(title="hecha", day="today", status="completed", completed_on=WED)
    old = env.seed(title="decidir", day="waiting", waiting_since=MON - timedelta(days=7))
    env.seed(title="oculta", status="completed")
    env.seed(title="borrada", status="archived", day="today")
    b = env.get("/api/board").json()
    assert b["today"] == WED.isoformat() and b["next"] == THU.isoformat() and b["next_label"] == "Mañana"
    titles = [t["title"] for t in b["tasks"]]
    assert titles[:4] == ["mit", "programada", "resto", "hecha"]
    assert "oculta" not in titles and "borrada" not in titles
    by = {t["title"]: t for t in b["tasks"]}
    assert by["decidir"]["decidir"] is True and by["decidir"]["decide_days"] >= 3
    assert by["mit"]["section"] == "mit" and by["hecha"]["section"] == "done"
    assert [w["date"] for w in b["week"]] == [d.isoformat() for d in (MON, TUE, WED, THU, FRI)]
    assert b["week"][2]["mit"]["title"] == "mit"
    assert b["job"] == {"state": "pending", "warn": True}
    assert isinstance(b["off_dates"], list)


def test_done_this_week(env):
    env.seed(title="a", status="completed", completed_on=MON)
    env.seed(title="b", status="completed", completed_on=MON - timedelta(days=1))
    assert [t["title"] for t in env.get("/api/done").json()["tasks"]] == ["a"]


# 45 · ajustes
@pytest.mark.parametrize(
    "body",
    [
        {"tz": "Marte/Base"},
        {"calendars": [{"country": "XX"}]},
        {"days_off": [{"from": "2027-01-01", "to": "2027-06-01"}]},
    ],
)
def test_settings_validation(env, body):
    assert env.post("/api/settings", body).status_code == 400


def test_settings_round_trip_and_effect(env):
    s = env.get("/api/settings").json()
    assert s["tz_effective"] == "Europe/Madrid"
    assert s["settings"]["calendars"] == [{"country": "ES", "subdiv": "MD"}]
    assert "ES" in s["countries"] and "MD" in s["countries"]["ES"]
    body = {"tz": "Europe/Madrid", "calendars": [{"country": "ES", "subdiv": "MD"}],
            "days_off": [{"from": THU.isoformat(), "to": FRI.isoformat(), "label": "puente"}],
            "recurring": [{"id": "r1", "title": "Correo", "freq": "workday"}]}
    r = env.post("/api/settings", body).json()
    assert r["settings"]["days_off"][0]["label"] == "puente"
    b = env.get("/api/board").json()
    assert b["next"] == NEXT_MON.isoformat() and b["next_label"] == "Lunes"
    assert THU.isoformat() in b["off_dates"]


def test_corrupt_settings_file_defaults(env):
    (env.data / "settings.json").write_text("{roto")
    env.planner._settings = None
    assert env.get("/api/settings").json()["tz_effective"] == "Europe/Madrid"


def test_bad_json_body(env):
    r = env.client.post("/api/tasks", content=b"{no json", headers={**env.headers(),
                                                                     "Content-Type": "application/json"})
    assert r.status_code == 400


# --- Correcciones de la revisión independiente -------------------------------------------


def test_keys_outage_does_not_refetch_every_request(env):
    assert env.get("/api/me").status_code == 200
    env.jwks.fail = True
    env.auth._fetched_at = -10**9  # caducadas
    env.auth._last_try = None
    calls = env.jwks.calls
    for _ in range(5):
        assert env.get("/api/me").status_code == 200  # se usan las claves en caché
    assert env.jwks.calls == calls + 1  # un solo intento por minuto


def test_keys_never_loaded_and_no_refetch_within_minute(env):
    env.jwks.fail = True
    assert env.get("/api/me").status_code == 503
    assert env.get("/api/me").status_code == 503
    assert env.jwks.calls == 1


def test_failed_forced_refresh_with_fresh_cache_is_not_an_outage(env):
    assert env.get("/api/me").status_code == 200
    env.jwks.fail = True
    env.auth._last_try = None
    assert env.client.get("/api/me", headers={"Cf-Access-Jwt-Assertion": token(kid="nueva")}).status_code == 403
    assert env.auth.keys_ok is True
    assert env.get("/api/me").status_code == 200
    assert env.planner.state.load()["auth_down_since"] is None


def test_locked_task_only_complete_or_reopen(env):
    tid = env.seed(day="today", status="blocked", delegated_to="Ana", follow_up=WED)
    for body in ({"op": "move", "to": "waiting"}, {"op": "schedule", "date": "2027-01-20"},
                 {"op": "delegate", "name": "Luis", "date": "2027-01-20"},
                 {"op": "mit", "date": WED.isoformat()}, {"op": "unmit"},
                 {"op": "edit", "title": "x", "due": None}, {"op": "delete"}):
        r = env.post(f"/api/tasks/{tid}", body)
        assert r.status_code == 409 and r.json() == {"error": "locked"}, body
    assert env.task(tid)["status"] == "blocked"
    assert env.post(f"/api/tasks/{tid}", {"op": "complete", "done": True}).status_code == 200
    assert env.post(f"/api/tasks/{tid}", {"op": "complete", "done": False}).status_code == 200
    # Una delegada en su columna (sin candado) sí se puede mover: deja de estar delegada.
    other = env.seed(status="blocked", delegated_to="Ana", follow_up=FRI)
    assert env.post(f"/api/tasks/{other}", {"op": "move", "to": "tomorrow"}).status_code == 200
    assert env.task(other)["status"] == "not_started"


def test_bad_tz_is_400_not_500(env):
    for tz in ("Europe", "America", "", "UTC/../Europe/Madrid"):
        assert env.post("/api/settings", {"tz": tz}).status_code == 400, tz


def test_unhandled_error_has_security_headers(env, monkeypatch):
    def boom():
        raise RuntimeError("detalle interno")

    from fastapi.testclient import TestClient

    monkeypatch.setattr(env.planner, "board", boom)
    client = TestClient(env.client.app, base_url=ORIGIN, raise_server_exceptions=False)
    r = client.get("/api/board", headers=env.headers())
    assert r.status_code == 500 and r.json() == {"error": "internal"}
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"
    assert "detalle" not in r.text


def test_deep_json_and_big_body(env):
    deep = b"[" * 100000 + b"]" * 100000
    r = env.client.post("/api/tasks", content=deep, headers={**env.headers(),
                                                              "Content-Type": "application/json"})
    assert r.status_code == 400
    big = b'{"title":"' + b"x" * (300 * 1024) + b'"}'
    r = env.client.post("/api/tasks", content=big, headers={**env.headers(),
                                                             "Content-Type": "application/json"})
    assert r.status_code == 400 and r.json() == {"error": "too_large"}


def test_missing_inbox_id_is_400(env):
    r = env.post("/api/tasks", {"title": "x", "inbox_id": "00000000-0000-4000-8000-000000000000"})
    assert r.status_code == 400 and r.json() == {"error": "inbox_id"}


def test_close_start_records_each_id_even_if_store_fails(env):
    a = env.seed(title="a", due=THU)
    b = env.seed(title="b", due=THU)
    real_update = env.store.update
    calls = {"n": 0}

    def flaky(tid, fields):
        calls["n"] += 1
        if calls["n"] == 2:
            raise StoreError(503, "down")
        return real_update(tid, fields)

    env.store.update = flaky
    assert env.post("/api/close/start", {"date": WED.isoformat()}).status_code == 502
    env.store.update = real_update
    moved = [t for t in (a, b) if env.task(t)["day"] == "tomorrow"]
    assert len(moved) == 1
    assert env.planner.state.load()["auto_tomorrow"]["ids"] == moved
    # El usuario saca la que se movió; al reabrir el cierre no vuelve a entrar, la otra sí.
    env.post(f"/api/tasks/{moved[0]}", {"op": "move", "to": "waiting"})
    env.post("/api/close/start", {"date": WED.isoformat()})
    assert env.task(moved[0])["day"] == "waiting"
    assert all(env.task(t)["day"] == "tomorrow" for t in (a, b) if t != moved[0])
