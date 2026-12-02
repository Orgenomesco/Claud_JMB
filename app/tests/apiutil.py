"""Andamiaje de pruebas de API: claves RSA de prueba, JWT, app con almacén falso y reloj congelado."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from planner.auth import AccessAuth, AccessConfig
from planner.clock import FixedClock
from planner.config import AppConfig, SettingsFile
from planner.events import EventLog
from planner.service import Planner
from planner.state import StateFile, WriteLock
from planner.store.memory import MemoryStore
from planner.web import create_app

TEAM = "equipo-prueba.cloudflareaccess.com"
AUD = "aud-de-prueba-123"
USER = "persona@example.org"
ORIGIN = "https://plan.example.org"

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk_of(key, kid: str) -> dict[str, Any]:
    d = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    d.update(kid=kid, alg="RS256", use="sig")
    return d


JWKS = {"keys": [jwk_of(_KEY, "k1")]}


def token(*, email: str = USER, aud: str = AUD, iss: str = f"https://{TEAM}", key=None,
          kid: str = "k1", exp_in: int = 3600, **extra) -> str:
    now = int(time.time())
    claims = {"email": email, "aud": [aud], "iss": iss, "iat": now, "exp": now + exp_in,
              "sub": "u1", **extra}
    return jwt.encode(claims, key or _KEY, algorithm="RS256", headers={"kid": kid})


def other_key():
    return _OTHER


class Jwks:
    """Fuente de claves controlable (para simular que no se pueden descargar)."""

    def __init__(self):
        self.fail = False
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.fail:
            raise OSError("sin red")
        return JWKS


@dataclass
class Env:
    client: TestClient
    store: MemoryStore
    clock: FixedClock
    planner: Planner
    jwks: Jwks
    data: Path
    auth: AccessAuth

    def headers(self, **extra) -> dict[str, str]:
        h = {"Cf-Access-Jwt-Assertion": token(), "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
        h.update(extra)
        return h

    def get(self, path, **kw):
        return self.client.get(path, headers=kw.pop("headers", None) or self.headers(), **kw)

    def post(self, path, body=None, **kw):
        return self.client.post(path, json=body, headers=kw.pop("headers", None) or self.headers(), **kw)

    def seed(self, **fields) -> str:
        fields.setdefault("title", "t")
        return self.store.seed("tasks", [fields])[0]["id"]

    def task(self, tid: str) -> dict[str, Any]:
        return self.store.get(tid)

    def today(self) -> date:
        return self.planner.ctx().today


def make_env(tmp_path: Path, at: datetime, *, config: AppConfig | None = None,
             installed: str | None = "2020-01-01", sqlite: bool = False) -> Env:
    config = config or AppConfig(data_dir=tmp_path)
    clock = FixedClock(at)
    if sqlite:
        from planner.store.sqlite import SqliteStore

        store = SqliteStore(tmp_path / "planner.db", now=clock.now)  # como en producción
    else:
        store = MemoryStore(now=clock.now)
    state = StateFile(tmp_path)
    if installed:
        state.update(lambda s: s.__setitem__("installed", installed))
    planner = Planner(store=store, config=config, clock=clock, state=state,
                      settings_file=SettingsFile(tmp_path / "settings.json"), events=EventLog(tmp_path),
                      lock=WriteLock(tmp_path), local_store=True)
    jwks = Jwks()
    auth = AccessAuth(AccessConfig(TEAM, AUD, frozenset({USER})), jwks)
    app = create_app(planner, auth, public_origin=ORIGIN)
    client = TestClient(app, base_url=ORIGIN)
    return Env(client, store, clock, planner, jwks, tmp_path, auth)
