"""Interfaz común de almacenamiento (ONBOARDING §8).

Filas = ``dict`` con los nombres de campo de SPEC §3 y tipos Python (``date``, ``datetime``, ``int``,
``str``/``None``). Cada fila lleva además ``_db`` (``"tasks"`` o ``"inbox"``); las de Inbox llevan ``tasks``
(ids de la relación inversa).

Filtros (anidables)::

    {"and": [F, ...]} | {"or": [F, ...]}
    {"field": "day", "op": "eq" | "ne" | "empty" | "not_empty" | "gte", "value": ...}

Orden: ``[("due", "asc"), ("created", "desc"), ...]`` (los vacíos, al final).
"""

from __future__ import annotations

import threading
import time as _time
from datetime import date, datetime
from typing import Any, Callable, Literal, Protocol

from planner.model import INBOX_WRITABLE, TASK_WRITABLE

DbName = Literal["tasks", "inbox"]
Row = dict[str, Any]
Filter = dict[str, Any]
Sort = list[tuple[str, str]]

TASK_FIELDS = ("id", *TASK_WRITABLE, "created", "last_edited")
INBOX_FIELDS = ("id", *INBOX_WRITABLE, "created")
QUERYABLE = {"tasks": set(TASK_FIELDS), "inbox": set(INBOX_FIELDS)}
WRITABLE = {"tasks": set(TASK_WRITABLE), "inbox": set(INBOX_WRITABLE)}
FILTER_OPS = ("eq", "ne", "empty", "not_empty", "gte")


class StoreError(Exception):
    """Error común. ``status``: 0 = red/tiempo, 4xx = rechazada, 5xx = caído."""

    def __init__(self, status: int, code: str, retry_after: float | None = None):
        super().__init__(f"store error {status} {code}")
        self.status = status
        self.code = code
        self.retry_after = retry_after

    @property
    def rejected(self) -> bool:
        return 400 <= self.status < 500 and self.status != 429

    @property
    def safe_to_retry_create(self) -> bool:
        """Solo es seguro repetir una creación si el almacén seguro que no la procesó."""
        return self.status == 429 or (self.status == 0 and self.code == "connect")


class Store(Protocol):
    def query(self, db: DbName, filter: Filter | None = None, sort: Sort | None = None) -> list[Row]: ...
    def get(self, id: str, consistent: bool = True) -> Row: ...
    def create(self, db: DbName, fields: dict[str, Any]) -> Row: ...
    def update(self, id: str, fields: dict[str, Any]) -> Row: ...
    def archive(self, id: str) -> None: ...
    def health(self) -> str: ...


# --- Validación y evaluación de filtros (compartida por los adaptadores) -------------------


def check_db(db: str) -> None:
    if db not in QUERYABLE:
        raise StoreError(400, "bad_db")


def check_fields(db: str, fields: dict[str, Any]) -> None:
    bad = set(fields) - WRITABLE[db]
    if bad:
        raise StoreError(400, "bad_field")


def check_filter(db: str, f: Filter | None) -> None:
    if f is None:
        return
    if not isinstance(f, dict):
        raise StoreError(400, "bad_filter")
    for key in ("and", "or"):
        if key in f:
            if set(f) != {key} or not isinstance(f[key], list):
                raise StoreError(400, "bad_filter")
            for sub in f[key]:
                check_filter(db, sub)
            return
    if f.get("field") not in QUERYABLE[db] or f.get("op") not in FILTER_OPS:
        raise StoreError(400, "bad_filter")
    if f["op"] in ("eq", "ne", "gte") and "value" not in f:
        raise StoreError(400, "bad_filter")


def check_sort(db: str, sort: Sort | None) -> None:
    for fld, direction in sort or []:
        if fld not in QUERYABLE[db] or direction not in ("asc", "desc"):
            raise StoreError(400, "bad_sort")


def match(row: Row, f: Filter | None) -> bool:
    if f is None:
        return True
    if "and" in f:
        return all(match(row, s) for s in f["and"])
    if "or" in f:
        return any(match(row, s) for s in f["or"])
    v = row.get(f["field"])
    op = f["op"]
    if op == "empty":
        return v in (None, "")
    if op == "not_empty":
        return v not in (None, "")
    if op == "eq":
        return v == f["value"]
    if op == "ne":
        return v != f["value"]
    if op == "gte":
        return v is not None and v >= f["value"]
    raise StoreError(400, "bad_filter")


def sort_rows(rows: list[Row], sort: Sort | None) -> list[Row]:
    for fld, direction in reversed(sort or []):
        present = [r for r in rows if r.get(fld) is not None]
        missing = [r for r in rows if r.get(fld) is None]
        present.sort(key=lambda r: r[fld], reverse=direction == "desc")
        rows = present + missing
    return rows


# --- Reintentos y límite de peticiones -------------------------------------------------------


class RateLimiter:
    """Como mucho ``rate`` peticiones por segundo (espaciado mínimo entre llamadas)."""

    def __init__(
        self,
        rate: float,
        monotonic: Callable[[], float] = _time.monotonic,
        sleep: Callable[[float], None] = _time.sleep,
    ):
        self.interval = 1.0 / rate if rate > 0 else 0.0
        self._monotonic = monotonic
        self._sleep = sleep
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        if not self.interval:
            return
        with self._lock:
            now = self._monotonic()
            if now < self._next:
                self._sleep(self._next - now)
                now = self._next
            self._next = now + self.interval


class RetryingStore:
    """Envuelve un adaptador: reintentos con espera exponencial en 429 (respeta ``Retry-After``),
    5xx y red — **salvo** en ``create``, que solo se repite si es seguro que no se procesó."""

    def __init__(
        self,
        inner: Store,
        *,
        retries: int = 4,
        base_delay: float = 0.5,
        max_delay: float = 30.0,
        rate: float = 0.0,
        sleep: Callable[[float], None] = _time.sleep,
        monotonic: Callable[[], float] = _time.monotonic,
    ):
        self.inner = inner
        self.retries = retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self._sleep = sleep
        self.limiter = RateLimiter(rate, monotonic, sleep)

    def _call(self, fn: Callable[[], Any], *, is_create: bool = False) -> Any:
        attempt = 0
        while True:
            self.limiter.wait()
            try:
                return fn()
            except StoreError as e:
                retryable = e.safe_to_retry_create if is_create else (
                    e.status == 429 or e.status == 0 or e.status >= 500
                )
                if not retryable or attempt >= self.retries:
                    raise
                delay = min(self.max_delay, self.base_delay * (2**attempt))
                if e.status == 429 and e.retry_after is not None:
                    delay = max(delay, e.retry_after)
                self._sleep(delay)
                attempt += 1

    def query(self, db, filter=None, sort=None):
        return self._call(lambda: self.inner.query(db, filter, sort))

    def get(self, id, consistent=True):
        return self._call(lambda: self.inner.get(id, consistent))

    def create(self, db, fields):
        return self._call(lambda: self.inner.create(db, fields), is_create=True)

    def update(self, id, fields):
        return self._call(lambda: self.inner.update(id, fields))

    def archive(self, id):
        return self._call(lambda: self.inner.archive(id))

    def health(self):
        return self.inner.health()


def is_date_value(v: Any) -> bool:
    return isinstance(v, date) and not isinstance(v, datetime)
