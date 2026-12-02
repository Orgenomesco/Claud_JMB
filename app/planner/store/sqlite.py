"""Adaptador SQLite (ONBOARDING §8): traduce filas y filtros, y serializa las escrituras."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

from planner.model import TASK_DATE_FIELDS, TASK_DATETIME_FIELDS
from planner.store.base import (
    DbName,
    Filter,
    Row,
    Sort,
    StoreError,
    check_db,
    check_fields,
    check_filter,
    check_sort,
)
from planner.store.sqlite_schema import open_store_db

_DATE = {"tasks": set(TASK_DATE_FIELDS), "inbox": set()}
_DATETIME = {"tasks": set(TASK_DATETIME_FIELDS), "inbox": {"created"}}


def fmt_datetime(v: datetime) -> str:
    if v.tzinfo is None:
        raise StoreError(400, "naive_datetime")
    return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{v.microsecond // 1000:03d}Z"


def parse_datetime(v: str) -> datetime:
    return datetime.fromisoformat(v.replace("Z", "+00:00"))


def to_db(db: str, fld: str, v: Any) -> Any:
    if v is None:
        return None
    if fld in _DATETIME[db]:
        if not isinstance(v, datetime):
            raise StoreError(400, "bad_type")
        return fmt_datetime(v)
    if fld in _DATE[db]:
        if not isinstance(v, date) or isinstance(v, datetime):
            raise StoreError(400, "bad_type")
        return v.isoformat()
    if fld == "postponed":
        if not isinstance(v, int) or isinstance(v, bool):
            raise StoreError(400, "bad_type")
        return v
    if not isinstance(v, str):
        raise StoreError(400, "bad_type")
    return v


def from_db(db: str, fld: str, v: Any) -> Any:
    if v is None:
        return None
    if fld in _DATETIME[db]:
        return parse_datetime(v)
    if fld in _DATE[db]:
        return date.fromisoformat(v)
    return v


def _map_error(e: sqlite3.Error) -> StoreError:
    if isinstance(e, sqlite3.IntegrityError):
        msg = str(e)
        if "UNIQUE" in msg and "mit_of" in msg:
            return StoreError(409, "mit_conflict")
        if "FOREIGN KEY" in msg:
            return StoreError(400, "bad_relation")
        return StoreError(400, "validation")
    if isinstance(e, sqlite3.OperationalError) and "locked" in str(e):
        return StoreError(503, "busy")
    return StoreError(500, "db_error")


class SqliteStore:
    """Una conexión por proceso; las escrituras pasan por un cerrojo (en serie)."""

    def __init__(self, path: str | Path, now: Callable[[], datetime] | None = None):
        self._conn = open_store_db(path)
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- traducción ---------------------------------------------------------------

    def _row(self, db: str, r: sqlite3.Row) -> Row:
        out: Row = {"_db": db}
        for k in r.keys():
            out[k] = from_db(db, k, r[k])
        if db == "inbox":
            out["tasks"] = [
                x[0]
                for x in self._conn.execute(
                    "SELECT id FROM tasks WHERE inbox_source = ? ORDER BY created", (out["id"],)
                )
            ]
        return out

    def _where(self, db: str, f: Filter | None, params: list[Any]) -> str:
        if f is None:
            return "1"
        if "and" in f or "or" in f:
            key = "and" if "and" in f else "or"
            parts = [self._where(db, s, params) for s in f[key]] or ["1" if key == "and" else "0"]
            return "(" + f" {key.upper()} ".join(parts) + ")"
        col, op = f["field"], f["op"]  # ya validados contra la lista cerrada
        if op == "empty":
            return f"({col} IS NULL OR {col} = '')"
        if op == "not_empty":
            return f"({col} IS NOT NULL AND {col} <> '')"
        params.append(to_db(db, col, f["value"]) if col != "id" else f["value"])
        if op == "eq":
            return f"{col} IS ?"
        if op == "ne":
            return f"{col} IS NOT ?"
        return f"({col} IS NOT NULL AND {col} >= ?)"

    # --- interfaz Store ----------------------------------------------------------------

    def query(self, db: DbName, filter: Filter | None = None, sort: Sort | None = None) -> list[Row]:
        check_db(db)
        check_filter(db, filter)
        check_sort(db, sort)
        params: list[Any] = []
        sql = f"SELECT * FROM {db} WHERE {self._where(db, filter, params)}"
        if sort:
            sql += " ORDER BY " + ", ".join(f"{c} IS NULL, {c} {d.upper()}" for c, d in sort)
        try:
            with self._lock:
                return [self._row(db, r) for r in self._conn.execute(sql, params)]
        except sqlite3.Error as e:
            raise _map_error(e) from None

    def _find(self, id: str) -> tuple[str, sqlite3.Row] | None:
        for db in ("tasks", "inbox"):
            r = self._conn.execute(f"SELECT * FROM {db} WHERE id = ?", (id,)).fetchone()
            if r is not None:
                return db, r
        return None

    def get(self, id: str, consistent: bool = True) -> Row:
        if not isinstance(id, str):
            raise StoreError(400, "bad_id")
        try:
            with self._lock:
                found = self._find(id)
                if found is None:
                    raise StoreError(404, "not_found")
                return self._row(*found)
        except sqlite3.Error as e:
            raise _map_error(e) from None

    def create(self, db: DbName, fields: dict[str, Any]) -> Row:
        check_db(db)
        check_fields(db, fields)
        now = fmt_datetime(self._now())
        vals = {k: to_db(db, k, v) for k, v in fields.items()}
        vals["id"] = str(uuid.uuid4())
        vals["created"] = now
        if db == "tasks":
            vals["last_edited"] = now
        cols = ", ".join(vals)
        marks = ", ".join("?" for _ in vals)
        try:
            with self._lock:
                self._conn.execute(f"INSERT INTO {db} ({cols}) VALUES ({marks})", list(vals.values()))
                return self.get(vals["id"])
        except sqlite3.Error as e:
            raise _map_error(e) from None

    def update(self, id: str, fields: dict[str, Any]) -> Row:
        try:
            with self._lock:
                found = self._find(id)
                if found is None:
                    raise StoreError(404, "not_found")
                db = found[0]
                check_fields(db, fields)
                if not fields:
                    return self._row(*found)
                vals = {k: to_db(db, k, v) for k, v in fields.items()}
                if db == "tasks":
                    vals["last_edited"] = fmt_datetime(self._now())
                sets = ", ".join(f"{k} = ?" for k in vals)
                self._conn.execute(f"UPDATE {db} SET {sets} WHERE id = ?", [*vals.values(), id])
                return self.get(id)
        except sqlite3.Error as e:
            raise _map_error(e) from None

    def archive(self, id: str) -> None:
        self.update(id, {"status": "archived"})

    def health(self) -> str:
        try:
            with self._lock:
                self._conn.execute("SELECT 1 FROM tasks LIMIT 1").fetchall()
            return "ok"
        except sqlite3.Error:
            return "error"
