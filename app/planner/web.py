"""Aplicación web (FastAPI): rutas de SPEC §8, autenticación, anti-CSRF y cabeceras (SPEC §10)."""

from __future__ import annotations

import json
import re
import time as _time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from planner.auth import COOKIE, HEADER, AccessAuth, AuthError
from planner.log import log
from planner.service import ApiError, Planner
from planner.store.base import StoreError

MAX_BODY = 256 * 1024
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
                          "interest-cohort=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",
}
_ID_IN_PATH = re.compile(r"/[0-9a-f]{8}-[0-9a-f-]{27}")
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def err(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


class Security(BaseHTTPMiddleware):
    """Cabeceras en todas las respuestas, ``no-store`` en la API, anti-CSRF y log de acceso sin contenido."""

    def __init__(self, app, public_origin: str | None):
        super().__init__(app)
        self.public_origin = public_origin.rstrip("/") if public_origin else None

    def _expected_origin(self, request: Request) -> str:
        if self.public_origin:
            return self.public_origin
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        return f"{proto}://{request.headers.get('host', '')}"

    def _csrf_ok(self, request: Request) -> bool:
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return False
        site = request.headers.get("sec-fetch-site")
        origin = request.headers.get("origin")
        if site is None and origin is None:
            return False
        if site is not None and site != "same-origin":
            return False
        if origin is not None and origin.rstrip("/") != self._expected_origin(request):
            return False
        return True

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]):
        start = _time.monotonic()
        path = request.url.path
        if request.method in UNSAFE and (path.startswith("/api/") or path.startswith("/_ctl/")) \
                and not self._csrf_ok(request):
            log("csrf_denied", method=request.method)
            response: Response = err(403, "csrf")
        else:
            try:
                response = await call_next(request)
            except Exception as e:  # nunca una respuesta sin cabeceras ni con detalles internos
                log("unhandled_error", error=type(e).__name__)
                response = err(500, "internal")
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if path.startswith("/api/") or path in ("/health", "/livez"):
            response.headers["Cache-Control"] = "no-store"
        if path not in ("/livez", "/health"):
            log("http", method=request.method, path=_ID_IN_PATH.sub("/{id}", path)[:64],
                status=response.status_code, ms=int((_time.monotonic() - start) * 1000))
        return response


def create_app(
    planner: Planner,
    auth: AccessAuth,
    *,
    public_origin: str | None = None,
    static_dir: Path | None = None,
    monotonic: Callable[[], float] = _time.monotonic,
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Security, public_origin=public_origin)
    app.state.planner = planner

    def note_auth_keys() -> None:
        """La alerta «auth» la decide el job; aquí solo se apunta desde cuándo fallan las claves."""
        ok = auth.keys_ok
        if ok is None:
            return
        st = planner.state.load()
        since = st.get("auth_down_since")
        if ok and since:
            planner.state.update(lambda s: s.__setitem__("auth_down_since", None))
        elif not ok and not since:
            now = datetime.now(timezone.utc).isoformat()
            planner.state.update(lambda s: s.__setitem__("auth_down_since", now))

    def user_of(request: Request) -> str:
        token = request.headers.get(HEADER) or request.cookies.get(COOKIE)
        try:
            return auth.verify(token)
        finally:
            note_auth_keys()

    async def body_of(request: Request) -> Any:
        if request.method not in UNSAFE:
            return None
        declared = request.headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY):
            raise ApiError(400, "too_large")
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BODY:
                raise ApiError(400, "too_large")
            chunks.append(chunk)
        raw = b"".join(chunks)
        try:
            return json.loads(raw or b"null")
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            raise ApiError(400, "json") from None

    def route(fn: Callable[..., Any]):
        """Lee el cuerpo en el bucle de eventos; autenticación y almacén van a otro hilo
        (son E/S bloqueante: red de Cloudflare, SQLite, ``flock``) para no congelar la web."""

        def work(request: Request, body: Any) -> Response:
            try:
                user = user_of(request)
            except AuthError as e:
                log("auth_denied", reason=e.reason)
                return err(e.status, "auth")
            try:
                return JSONResponse(fn(request, user, body))
            except ApiError as e:
                return err(e.status, e.code)
            except StoreError as e:
                log("store_error", status=e.status, code=e.code)
                if e.status == 404:
                    return err(404, "not_found")
                return err(400, "rejected") if e.rejected else err(502, "store")

        async def handler(request: Request):
            try:
                body = await body_of(request)
            except ApiError as e:
                return err(e.status, e.code)
            return await run_in_threadpool(work, request, body)

        return handler

    # --- sin autenticación ------------------------------------------------------------

    @app.get("/livez")
    async def livez():
        return {"ok": True}

    @app.get("/health")
    async def health():
        try:
            status = await run_in_threadpool(planner.health, monotonic)
        except Exception:
            status = "unknown"
        return {"ok": True, "store": status}

    # --- API -----------------------------------------------------------------------------

    def me(request, user, body):
        return {"user": user}

    def board(request, user, body):
        return planner.board()

    def inbox(request, user, body):
        return planner.inbox()

    def inbox_create(request, user, body):
        return planner.inbox_create(body)

    def create_task(request, user, body):
        return planner.create(body)

    def act(request, user, body):
        return planner.act(request.path_params["task_id"], body)

    def batch(request, user, body):
        return planner.batch(body)

    def close_start(request, user, body):
        return planner.close_start(body)

    def close(request, user, body):
        return planner.close(body)

    def done(request, user, body):
        return planner.done_this_week()

    def history(request, user, body):
        return planner.history(request.query_params.get("weeks", "4"))

    def settings_get(request, user, body):
        return planner.settings_json()

    def settings_post(request, user, body):
        return planner.save_settings(body)

    def events(request, user, body):
        return planner.store_events(body)

    routes = [
        ("GET", "/api/me", me),
        ("GET", "/api/board", board),
        ("GET", "/api/inbox", inbox),
        ("POST", "/api/inbox", inbox_create),
        ("POST", "/api/tasks", create_task),
        ("POST", "/api/tasks/{task_id}", act),
        ("POST", "/api/batch", batch),
        ("POST", "/api/close/start", close_start),
        ("POST", "/api/close", close),
        ("GET", "/api/done", done),
        ("GET", "/api/history", history),
        ("GET", "/api/settings", settings_get),
        ("POST", "/api/settings", settings_post),
        ("POST", "/api/events", events),
    ]
    for method, path, fn in routes:
        app.add_api_route(path, route(fn), methods=[method], include_in_schema=False)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                   include_in_schema=False)
    async def api_404(request: Request, rest: str):
        def work() -> Response:
            try:
                user_of(request)
            except AuthError as e:
                return err(e.status, "auth")
            return err(404, "not_found")

        return await run_in_threadpool(work)

    if static_dir is not None and static_dir.exists():
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    return app
