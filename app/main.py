"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.config import get_settings
from app.db import get_db
from app.deps import LoginRequired, current_user, is_htmx, render

STATIC_DIR = Path(__file__).resolve().parent / "static"
OFFLINE_ASSETS = (
    "css/app.css",
    "css/info-tooltips.css",
    "css/suggest.css",
    "css/toasts.css",
    "js/theme-init.js",
    "js/htmx.min.js",
    "js/app.js",
    "js/offline.js",
    "js/offline-app.js",
)


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = str(record.getMessage())
        for marker in ("refresh_token", "access_token", "client_secret", "code_verifier"):
            if marker in msg:
                record.msg = "[redacted log line containing credentials]"
                record.args = ()
                break
        return True


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in ("", "uvicorn.access", "httpx", "applyflow"):
        logging.getLogger(name).addFilter(_RedactFilter())
    logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    from app.services import scheduler

    if get_settings().auto_migrate:
        from app.cli import migrate

        migrate()
    from app.services.release import record_release_safely

    record_release_safely()  # version shown in Settings goes up once per new deployment / commit
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown()


def create_app() -> FastAPI:
    settings = get_settings()
    _configure_logging()
    if settings.is_production:
        problems = settings.production_problems()
        if problems:
            raise RuntimeError("Refusing to start in production:\n- " + "\n- ".join(problems))
    settings.ensure_dirs()

    app = FastAPI(
        title="ApplyFlow",
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/api/openapi.json",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response: Response = await call_next(request)
        h = response.headers
        h.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'; "
            "form-action 'self' https://accounts.google.com",
        )
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if settings.cookie_secure:
            h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith("/static/"):
            h.setdefault("Cache-Control", "public, max-age=31536000, immutable" if request.query_params.get("v") else "no-cache")
        else:
            h.setdefault("Cache-Control", "no-store")
        return response

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="applyflow_session",
        max_age=settings.session_max_age_hours * 3600,
        same_site="lax",
        https_only=settings.cookie_secure,
    )

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    from app.routers import (
        applications,
        auth,
        auto_apply,
        campaigns,
        companies,
        contacts,
        extension_api,
        followups,
        gmail_oauth,
        interviews,
        jobs,
        messages,
        outreach,
        overview,
        quick_send,
        referrals,
        reminders,
        resumes,
        smart_email,
        sources,
        studio,
        sync,
        tracking,
    )
    from app.routers import (
        settings as settings_router,
    )

    for module in (
        extension_api,
        auto_apply,
        auth,
        overview,
        jobs,
        companies,
        referrals,
        messages,
        interviews,
        outreach,
        campaigns,
        quick_send,
        smart_email,
        applications,
        contacts,
        resumes,
        studio,
        followups,
        reminders,
        sync,
        tracking,
        sources,
        settings_router,
        gmail_oauth,
    ):
        app.include_router(module.router)

    # Installable web app (Add to Home Screen). Served from the root so the service worker controls every page.
    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest() -> JSONResponse:
        icons = [
            {"src": "/static/img/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/static/img/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/static/img/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ]
        data = {
            "name": "ApplyFlow",
            "short_name": "ApplyFlow",
            "description": "Job discovery, company research and personal outreach emails.",
            "id": "/",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "orientation": "any",
            "background_color": "#f8fafc",
            "theme_color": "#2548ea",
            "icons": icons,
        }
        return JSONResponse(data, media_type="application/manifest+json", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> Response:
        # Offline-first shell: static files are cached; pages are fetched from the network and never cached
        # (they hold private data). Offline, page loads get /offline, which shows the copy kept in IndexedDB.
        import hashlib
        import json

        from app.templating import static_url

        assets = [static_url(p) for p in OFFLINE_ASSETS]
        version = hashlib.sha256("|".join(assets).encode()).hexdigest()[:12]
        js = (STATIC_DIR / "js" / "sw.js").read_text(encoding="utf-8")
        js = js.replace("__VERSION__", version).replace("__ASSETS__", json.dumps(["/offline", *assets]))
        return Response(js, media_type="text/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    @app.get("/offline", include_in_schema=False)
    def offline_page(request: Request, db: Session = Depends(get_db)) -> Response:
        # No records in this page: it is cached by the service worker and filled in from IndexedDB.
        request.state.user = current_user(request, db)
        return render(request, None, "offline.html", {"nav": "offline"})

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, exc: LoginRequired) -> Response:
        if is_htmx(request):
            return Response(status_code=401, headers={"HX-Redirect": "/login"})
        nxt = request.url.path if request.method == "GET" else "/"
        return RedirectResponse(f"/login?next={nxt}", status_code=303)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
        if request.url.path.startswith("/api/") or request.headers.get("accept", "").startswith("application/json"):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        if is_htmx(request):
            return Response(str(exc.detail), status_code=exc.status_code, media_type="text/plain")
        return render(request, None, "error.html", {"status": exc.status_code, "detail": exc.detail}, status_code=exc.status_code)

    return app


app = create_app()
