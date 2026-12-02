"""Avisos al cambiar de estado (SPEC §8.5). Canal: webhook genérico definido en un fichero secreto.

Fichero JSON (600, fuera de git), p. ej.::

    {"kind": "ntfy", "url": "https://ntfy.sh/<tema>", "token": "..."}
    {"kind": "generic", "url": "https://...", "token": "..."}

Sin fichero, los avisos quedan desactivados (la web sigue mostrando el estado).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx

from planner.log import log

MESSAGES = {
    ("job", "fail"): "El cierre automático de anoche no se completó.",
    ("job", "ok"): "El cierre automático se ha completado.",
    ("store", "fail"): "El almacén de tareas lleva 30 min sin responder.",
    ("store", "ok"): "El almacén de tareas vuelve a responder.",
    ("auth", "fail"): "No se pueden obtener las claves de Cloudflare Access desde hace 30 min.",
    ("auth", "ok"): "Las claves de Cloudflare Access vuelven a estar disponibles.",
    ("backup", "fail"): "La copia de seguridad diaria ha fallado.",
    ("backup", "ok"): "La copia de seguridad diaria vuelve a funcionar.",
}


class Notifier(Protocol):
    def send(self, key: str, state: str) -> bool: ...


class NullNotifier:
    enabled = False

    def send(self, key: str, state: str) -> bool:
        return False


class WebhookNotifier:
    enabled = True

    def __init__(self, conf: dict[str, Any], post: Callable[..., Any] | None = None):
        if not isinstance(conf.get("url"), str) or not conf["url"].startswith("https://"):
            raise ValueError("aviso: url https obligatoria")
        self.kind = conf.get("kind", "generic")
        self.url = conf["url"]
        self.token = conf.get("token")
        self._post = post or httpx.post

    def send(self, key: str, state: str) -> bool:
        text = "Planificador: " + MESSAGES.get((key, state), f"{key} {state}")
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            if self.kind == "ntfy":
                headers["Title"] = "Planificador"
                headers["Priority"] = "high" if state == "fail" else "default"
                r = self._post(self.url, content=text.encode(), headers=headers, timeout=10)
            else:
                r = self._post(self.url, json={"key": key, "state": state, "text": text},
                               headers=headers, timeout=10)
            r.raise_for_status()
            return True
        except Exception:
            log("alert_send_failed", key=key, state=state)
            return False


def load_notifier(path: Path | None) -> Notifier:
    if path is None or not Path(path).exists():
        return NullNotifier()
    return WebhookNotifier(json.loads(Path(path).read_text(encoding="utf-8")))
