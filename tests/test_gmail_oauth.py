"""Gmail OAuth flow (mocked): state/CSRF validation, PKCE, encrypted token storage, refresh, revoke."""

from __future__ import annotations

import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.models import GmailSyncState
from app.security import decrypt
from app.services import gmail
from tests.conftest import connect_gmail


def test_authorization_url_and_state() -> None:
    session: dict = {}
    url = gmail.start_authorization(session)
    q = parse_qs(urlsplit(url).query)
    assert url.startswith(gmail.AUTH_URL)
    assert q["access_type"] == ["offline"] and q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == ["http://testserver/gmail/callback"]
    assert set(q["scope"][0].split()) == {gmail.SCOPE_SEND, gmail.SCOPE_COMPOSE, gmail.SCOPE_READONLY}
    assert q["state"][0] == session["oauth_state"]["state"]
    verifier = gmail.validate_state(session, q["state"][0])
    assert verifier and "oauth_state" not in session  # single use
    with pytest.raises(gmail.GmailError):
        gmail.validate_state(session, q["state"][0])


def test_state_mismatch_and_expiry() -> None:
    session: dict = {}
    gmail.start_authorization(session)
    with pytest.raises(gmail.GmailError, match="mismatch"):
        gmail.validate_state(session, "attacker-state")
    gmail.start_authorization(session)
    session["oauth_state"]["ts"] = int(time.time()) - gmail.STATE_TTL_SECONDS - 5
    with pytest.raises(gmail.GmailError, match="expired"):
        gmail.validate_state(session, session["oauth_state"]["state"])
    with pytest.raises(gmail.GmailError, match="missing"):
        gmail.validate_state({}, "x")


def _google(handler_calls: list) -> httpx.MockTransport:  # type: ignore[type-arg]
    def handler(req: httpx.Request) -> httpx.Response:
        handler_calls.append(req)
        if req.url.host == "oauth2.googleapis.com" and req.url.path == "/token":
            body = parse_qs(req.content.decode())
            if body.get("grant_type") == ["authorization_code"]:
                assert body["code_verifier"] and body["code"] == ["the-code"]
                return httpx.Response(
                    200,
                    json={
                        "access_token": "AT-1",
                        "refresh_token": "RT-SECRET",
                        "expires_in": 3600,
                        "scope": f"{gmail.SCOPE_SEND} {gmail.SCOPE_READONLY}",
                    },
                )
            return httpx.Response(200, json={"access_token": "AT-2", "expires_in": 3600})
        if req.url.path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": "Me@Gmail.com", "historyId": "123"})
        if req.url.path == "/revoke":
            return httpx.Response(200)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_exchange_code_stores_encrypted_tokens(db) -> None:  # type: ignore[no-untyped-def]
    calls: list = []
    st = gmail.exchange_code(db, "the-code", "verifier", transport=_google(calls))
    assert st.email_address == "me@gmail.com"
    row = db.query(GmailSyncState).one()
    assert "RT-SECRET" not in row.refresh_token_enc and decrypt(row.refresh_token_enc) == "RT-SECRET"
    assert "AT-1" not in row.access_token_enc


def test_exchange_requires_compose_scope(db) -> None:  # type: ignore[no-untyped-def]
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "scope": gmail.SCOPE_READONLY})

    with pytest.raises(gmail.GmailError, match="not granted"):
        gmail.exchange_code(db, "c", "v", transport=httpx.MockTransport(handler))


def test_refresh_on_401_and_invalid_grant(db) -> None:  # type: ignore[no-untyped-def]
    connect_gmail(db)
    db.commit()
    seen = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/token":
            return httpx.Response(200, json={"access_token": "NEW", "expires_in": 3600})
        seen["n"] += 1
        if req.headers["Authorization"] == "Bearer fake-access-token":
            return httpx.Response(401)
        return httpx.Response(200, json={"emailAddress": "me@gmail.com"})

    with gmail.GmailClient(db, transport=httpx.MockTransport(handler)) as c:
        assert c.get_profile()["emailAddress"] == "me@gmail.com"
    assert seen["n"] == 2

    def revoked(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/token":
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(401)

    with gmail.GmailClient(db, transport=httpx.MockTransport(revoked)) as c, pytest.raises(gmail.GmailNotConnected):
        c.get_profile()


def test_gmail_errors_classified(db) -> None:  # type: ignore[no-untyped-def]
    connect_gmail(db)
    db.commit()

    def h429(req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "quota"}})

    with gmail.GmailClient(db, transport=httpx.MockTransport(h429)) as c, pytest.raises(gmail.GmailError) as e:
        c.send_raw("raw")
    assert e.value.status == 429 and not e.value.ambiguous

    def h500(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    with gmail.GmailClient(db, transport=httpx.MockTransport(h500)) as c, pytest.raises(gmail.GmailError) as e:
        c.send_raw("raw")
    assert e.value.ambiguous  # POST may have reached Gmail


def test_disconnect_revokes_and_wipes(db) -> None:  # type: ignore[no-untyped-def]
    connect_gmail(db)
    db.commit()
    calls: list = []
    gmail.disconnect(db, transport=_google(calls))
    row = db.query(GmailSyncState).one()
    assert row.refresh_token_enc == "" and row.email_address == ""
    assert any(r.url.path == "/revoke" for r in calls)


def test_callback_route_rejects_bad_state(auth_client) -> None:  # type: ignore[no-untyped-def]
    r = auth_client.get("/gmail/callback?state=forged&code=abc", follow_redirects=False)
    assert r.status_code == 303
    page = auth_client.get("/settings")
    assert "OAuth state missing" in page.text or "mismatch" in page.text


def test_connect_route_requires_csrf(auth_client) -> None:  # type: ignore[no-untyped-def]
    assert auth_client.post("/gmail/connect", data={}, follow_redirects=False).status_code == 403
    r = auth_client.post("/gmail/connect", data={"csrf_token": auth_client.csrf}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(gmail.AUTH_URL)
