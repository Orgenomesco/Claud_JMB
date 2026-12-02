"""Almacén falso en memoria con la misma interfaz (pruebas y modo E2E).

Permite simular fallos (``fail``) y consultas desfasadas (``freeze_queries``: las consultas ven una foto
antigua, como la consistencia eventual de Notion; ``get`` consistente ve el estado real).
"""

from __future__ import annotations

import copy
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from planner.model import DAYS, EFFORTS, STATUSES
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
    match,
    sort_rows,
)


class MemoryStore:
    def __init__(self, now: Callable[[], datetime] | None = None):
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._rows: dict[str, Row] = {}
        self._frozen: dict[str, Row] | None = None
        self._failures: list[StoreError] = []
        self._fail_always: StoreError | None = None
        self._lock = threading.RLock()
        self.calls: list[tuple[str, Any]] = []  # registro para las pruebas (sin contenido)

    # --- control de pruebas ----------------------------------------------------------

    def fail(self, error: StoreError, times: int = 1) -> None:
        self._failures.extend([error] * times)

    def fail_always(self, error: StoreError | None) -> None:
        self._fail_always = error

    def freeze_queries(self) -> None:
        self._frozen = copy.deepcopy(self._rows)

    def thaw_queries(self) -> None:
        self._frozen = None

    def seed(self, db: DbName, rows: list[Row]) -> list[Row]:
        """Carga filas tal cual (permite fijar ``id``, ``created`` y ``last_edited``)."""
        out = []
        with self._lock:
            for r in rows:
                row = {"_db": db, **self._blank(db), **copy.deepcopy(r)}
                row.setdefault("id", str(uuid.uuid4()))
                self._rows[row["id"]] = row
                out.append(self._public(row, self._rows))
        return out

    def all(self, db: DbName) -> list[Row]:
        return [self._public(r, self._rows) for r in self._rows.values() if r["_db"] == db]

    # --- interfaz Store -------------------------------------------------------------

    def _maybe_fail(self, op: str) -> None:
        self.calls.append((op, None))
        if self._fail_always is not None:
            raise self._fail_always
        if self._failures:
            raise self._failures.pop(0)

    @staticmethod
    def _blank(db: str) -> Row:
        if db == "tasks":
            return {
                "title": None, "status": "not_started", "day": None, "waiting_since": None,
                "mit_of": None, "due": None, "effort": None, "delegated_to": None,
                "follow_up": None, "inbox_source": None, "completed_on": None, "postponed": 0,
            }
        return {"title": None, "notes": None, "status": None}

    @staticmethod
    def _public(row: Row, source: dict[str, Row]) -> Row:
        out = copy.deepcopy(row)
        if row["_db"] == "inbox":
            out["tasks"] = [
                r["id"] for r in source.values()
                if r["_db"] == "tasks" and r.get("inbox_source") == row["id"]
            ]
        return out

    def _validate(self, db: str, row: Row) -> None:
        if db == "tasks":
            title = row.get("title")
            if not isinstance(title, str) or not 1 <= len(title) <= 500:
                raise StoreError(400, "validation")
            if row["status"] not in STATUSES or row["day"] not in (None, *DAYS):
                raise StoreError(400, "validation")
            if row["effort"] not in (None, *EFFORTS):
                raise StoreError(400, "validation")
            if row["delegated_to"] is not None and not 1 <= len(row["delegated_to"]) <= 100:
                raise StoreError(400, "validation")
            src = row.get("inbox_source")
            if src is not None and (src not in self._rows or self._rows[src]["_db"] != "inbox"):
                raise StoreError(400, "bad_relation")
            if row["mit_of"] is not None and row["status"] != "archived":
                for other in self._rows.values():
                    if (
                        other["_db"] == "tasks" and other["id"] != row.get("id")
                        and other.get("mit_of") == row["mit_of"] and other["status"] != "archived"
                    ):
                        raise StoreError(409, "mit_conflict")
        else:
            title = row.get("title")
            if not isinstance(title, str) or not 1 <= len(title) <= 500:
                raise StoreError(400, "validation")

    def query(self, db: DbName, filter: Filter | None = None, sort: Sort | None = None) -> list[Row]:
        check_db(db)
        check_filter(db, filter)
        check_sort(db, sort)
        with self._lock:
            self._maybe_fail("query")
            source = self._frozen if self._frozen is not None else self._rows
            rows = [self._public(r, source) for r in source.values() if r["_db"] == db]
        return sort_rows([r for r in rows if match(r, filter)], sort)

    def get(self, id: str, consistent: bool = True) -> Row:
        with self._lock:
            self._maybe_fail("get")
            source = self._rows if consistent or self._frozen is None else self._frozen
            if id not in source:
                raise StoreError(404, "not_found")
            return self._public(source[id], source)

    def create(self, db: DbName, fields: dict[str, Any]) -> Row:
        check_db(db)
        check_fields(db, fields)
        with self._lock:
            self._maybe_fail("create")
            now = self._now()
            row = {"_db": db, **self._blank(db), **copy.deepcopy(fields)}
            row["id"] = str(uuid.uuid4())
            row["created"] = now
            if db == "tasks":
                row["last_edited"] = now
            self._validate(db, row)
            self._rows[row["id"]] = row
            return self._public(row, self._rows)

    def update(self, id: str, fields: dict[str, Any]) -> Row:
        with self._lock:
            self._maybe_fail("update")
            if id not in self._rows:
                raise StoreError(404, "not_found")
            cur = self._rows[id]
            check_fields(cur["_db"], fields)
            row = {**cur, **copy.deepcopy(fields)}
            if row["_db"] == "tasks":
                row["last_edited"] = self._now()
            self._validate(row["_db"], row)
            self._rows[id] = row
            return self._public(row, self._rows)

    def archive(self, id: str) -> None:
        self.update(id, {"status": "archived"})

    def health(self) -> str:
        try:
            self._maybe_fail("health")
        except StoreError:
            return "error"
        return "ok"
