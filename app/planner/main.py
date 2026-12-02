"""Arranque de la web a partir del entorno: ``uvicorn planner.main:app --no-access-log``.

Variables (sin secretos):
- ``PLANNER_DATA_DIR`` (``data``), ``PLANNER_TZ``, ``PLANNER_DAY_CHANGE`` … (ver ``config.py``)
- ``PLANNER_ACCESS_TEAM_DOMAIN`` (p. ej. ``miequipo.cloudflareaccess.com``)
- ``PLANNER_ACCESS_AUD`` (AUD de la aplicación de Access)
- ``PLANNER_ALLOWED_EMAILS_FILE`` (fichero secreto 600 con los correos permitidos)
- ``PLANNER_PUBLIC_ORIGIN`` (p. ej. ``https://plan.midominio.es``)
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

from planner.auth import AccessAuth, AccessConfig, http_jwks_fetcher, load_allowed_emails
from planner.clock import SystemClock
from planner.config import AppConfig, SettingsFile
from planner.events import EventLog
from planner.log import log
from planner.service import Planner
from planner.state import StateFile, WriteLock
from planner.store.base import RetryingStore
from planner.store.sqlite import SqliteStore
from planner.web import create_app

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _required(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        raise RuntimeError(f"falta la variable {name}")
    return v


def build_app() -> FastAPI:
    if os.environ.get("PLANNER_TEST_MODE"):
        raise RuntimeError("el modo de prueba no se arranca desde planner.main")
    config = AppConfig.from_env()
    data = config.data_dir
    clock = SystemClock()
    state = StateFile(data)
    store = RetryingStore(SqliteStore(data / "planner.db"), retries=2, base_delay=0.2)
    planner = Planner(
        store=store, config=config, clock=clock, state=state,
        settings_file=SettingsFile(data / "settings.json"), events=EventLog(data),
        lock=WriteLock(data), local_store=True,
    )
    cal = planner.calendar()
    state.ensure_installed(cal.logical_day(clock.now()))
    team = _required("PLANNER_ACCESS_TEAM_DOMAIN")
    auth = AccessAuth(
        AccessConfig(team_domain=team, audience=_required("PLANNER_ACCESS_AUD"),
                     allowed=load_allowed_emails(Path(_required("PLANNER_ALLOWED_EMAILS_FILE")))),
        http_jwks_fetcher(team),
    )
    log("web_start", tz=cal.tz_name)
    return create_app(planner, auth, public_origin=os.environ.get("PLANNER_PUBLIC_ORIGIN"),
                      static_dir=STATIC_DIR)


def __getattr__(name: str):  # ``planner.main:app`` se construye al importarlo uvicorn
    if name == "app":
        return build_app()
    raise AttributeError(name)
