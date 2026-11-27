"""Authentication, authorization, CSRF, rate limiting, sessions and security headers."""

from __future__ import annotations

import pyotp
import pytest

from app.db import SessionLocal
from app.models import User
from app.security import encrypt, hash_password, verify_password
from tests.conftest import PASSWORD, csrf_of

PROTECTED = [
    "/",
    "/jobs",
    "/applications",
    "/contacts",
    "/resumes",
    "/studio",
    "/queue",
    "/followups",
    "/tracking",
    "/analytics",
    "/sources",
    "/settings",
    "/export/contacts.csv",
    "/settings/backup",
    "/resumes/1/download",
]


@pytest.mark.parametrize("path", PROTECTED)
def test_unauthenticated_redirects_to_login(client, path: str) -> None:  # type: ignore[no-untyped-def]
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_htmx_unauthenticated_gets_hx_redirect(client) -> None:  # type: ignore[no-untyped-def]
    r = client.get("/jobs", headers={"HX-Request": "true"}, follow_redirects=False)
    assert r.status_code == 401 and r.headers["HX-Redirect"] == "/login"


def test_setup_only_when_no_user(client) -> None:  # type: ignore[no-untyped-def]
    page = client.get("/setup")
    assert page.status_code == 200
    r = client.post("/setup", data={"csrf_token": csrf_of(page.text), "username": "me", "password": "short", "password2": "short"})
    assert r.status_code == 400
    r = client.post(
        "/setup",
        data={"csrf_token": csrf_of(page.text), "username": "me", "password": PASSWORD, "password2": PASSWORD},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert client.get("/setup", follow_redirects=False).headers["location"] == "/login"
    with SessionLocal() as s:
        u = s.query(User).one()
        assert u.password_hash.startswith("$argon2") and verify_password(u.password_hash, PASSWORD)


def _user() -> None:
    with SessionLocal() as s:
        s.add(User(username="owner", password_hash=hash_password(PASSWORD)))
        s.commit()


def test_login_failure_and_rate_limit(client) -> None:  # type: ignore[no-untyped-def]
    _user()
    tok = csrf_of(client.get("/login").text)
    for _ in range(5):
        assert client.post("/login", data={"csrf_token": tok, "username": "owner", "password": "wrong"}).status_code == 401
    assert client.post("/login", data={"csrf_token": tok, "username": "owner", "password": PASSWORD}).status_code == 429


def test_csrf_required_on_post(auth_client) -> None:  # type: ignore[no-untyped-def]
    assert auth_client.post("/sources", data={"adapter_type": "greenhouse"}).status_code == 403
    assert auth_client.post("/settings/sending", data={"csrf_token": "wrong", "send_mode": "live"}).status_code == 403
    r = auth_client.post("/jobs/1/status", data={"status": "Saved"}, headers={"X-CSRF-Token": auth_client.csrf})
    assert r.status_code == 404  # passed CSRF, job does not exist


def test_login_csrf_required(client) -> None:  # type: ignore[no-untyped-def]
    _user()
    client.get("/login")
    assert client.post("/login", data={"username": "owner", "password": PASSWORD}).status_code == 403


def test_open_redirect_blocked(client) -> None:  # type: ignore[no-untyped-def]
    _user()
    tok = csrf_of(client.get("/login").text)
    r = client.post(
        "/login", data={"csrf_token": tok, "username": "owner", "password": PASSWORD, "next": "//evil.example.com"}, follow_redirects=False
    )
    assert r.headers["location"] == "/"


def test_revoke_sessions(auth_client) -> None:  # type: ignore[no-untyped-def]
    assert auth_client.get("/settings").status_code == 200
    with SessionLocal() as s:
        s.query(User).one().session_version += 1
        s.commit()
    assert auth_client.get("/settings", follow_redirects=False).status_code == 303


def test_totp_login(client) -> None:  # type: ignore[no-untyped-def]
    secret = pyotp.random_base32()
    with SessionLocal() as s:
        s.add(User(username="owner", password_hash=hash_password(PASSWORD), totp_enabled=True, totp_secret_enc=encrypt(secret)))
        s.commit()
    tok = csrf_of(client.get("/login").text)
    r = client.post("/login", data={"csrf_token": tok, "username": "owner", "password": PASSWORD}, follow_redirects=False)
    assert r.headers["location"] == "/login/totp"
    assert client.get("/", follow_redirects=False).status_code == 303  # not logged in yet
    tok = csrf_of(client.get("/login/totp").text)
    assert client.post("/login/totp", data={"csrf_token": tok, "code": "000000"}).status_code == 401
    r = client.post("/login/totp", data={"csrf_token": tok, "code": pyotp.TOTP(secret).now()}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/").status_code == 200


def test_security_headers(client) -> None:  # type: ignore[no-untyped-def]
    r = client.get("/login")
    csp = r.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"
    cookie = r.headers.get("set-cookie", "")
    assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()


def test_resumes_not_publicly_served(auth_client) -> None:  # type: ignore[no-untyped-def]
    assert auth_client.get("/static/../data/resumes/x.pdf").status_code == 404
    assert auth_client.get("/static/resumes/x.pdf").status_code == 404


def test_production_refuses_insecure_config(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.config import Settings

    s = Settings(env="production", base_url="http://x")
    problems = s.production_problems()
    assert any("SECRET_KEY" in p for p in problems) and any("ENCRYPTION_KEY" in p for p in problems) and any("https" in p for p in problems)


def test_placeholder_values_are_treated_as_unset() -> None:
    import os

    from app import config

    overrides = {
        "APPLYFLOW_ENV": "production",
        "APPLYFLOW_SECRET_KEY": "replace-with-48-random-characters",
        "APPLYFLOW_ENCRYPTION_KEY": "replace-with-fernet-key",
        "GOOGLE_CLIENT_ID": "your-client-id.apps.googleusercontent.com",
    }
    saved = {k: os.environ.get(k) for k in overrides}
    os.environ.update(overrides)
    config.get_settings.cache_clear()
    try:
        s = config.get_settings()
        assert not s.gmail_configured and s.encryption_key == ""
        assert any("SECRET_KEY" in p for p in s.production_problems())
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        config.get_settings.cache_clear()
        assert config.get_settings().is_test and config.get_settings().gmail_configured
