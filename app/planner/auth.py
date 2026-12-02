"""Validación del JWT de Cloudflare Access (SPEC §10, DECISIONS P4).

La app no confía en que el túnel haya filtrado: comprueba firma (RS256, claves de
``https://<equipo>/cdn-cgi/access/certs``), ``aud``, ``iss``, caducidad y que el correo esté en la lista
permitida. Las claves se cachean; si no se pueden descargar y no hay ninguna en caché → 503.
"""

from __future__ import annotations

import json
import threading
import time as _time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx
import jwt

HEADER = "cf-access-jwt-assertion"
COOKIE = "CF_Authorization"
KEYS_TTL_S = 3600
REFRESH_MIN_INTERVAL_S = 60


class AuthError(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status  # 403 o 503
        self.reason = reason


def http_jwks_fetcher(team_domain: str, timeout: float = 5.0) -> Callable[[], dict[str, Any]]:
    url = f"https://{team_domain}/cdn-cgi/access/certs"

    def fetch() -> dict[str, Any]:
        r = httpx.get(url, timeout=timeout)
        r.raise_for_status()
        return r.json()

    return fetch


def load_allowed_emails(path: Path) -> frozenset[str]:
    """Fichero secreto (600, fuera de git): un correo por línea."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return frozenset(x.strip().lower() for x in lines if x.strip() and not x.startswith("#"))


@dataclass
class AccessConfig:
    team_domain: str  # p. ej. "miequipo.cloudflareaccess.com"
    audience: str  # AUD de la aplicación de Access
    allowed: frozenset[str]

    @property
    def issuer(self) -> str:
        return f"https://{self.team_domain}"


class AccessAuth:
    def __init__(
        self,
        config: AccessConfig,
        fetch_jwks: Callable[[], dict[str, Any]],
        monotonic: Callable[[], float] = _time.monotonic,
        leeway_s: int = 30,
    ):
        self.config = config
        self._fetch = fetch_jwks
        self._monotonic = monotonic
        self._leeway = leeway_s
        self._keys: dict[str, Any] = {}
        self._fetched_at: float | None = None
        self._last_try: float | None = None
        self._lock = threading.Lock()
        self.keys_ok: bool | None = None  # para la alerta «auth»

    # --- claves ------------------------------------------------------------------

    def _refresh(self, force: bool = False) -> None:
        """Descarga las claves si han caducado (o si se fuerza por un ``kid`` nuevo).

        Como mucho un intento por minuto, se fuerce o no: si Cloudflare no responde, cada petición
        no vuelve a esperar a la red; se siguen usando las claves en caché (aunque hayan caducado).
        """
        now = self._monotonic()
        with self._lock:
            fresh = self._fetched_at is not None and now - self._fetched_at < KEYS_TTL_S
            if fresh and not force:
                return
            if self._last_try is not None and now - self._last_try < REFRESH_MIN_INTERVAL_S:
                if not self._keys:
                    raise AuthError(503, "keys_unavailable")
                return
            self._last_try = now
            try:
                data = self._fetch()
                keys = {}
                for k in data.get("keys", []):
                    if k.get("kid") and k.get("kty") == "RSA":
                        keys[k["kid"]] = jwt.PyJWK(k, algorithm="RS256").key
                if not keys:
                    raise ValueError("sin claves")
                self._keys = keys
                self._fetched_at = now
                self.keys_ok = True
            except Exception:  # red, JSON, formato: se trata igual
                # Solo cuenta como caída (alerta «auth») si ya no quedan claves vigentes.
                if not fresh:
                    self.keys_ok = False
                if not self._keys:
                    raise AuthError(503, "keys_unavailable") from None

    def _key_for(self, kid: str) -> Any:
        self._refresh()
        if kid not in self._keys:
            self._refresh(force=True)  # rotación de claves
        if kid not in self._keys:
            raise AuthError(403, "unknown_kid")
        return self._keys[kid]

    # --- verificación -------------------------------------------------------------

    def verify(self, token: str | None) -> str:
        """Devuelve el correo del usuario o lanza ``AuthError``."""
        if not token:
            raise AuthError(403, "missing")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise AuthError(403, "malformed") from None
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise AuthError(403, "bad_alg")
        key = self._key_for(header["kid"])
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.config.audience,
                issuer=self.config.issuer,
                leeway=self._leeway,
                options={"require": ["exp", "iat", "aud", "iss"]},
            )
        except jwt.InvalidAudienceError:
            raise AuthError(403, "bad_aud") from None
        except jwt.InvalidIssuerError:
            raise AuthError(403, "bad_iss") from None
        except jwt.ExpiredSignatureError:
            raise AuthError(403, "expired") from None
        except jwt.PyJWTError:
            raise AuthError(403, "bad_token") from None
        email = claims.get("email")
        if not isinstance(email, str) or email.strip().lower() not in self.config.allowed:
            raise AuthError(403, "not_allowed")
        return email.strip().lower()


def static_jwks(jwks: dict[str, Any]) -> Callable[[], dict[str, Any]]:
    return lambda: json.loads(json.dumps(jwks))
