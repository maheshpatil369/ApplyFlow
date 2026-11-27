"""Login, optional TOTP, logout, and first-run owner setup."""

from __future__ import annotations

import time

import pyotp
from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db, utcnow
from app.deps import client_ip, csrf_protect, current_user, flash, has_any_user, redirect, render
from app.models import User
from app.security import constant_time_equals, decrypt, hash_password, new_csrf_token, password_problems, rate_limiter, verify_password
from app.services.common import audit, get_profile
from app.services.drafts import ensure_default_templates

router = APIRouter()


def _safe_next(nxt: str | None) -> str:
    if nxt and nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt:
        return nxt
    return "/"


def _start_session(request: Request, user: User) -> None:
    request.session.clear()
    request.session["uid"] = user.id
    request.session["sv"] = user.session_version
    request.session["login_at"] = time.time()
    request.session["csrf"] = new_csrf_token()


@router.get("/login")
def login_form(request: Request, next: str = "/", db: Session = Depends(get_db)) -> Response:
    if not has_any_user(db):
        return redirect("/setup")
    if current_user(request, db):
        return redirect(_safe_next(next))
    return render(request, None, "auth/login.html", {"next": _safe_next(next)})


@router.post("/login", dependencies=[Depends(csrf_protect)])
async def login(request: Request, db: Session = Depends(get_db)) -> Response:
    settings = get_settings()
    form = await request.form()
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))
    nxt = _safe_next(str(form.get("next", "/")))
    ip = client_ip(request)
    if not (
        rate_limiter.hit(f"login-ip:{ip}", settings.login_rate_limit, settings.login_rate_window_seconds)
        and rate_limiter.hit(f"login-user:{username.lower()}", settings.login_rate_limit * 2, settings.login_rate_window_seconds)
    ):
        audit(db, "auth.rate_limited", ip=ip, username=username[:80])
        db.commit()
        return render(request, None, "auth/login.html", {"error": "Too many attempts. Try again later.", "next": nxt}, 429)
    user = db.scalar(select(User).where(User.username == username))
    if user is None or not verify_password(user.password_hash, password):
        audit(db, "auth.login_failed", ip=ip, username=username[:80])
        db.commit()
        return render(request, None, "auth/login.html", {"error": "Invalid username or password.", "next": nxt}, 401)
    if user.totp_enabled:
        request.session.clear()
        request.session["pending_uid"] = user.id
        request.session["pending_at"] = time.time()
        request.session["pending_next"] = nxt
        request.session["csrf"] = new_csrf_token()
        return redirect("/login/totp")
    _start_session(request, user)
    user.last_login_at = utcnow()
    audit(db, "auth.login", "user", user.id, actor=user.username, ip=ip)
    db.commit()
    return redirect(nxt)


@router.get("/login/totp")
def totp_form(request: Request) -> Response:
    if not request.session.get("pending_uid"):
        return redirect("/login")
    return render(request, None, "auth/totp.html")


@router.post("/login/totp", dependencies=[Depends(csrf_protect)])
async def totp_verify(request: Request, db: Session = Depends(get_db)) -> Response:
    settings = get_settings()
    form = await request.form()
    uid = request.session.get("pending_uid")
    if not uid or time.time() - float(request.session.get("pending_at", 0)) > 300:
        request.session.clear()
        return redirect("/login")
    ip = client_ip(request)
    if not rate_limiter.hit(f"totp:{ip}", settings.login_rate_limit, settings.login_rate_window_seconds):
        return render(request, None, "auth/totp.html", {"error": "Too many attempts. Try again later."}, 429)
    user = db.get(User, int(uid))
    code = str(form.get("code", "")).replace(" ", "")
    if user is None or not user.totp_secret_enc or not pyotp.TOTP(decrypt(user.totp_secret_enc)).verify(code, valid_window=1):
        audit(db, "auth.totp_failed", "user", uid, ip=ip)
        db.commit()
        return render(request, None, "auth/totp.html", {"error": "Invalid code."}, 401)
    nxt = _safe_next(request.session.get("pending_next"))
    _start_session(request, user)
    user.last_login_at = utcnow()
    audit(db, "auth.login", "user", user.id, actor=user.username, ip=ip, totp=True)
    db.commit()
    return redirect(nxt)


@router.post("/logout", dependencies=[Depends(csrf_protect)])
def logout(request: Request) -> Response:
    request.session.clear()
    return redirect("/login")


@router.get("/setup")
def setup_form(request: Request, db: Session = Depends(get_db)) -> Response:
    if has_any_user(db):
        return redirect("/login")
    return render(request, None, "auth/setup.html", {"token_required": bool(get_settings().setup_token) or get_settings().is_production})


@router.post("/setup", dependencies=[Depends(csrf_protect)])
async def setup(request: Request, db: Session = Depends(get_db)) -> Response:
    settings = get_settings()
    if has_any_user(db):
        return redirect("/login")
    form = await request.form()
    ip = client_ip(request)
    token_required = bool(settings.setup_token) or settings.is_production
    ctx = {"token_required": token_required}
    if not rate_limiter.hit(f"setup:{ip}", 10, 3600):
        return render(request, None, "auth/setup.html", {**ctx, "error": "Too many attempts."}, 429)
    if token_required:
        if not settings.setup_token:
            return render(
                request, None, "auth/setup.html", {**ctx, "error": "Set APPLYFLOW_SETUP_TOKEN or use `python -m app.cli create-user`."}, 403
            )
        if not constant_time_equals(str(form.get("setup_token", "")), settings.setup_token):
            return render(request, None, "auth/setup.html", {**ctx, "error": "Setup token is incorrect."}, 403)
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))
    if not username or len(username) > 80:
        return render(request, None, "auth/setup.html", {**ctx, "error": "Choose a username."}, 400)
    problems = password_problems(password)
    if password != str(form.get("password2", "")):
        problems.append("Passwords do not match.")
    if problems:
        return render(request, None, "auth/setup.html", {**ctx, "error": " ".join(problems)}, 400)
    user = User(username=username, password_hash=hash_password(password))
    db.add(user)
    get_profile(db)
    ensure_default_templates(db)
    db.flush()
    audit(db, "auth.owner_created", "user", user.id, actor=username, ip=ip)
    db.commit()
    _start_session(request, user)
    flash(request, "Account created. Let's set up your profile.", "success")
    return redirect("/onboarding")
