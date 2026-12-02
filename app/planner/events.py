"""Registro de uso sin contenido (SPEC §9): lista cerrada de campos, ``data/events/AAAA-MM.jsonl``, 6 meses."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any

from planner.fsutil import ensure_private_dir

MAX_EVENTS = 200
RETENTION_MONTHS = 6

TEXT_FIELDS = {
    "ev": 40, "sid": 16, "scr": 20, "dev": 10, "el": 60, "op": 20, "via": 20, "kind": 20,
    "from": 20, "to": 20, "k": 4, "os": 10, "code": 40,
}
NUMBER_FIELDS = {
    "ts", "x", "y", "dur_ms", "age_ms", "n", "actions", "vw", "vh", "step", "standalone",
}
_COUNT_FIELD = re.compile(r"^n_[a-z_]{1,20}$")  # recuentos (``n_today``, ``n_waiting``…)
_EV = re.compile(r"^[a-z0-9_:.\-]{1,40}$")
# Los textos son identificadores de controles, no frases: así no cabe un título ni un nombre.
_TOKEN = re.compile(r"^[A-Za-z0-9_:.\-]*$")
_FILE = re.compile(r"^(\d{4})-(\d{2})\.jsonl$")
# Nunca ids: UUID (o trozos), ids provisionales ``tmp-…`` ni tiras largas de hexadecimal.
_ID_LIKE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}|(^|[^A-Za-z])tmp-")
_HEX_RUN = re.compile(r"[0-9a-fA-F]{12,}")  # salvo en ``sid`` (sesión aleatoria del navegador)


class EventsError(ValueError):
    pass


def sanitize(ev: Any) -> dict[str, Any] | None:
    """Devuelve el evento limpio, o ``None`` si se descarta entero (``ev`` no válido)."""
    if not isinstance(ev, dict):
        return None
    name = ev.get("ev")
    if not isinstance(name, str) or not _EV.match(name):
        return None
    out: dict[str, Any] = {}
    for k, v in ev.items():
        if k in TEXT_FIELDS:
            if isinstance(v, str) and len(v) <= TEXT_FIELDS[k] and _TOKEN.match(v) \
                    and not _ID_LIKE.search(v) and (k == "sid" or not _HEX_RUN.search(v)):
                out[k] = v
        elif k in NUMBER_FIELDS or (isinstance(k, str) and _COUNT_FIELD.match(k)):
            if isinstance(v, bool):
                out[k] = int(v)
            elif isinstance(v, (int, float)) and abs(v) < 1e13 and v == v:
                out[k] = round(v, 2) if isinstance(v, float) else v
    return out


class EventLog:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "events"
        self._lock = threading.Lock()

    def store(self, events: Any, now: datetime) -> int:
        if not isinstance(events, list):
            raise EventsError("events: se esperaba una lista")
        if len(events) > MAX_EVENTS:
            raise EventsError("events: demasiados")
        clean = [c for c in (sanitize(e) for e in events) if c is not None]
        if not clean:
            return 0
        ensure_private_dir(self.dir)
        path = self.dir / f"{now:%Y-%m}.jsonl"
        received = int(now.timestamp() * 1000)
        lines = "".join(json.dumps({"rx": received, **c}, separators=(",", ":")) + "\n" for c in clean)
        with self._lock:
            fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(lines)
        return len(clean)

    def purge(self, today: date) -> list[str]:
        """Borra los meses anteriores a los últimos 6 (el actual cuenta)."""
        if not self.dir.exists():
            return []
        cutoff = today.year * 12 + today.month - 1 - (RETENTION_MONTHS - 1)
        removed = []
        for f in self.dir.iterdir():
            m = _FILE.match(f.name)
            if m and int(m.group(1)) * 12 + int(m.group(2)) - 1 < cutoff:
                f.unlink()
                removed.append(f.name)
        return removed

    def read(self, since_ms: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not self.dir.exists():
            return out
        for f in sorted(self.dir.iterdir()):
            if not _FILE.match(f.name):
                continue
            for line in f.read_text(encoding="utf-8").splitlines():
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("rx", 0) >= since_ms:
                    out.append(e)
        return out
