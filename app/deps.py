"""Request dependencies: authentication, CSRF protection, flash messages, rendering."""

from __future__ import annotations

import time
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import User
from app.security import csrf_matches, new_csrf_token
from app.templating import templates

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class LoginRequired(Exception):
    pass


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = new_csrf_token()
        request.session["csrf"] = token
    return str(token)


async def csrf_protect(request: Request) -> None:
    if request.method not in UNSAFE_METHODS:
        return
    provided = request.headers.get("x-csrf-token")
    if not provided:
        ctype = request.headers.get("content-type", "")
        if "form" in ctype:
            form = await request.form()
            provided = str(form.get("csrf_token") or "")
    if not csrf_matches(request.session.get("csrf"), provided):
        raise HTTPException(status_code=403, detail="CSRF token missing or invalid. Reload the page and try again.")


def current_user(request: Request, db: Session) -> User | None:
    uid = request.session.get("uid")
    if not uid:
        return None
    settings = get_settings()
    if time.time() - float(request.session.get("login_at", 0)) > settings.session_max_age_hours * 3600:
        request.session.clear()
        return None
    user = db.get(User, int(uid))
    if user is None or user.session_version != request.session.get("sv"):
        request.session.clear()
        return None
    return user


def require_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = current_user(request, db)
    if user is None:
        raise LoginRequired()
    request.state.user = user
    return user


def has_any_user(db: Session) -> bool:
    return db.scalar(select(User.id).limit(1)) is not None


def flash(request: Request, message: str, level: str = "info") -> None:
    items = list(request.session.get("flash", []))
    items.append({"m": message[:500], "l": level})
    request.session["flash"] = items[-5:]


def pop_flashes(request: Request) -> list[dict[str, str]]:
    return list(request.session.pop("flash", []) or [])


def is_htmx(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


def render(request: Request, db: Session | None, name: str, ctx: dict[str, Any] | None = None, status_code: int = 200) -> HTMLResponse:
    from app.services import suggestions
    from app.services.common import get_gmail_state, get_profile

    context: dict[str, Any] = {
        "request": request,
        "csrf": csrf_token(request),
        "settings": get_settings(),
        "user": getattr(request.state, "user", None),
        "flashes": pop_flashes(request),
        "path": request.url.path,
    }
    if db is not None and context["user"] is not None:
        context["profile"] = get_profile(db)
        context["gmail_state"] = get_gmail_state(db)
        from app.routers.sync import data_version

        context["sync_version"] = data_version(db)
        context["sg"] = lambda key, dom_id=None: suggestions.datalist_html(
            db, key, dom_id
        )  # {{ sg("positions") }} -> hidden suggestion list
    context.update(ctx or {})
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def redirect(url: str, request: Request | None = None) -> Response:
    if request is not None and is_htmx(request):
        return Response(status_code=204, headers={"HX-Redirect": url})
    return RedirectResponse(url, status_code=303)


def safe_back(value: Any, default: str) -> str:
    """A same-site path from a form's ``back`` field; anything else (absolute URLs, ``//host``, backslashes) -> default."""
    v = str(value or "").strip()
    if v.startswith("/") and not v.startswith("//") and "\\" not in v and "\n" not in v and "\r" not in v:
        return v
    return default


def form_bool(form: Any, key: str) -> bool:
    return str(form.get(key, "")).lower() in {"1", "true", "on", "yes"}


def form_int(form: Any, key: str, default: int | None = None) -> int | None:
    try:
        v = str(form.get(key, "")).strip()
        return int(v) if v else default
    except ValueError:
        return default
