"""Servidor en **modo de prueba** para las E2E (TESTS §2). Nunca en producción.

Arranca solo si ``PLANNER_TEST_MODE=1`` y ``PLANNER_ENV`` no es ``production``::

    PLANNER_TEST_MODE=1 python -m planner.testserver --port 8799

Usa el almacén falso en memoria, un reloj controlable, claves de autenticación generadas al arrancar y
rutas de control solo de prueba:

- ``GET  /_ctl/token``  → JWT de prueba válido para el usuario permitido.
- ``POST /_ctl/seed``   → vacía y carga tareas, notas, estado y ajustes.
- ``POST /_ctl/fail``   → ``{"mode": "always"|"once"|"off", "status": 503}``: fallos del almacén.
- ``POST /_ctl/clock``  → ``{"at": "2027-01-13T10:00:00+01:00"}``.
- ``GET  /_ctl/pages``  → filas del almacén y registro de escrituras (para comprobar qué llegó).
- ``GET  /_ctl/events`` → eventos de uso guardados.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from jwt.algorithms import RSAAlgorithm

from planner.auth import AccessAuth, AccessConfig, static_jwks
from planner.clock import FixedClock
from planner.config import AppConfig, Settings, SettingsFile
from planner.events import EventLog
from planner.model import TASK_DATE_FIELDS
from planner.service import Planner
from planner.state import DEFAULT_STATE, StateFile, WriteLock
from planner.store.base import StoreError
from planner.store.memory import MemoryStore
from planner.web import create_app

TEAM = "e2e.cloudflareaccess.invalid"
AUD = "e2e-aud"
USER = "e2e@example.invalid"
DEFAULT_NOW = "2027-01-13T10:00:00+01:00"  # miércoles
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def guard() -> None:
    if os.environ.get("PLANNER_TEST_MODE") != "1" or os.environ.get("PLANNER_ENV") == "production":
        sys.exit("modo de prueba desactivado (PLANNER_TEST_MODE=1 y PLANNER_ENV distinto de production)")


class RecordingStore(MemoryStore):
    """Almacén falso que apunta cada escritura (para comprobar qué llegó y en qué orden)."""

    def __init__(self, now):
        super().__init__(now=now)
        self.writes: list[dict[str, Any]] = []

    def create(self, db, fields):
        row = super().create(db, fields)
        self.writes.append({"op": "create", "db": db, "id": row["id"], "fields": _plain(fields)})
        return row

    def update(self, id, fields):
        row = super().update(id, fields)
        self.writes.append({"op": "update", "id": id, "fields": _plain(fields)})
        return row


def _plain(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def build(data_dir: Path) -> FastAPI:
    guard()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="e2e", alg="RS256", use="sig")
    clock = FixedClock(datetime.fromisoformat(DEFAULT_NOW))
    config = AppConfig(data_dir=data_dir)
    holder: dict[str, Any] = {}

    def fresh() -> None:
        for p in data_dir.iterdir() if data_dir.exists() else []:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        store = RecordingStore(now=clock.now)
        state = StateFile(data_dir)
        state.update(lambda s: s.__setitem__("installed", "2020-01-01"))
        planner = Planner(store=store, config=config, clock=clock, state=state,
                          settings_file=SettingsFile(data_dir / "settings.json"),
                          events=EventLog(data_dir), lock=WriteLock(data_dir), local_store=True)
        holder.update(store=store, planner=planner)

    fresh()

    class PlannerProxy:
        """La app web llama siempre al planificador actual (``seed`` lo sustituye)."""

        def __getattr__(self, name):
            return getattr(holder["planner"], name)

    auth = AccessAuth(AccessConfig(TEAM, AUD, frozenset({USER})), static_jwks({"keys": [jwk]}))
    app = create_app(PlannerProxy(), auth, static_dir=None)

    def token() -> str:
        now = int(time.time())
        return jwt.encode({"email": USER, "aud": [AUD], "iss": f"https://{TEAM}", "iat": now,
                           "exp": now + 6 * 3600}, key, algorithm="RS256", headers={"kid": "e2e"})

    async def ctl_token(request: Request):
        return {"token": token(), "user": USER}

    async def ctl_seed(request: Request):
        body = await request.json()
        if body.get("now"):
            clock.set(datetime.fromisoformat(body["now"]))
        fresh()
        store: RecordingStore = holder["store"]
        planner: Planner = holder["planner"]
        keys: dict[str, str] = {}
        for n in body.get("inbox", []):
            n = dict(n)
            k = n.pop("key", None)
            if "created" in n:
                n["created"] = datetime.fromisoformat(n["created"])
            row = store.seed("inbox", [n])[0]
            if k:
                keys[k] = row["id"]
        for t in body.get("tasks", []):
            t = dict(t)
            k = t.pop("key", None)
            for f in TASK_DATE_FIELDS:
                if t.get(f):
                    t[f] = date.fromisoformat(t[f])
            for f in ("created", "last_edited"):
                t[f] = datetime.fromisoformat(t[f]) if t.get(f) else clock.now()
            if t.get("inbox_source") in keys:
                t["inbox_source"] = keys[t["inbox_source"]]
            row = store.seed("tasks", [t])[0]
            if k:
                keys[k] = row["id"]
        st = body.get("state") or {}
        if st:
            def fix(v: Any) -> Any:
                if isinstance(v, dict):
                    return {kk: fix(vv) for kk, vv in v.items()}
                if isinstance(v, list):
                    return [keys.get(x, x) if isinstance(x, str) else x for x in v]
                return v

            planner.state.update(lambda s: s.update({k: fix(v) for k, v in st.items()
                                                     if k in DEFAULT_STATE}))
        if body.get("settings") is not None:
            planner.settings_file.save(Settings.from_json(body["settings"]))
            planner._settings = None
        store.writes.clear()
        return {"ids": keys}

    async def ctl_fail(request: Request):
        body = await request.json()
        store: RecordingStore = holder["store"]
        err = StoreError(int(body.get("status", 503)), "e2e")
        mode = body.get("mode", "off")
        store.fail_always(err if mode == "always" else None)
        if mode == "once":
            store.fail(err, int(body.get("times", 1)))
        if mode == "off":
            store._failures.clear()
        return {"ok": True}

    async def ctl_clock(request: Request):
        body = await request.json()
        clock.set(datetime.fromisoformat(body["at"]))
        return {"now": clock.now().isoformat()}

    async def ctl_pages(request: Request):
        store: RecordingStore = holder["store"]
        return JSONResponse(_plain({"tasks": store.all("tasks"), "inbox": store.all("inbox"),
                                    "writes": store.writes}))

    async def ctl_events(request: Request):
        planner: Planner = holder["planner"]
        return {"events": planner.events.read(0)}

    for method, path, fn in [("GET", "/_ctl/token", ctl_token), ("POST", "/_ctl/seed", ctl_seed),
                             ("POST", "/_ctl/fail", ctl_fail), ("POST", "/_ctl/clock", ctl_clock),
                             ("GET", "/_ctl/pages", ctl_pages), ("GET", "/_ctl/events", ctl_events)]:
        app.add_api_route(path, fn, methods=[method], include_in_schema=False)

    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


def main() -> None:
    guard()
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8799)
    args = ap.parse_args()
    import uvicorn

    data = Path(tempfile.mkdtemp(prefix="planner-e2e-"))
    uvicorn.run(build(data), host="127.0.0.1", port=args.port, access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
