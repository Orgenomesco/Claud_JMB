"""Estado local (``data/state.json``, SPEC §3.3) y cerrojo de escrituras compartido por web y job."""

from __future__ import annotations

import copy
import json
import threading
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from planner.fsutil import atomic_write_text, ensure_private_dir, file_lock
from planner.log import log

DEFAULT_STATE: dict[str, Any] = {
    "installed": None,  # AAAA-MM-DD: día lógico de la primera instalación
    "closed": None,  # último día lógico cerrado
    "job": None,  # {date, steps, attempts, error, expired, done, next_retry, finished_at}
    "carried": None,  # {date, ids}: lo que el paso a sacó de Hoy
    "recur": {},  # {plantilla: {task, date}}
    "auto_tomorrow": None,  # {date, ids}: metidos en Mañana por el paso f / abrir el cierre
    "alerts": {},  # {clave: "fail" | "ok"}
    "auth_down_since": None,  # fecha-hora ISO; la escribe la web, la lee el job
}


class StateFile:
    """``state.json`` con lectura-modificación-escritura bajo cerrojo entre procesos."""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir)
        ensure_private_dir(self.dir)
        self.path = self.dir / "state.json"
        self._lock_path = self.dir / ".state.lock"
        self._tlock = threading.RLock()

    def _read(self) -> dict[str, Any]:
        state = copy.deepcopy(DEFAULT_STATE)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError
            state.update({k: v for k, v in raw.items() if k in DEFAULT_STATE})
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log("state_corrupt")
        return state

    def load(self) -> dict[str, Any]:
        with self._tlock, file_lock(self._lock_path):
            return self._read()

    def update(self, fn: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
        """Aplica ``fn(state)`` (que lo modifica en sitio) y guarda de forma atómica."""
        with self._tlock, file_lock(self._lock_path):
            state = self._read()
            fn(state)
            atomic_write_text(self.path, json.dumps(state, ensure_ascii=False, indent=1, default=_json))
            return state

    def ensure_installed(self, today: date) -> dict[str, Any]:
        def fn(s):
            if not s.get("installed"):
                s["installed"] = today.isoformat()
                log("installed", date=today)

        return self.update(fn)


def _json(v: Any) -> Any:
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    raise TypeError(type(v).__name__)


class WriteLock:
    """Cerrojo de escrituras: en serie dentro del proceso y entre procesos (web y job)."""

    def __init__(self, data_dir: Path):
        self._path = Path(data_dir) / ".write.lock"
        self._tlock = threading.Lock()

    @contextmanager
    def __call__(self) -> Iterator[None]:
        with self._tlock, file_lock(self._path):
            yield


def ids_for(state: dict[str, Any], key: str, day: date) -> set[str]:
    entry = state.get(key) or {}
    if entry.get("date") == day.isoformat():
        return set(entry.get("ids") or [])
    return set()


def add_id(state: dict[str, Any], key: str, day: date, tid: str, **extra: Any) -> None:
    """Añade un id a ``state[key]`` del día (se vacía si era de otro día)."""
    entry = state.get(key) or {}
    if entry.get("date") != day.isoformat():
        entry = {"date": day.isoformat(), "ids": []}
    if tid not in entry["ids"]:
        entry["ids"] = [*entry["ids"], tid]
    entry.update(extra)
    state[key] = entry
