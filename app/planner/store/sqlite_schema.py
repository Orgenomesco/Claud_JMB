"""Conexión SQLite y migraciones versionadas (ONBOARDING §8, SPEC §3).

- La versión del esquema se guarda en ``PRAGMA user_version``.
- Cada migración se aplica completa o nada, en una transacción ``BEGIN IMMEDIATE``
  (el cerrojo de escritura evita que web y job migren a la vez).
- Nunca borra ni reescribe datos; solo aplica las migraciones pendientes, en orden.
"""

from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

BUSY_TIMEOUT_MS = 5000
_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


class SchemaError(RuntimeError):
    """El esquema de la base no es compatible con este código."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str


def load_migrations() -> list[Migration]:
    """Migraciones incluidas en el paquete, ordenadas y sin huecos (001, 002…)."""
    found: list[Migration] = []
    for entry in resources.files("planner.store.migrations").iterdir():
        m = _NAME.match(entry.name)
        if m:
            found.append(Migration(int(m.group(1)), entry.name, entry.read_text(encoding="utf-8")))
    found.sort(key=lambda mig: mig.version)
    for expected, mig in enumerate(found, start=1):
        if mig.version != expected:
            raise SchemaError(f"migraciones con hueco: se esperaba {expected:03d}, hay {mig.name}")
    return found


def connect(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """Abre la base con WAL, claves foráneas y espera ante bloqueos.

    Si el fichero no existe se crea con permisos 600. La conexión queda en modo
    autocommit (``isolation_level=None``): las transacciones se abren de forma explícita.
    """
    p = Path(path)
    if not p.exists():
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(p, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
    # La web usa la conexión desde el pool de hilos; el adaptador la protege con un cerrojo.
    conn = sqlite3.connect(p, isolation_level=None, timeout=BUSY_TIMEOUT_MS / 1000, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _statements(sql: str) -> list[str]:
    """Parte un script en sentencias completas (respeta los ``;`` dentro de triggers)."""
    out: list[str] = []
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                out.append(buf.strip())
            buf = ""
    if buf.strip() and not all(
        ln.strip().startswith("--") or not ln.strip() for ln in buf.splitlines()
    ):
        raise SchemaError("sentencia SQL incompleta al final de la migración")
    return out


def migrate(conn: sqlite3.Connection, migrations: list[Migration] | None = None) -> list[int]:
    """Aplica las migraciones pendientes. Devuelve las versiones aplicadas (vacío si ya estaba al día)."""
    migrations = load_migrations() if migrations is None else migrations
    latest = migrations[-1].version if migrations else 0
    applied: list[int] = []
    for mig in migrations:
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = schema_version(conn)  # releída con el cerrojo puesto
            if current > latest:
                raise SchemaError(
                    f"la base está en la versión {current} y este código solo conoce hasta la {latest}"
                )
            if mig.version <= current:
                conn.execute("COMMIT")
                continue
            if mig.version != current + 1:
                raise SchemaError(f"falta la migración {current + 1:03d} antes de {mig.name}")
            for stmt in _statements(mig.sql):
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version = {mig.version:d}")
            conn.execute("COMMIT")
            applied.append(mig.version)
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    fk =conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk:
        raise SchemaError(f"{len(fk)} filas con claves foráneas rotas")
    return applied


def open_store_db(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """Conecta y deja el esquema al día. Punto de entrada para la web y el job."""
    conn = connect(path)
    try:
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn
