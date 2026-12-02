"""Logs a stdout en formato ``[evento] clave=valor`` sin contenido de tareas (SPEC §10).

Solo se admiten valores «de máquina»: números, booleanos, fechas y textos cortos de ``[A-Za-z0-9_.:/{}-]``.
Cualquier otra cosa (un título, un nombre con espacios, un token largo) se sustituye por ``?``.
"""

from __future__ import annotations

import re
import sys
from datetime import date, datetime
from typing import Any, Callable, TextIO

_SAFE = re.compile(r"^[A-Za-z0-9_.:/{}-]{0,64}$")
_EVENT = re.compile(r"^[a-z0-9_]{1,40}$")


def _fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, str) and _SAFE.match(v):
        return v or "-"
    return "?"


class Logger:
    def __init__(self, out: TextIO | None = None):
        self._out = out
        self.sinks: list[Callable[[str], None]] = []

    def __call__(self, event: str, **kv: Any) -> None:
        if not _EVENT.match(event):
            event = "invalid_event"
        line = f"[{event}]" + "".join(f" {k}={_fmt(v)}" for k, v in kv.items() if _EVENT.match(k))
        out = self._out or sys.stdout
        print(line, file=out, flush=True)
        for sink in self.sinks:
            sink(line)


log = Logger()
