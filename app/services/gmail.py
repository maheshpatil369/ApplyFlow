"""Gmail API (REST) client and OAuth 2.0 authorization-code flow with PKCE.

Scopes (minimum practical, each optional part can be switched off):
* ``gmail.send`` (sensitive) — always requested; sends only the messages the user approved.
* ``gmail.readonly`` (restricted) — when GMAIL_SYNC_ENABLED=true: read threads of sent emails and
  bounce notices to detect replies/bounces, and to check Sent before any retry (duplicate protection).
* ``gmail.compose`` (restricted) — when GMAIL_DRAFTS_ENABLED=true: create drafts for "draft only" mode.

Tokens are stored encrypted (Fernet) and never logged.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import time
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import utcnow
from app.models import GmailSyncState
from app.security import decrypt, encrypt
from app.services.common import get_gmail_state

log = logging.getLogger("applyflow.gmail")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - URL, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
SCOPE_SEND = "https://www.googleapis.com/auth/gmail.send"
SCOPE_COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
SCOPE_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
STATE_TTL_SECONDS = 600


class GmailError(Exception):
    def __init__(self, message: str, status: int | None = None, retryable: bool = False, ambiguous: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.ambiguous = ambiguous  # the request may have reached Gmail (timeout / 5xx)


class GmailNotConnected(GmailError):
    pass


class HistoryExpired(GmailError):
    pass


def required_scopes() -> list[str]:
    settings = get_settings()
    scopes = [SCOPE_SEND]
    if settings.gmail_sync_enabled:
        scopes.append(SCOPE_READONLY)
    if settings.gmail_drafts_enabled:
        scopes.append(SCOPE_COMPOSE)
    return scopes


# ---------------------------------------------------------------- OAuth


def new_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def start_authorization(session: dict[str, Any]) -> str:
    settings = get_settings()
    if not settings.gmail_configured:
        raise GmailError("Google OAuth client is not configured (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET).")
    state = secrets.token_urlsafe(32)
    verifier, challenge = new_pkce_pair()
    session["oauth_state"] = {"state": state, "verifier": verifier, "ts": int(time.time())}
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.oauth_redirect_uri,
        "response_type": "code",
        "scope": " ".join(required_scopes()),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return AUTH_URL + "?" + urlencode(params)


def validate_state(session: dict[str, Any], returned_state: str | None) -> str:
    """Single-use, time-limited, constant-time state check. Returns the PKCE verifier."""
    saved = session.pop("oauth_state", None)
    if not saved or not returned_state:
        raise GmailError("OAuth state missing — start the connection again.")
    if not secrets.compare_digest(str(saved.get("state", "")), returned_state):
        raise GmailError("OAuth state mismatch — possible CSRF; connection aborted.")
    if int(time.time()) - int(saved.get("ts", 0)) > STATE_TTL_SECONDS:
        raise GmailError("OAuth state expired — start the connection again.")
    return str(saved["verifier"])


def exchange_code(db: Session, code: str, verifier: str, transport: httpx.BaseTransport | None = None) -> GmailSyncState:
    settings = get_settings()
    with httpx.Client(timeout=20, transport=transport) as client:
        resp = client.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.oauth_redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
        )
    if resp.status_code != 200:
        raise GmailError(f"Token exchange failed (HTTP {resp.status_code}): {_safe_error(resp)}", resp.status_code)
    data = resp.json()
    granted = set(str(data.get("scope", "")).split())
    if not granted & {SCOPE_SEND, SCOPE_COMPOSE}:
        raise GmailError("Gmail send permission was not granted; ApplyFlow cannot send without it.")
    state = get_gmail_state(db)
    if data.get("refresh_token"):
        state.refresh_token_enc = encrypt(data["refresh_token"])
    elif not state.refresh_token_enc:
        raise GmailError("Google did not return a refresh token. Remove ApplyFlow's access in your Google account and reconnect.")
    state.access_token_enc = encrypt(data.get("access_token", ""))
    state.access_token_expires_at = utcnow() + timedelta(seconds=int(data.get("expires_in", 3600)) - 60)
    state.scopes = " ".join(sorted(granted))
    state.connected_at = utcnow()
    state.history_id = ""
    state.auth_error = ""
    state.auth_error_at = None
    db.flush()
    client_api = GmailClient(db, transport=transport)
    profile = client_api.get_profile()
    state.email_address = str(profile.get("emailAddress", "")).lower()
    db.commit()
    return state


def disconnect(db: Session, transport: httpx.BaseTransport | None = None) -> None:
    state = get_gmail_state(db)
    token = ""
    try:
        token = decrypt(state.refresh_token_enc) if state.refresh_token_enc else ""
    except Exception:  # undecryptable token: still wipe it
        token = ""
    if token:
        try:
            with httpx.Client(timeout=10, transport=transport) as client:
                client.post(REVOKE_URL, data={"token": token})
        except httpx.HTTPError:
            log.warning("Token revoke request failed; local tokens are deleted anyway")
    state.refresh_token_enc = ""
    state.access_token_enc = ""
    state.access_token_expires_at = None
    state.scopes = ""
    state.email_address = ""
    state.connected_at = None
    state.history_id = ""
    state.auth_error = ""
    state.auth_error_at = None
    db.commit()


def is_connected(db: Session) -> bool:
    return bool(get_gmail_state(db).refresh_token_enc)


def needs_reconnect(db: Session) -> bool:
    """True when Google rejected the stored refresh token (expired / revoked authorization)."""
    st = get_gmail_state(db)
    return bool(st.refresh_token_enc and st.auth_error)


def record_auth_error(db: Session, message: str) -> None:
    """Persist an authorization failure so the UI shows "reconnect" and campaign automation pauses."""
    st = get_gmail_state(db)
    st.auth_error = message[:500]
    st.auth_error_at = utcnow()
    try:
        from app.services.campaigns import pause_all_for_gmail_auth

        pause_all_for_gmail_auth(db, message)
    except Exception:  # never let bookkeeping hide the original authorization error
        log.exception("could not pause campaigns after a Gmail authorization error")
    db.commit()


def _safe_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200]
    err = body.get("error")
    if isinstance(err, dict):
        return str(err.get("message", ""))[:300]
    return str(body.get("error_description") or err or "")[:300]


# ---------------------------------------------------------------- API client


class GmailClient:
    def __init__(self, db: Session, transport: httpx.BaseTransport | None = None) -> None:
        self.db = db
        self.state = get_gmail_state(db)
        if not self.state.refresh_token_enc:
            raise GmailNotConnected("Gmail is not connected.")
        self.http = httpx.Client(timeout=30, transport=transport)

    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> GmailClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def scopes(self) -> set[str]:
        return set(self.state.scopes.split())

    def can_read(self) -> bool:
        return SCOPE_READONLY in self.scopes

    def can_draft(self) -> bool:
        return SCOPE_COMPOSE in self.scopes

    def _access_token(self, force_refresh: bool = False) -> str:
        st = self.state
        if not force_refresh and st.access_token_enc and st.access_token_expires_at and st.access_token_expires_at > utcnow():
            return decrypt(st.access_token_enc)
        settings = get_settings()
        resp = self.http.post(
            TOKEN_URL,
            data={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "refresh_token": decrypt(st.refresh_token_enc),
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code != 200:
            detail = _safe_error(resp)
            if resp.status_code in (400, 401) and "invalid_grant" in resp.text:
                message = "Gmail authorization expired or was revoked — reconnect Gmail in Settings."
                record_auth_error(self.db, message)
                raise GmailNotConnected(message, resp.status_code)
            raise GmailError(
                f"Token refresh failed (HTTP {resp.status_code}): {detail}", resp.status_code, retryable=resp.status_code >= 500
            )
        data = resp.json()
        st.access_token_enc = encrypt(data["access_token"])
        st.access_token_expires_at = utcnow() + timedelta(seconds=int(data.get("expires_in", 3600)) - 60)
        st.auth_error = ""
        st.auth_error_at = None
        # Only the token columns are pending here: callers commit their own work before calling the API.
        self.db.commit()
        return str(data["access_token"])

    def _request(self, method: str, path: str, *, json: Any = None, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = API + path
        for attempt in (1, 2):
            token = self._access_token(force_refresh=attempt == 2)
            try:
                resp = self.http.request(method, url, json=json, params=params, headers={"Authorization": f"Bearer {token}"})
            except httpx.TimeoutException as exc:
                raise GmailError("Gmail API timed out", retryable=True, ambiguous=method == "POST") from exc
            except httpx.HTTPError as exc:
                raise GmailError(
                    f"Network error talking to Gmail ({exc.__class__.__name__})", retryable=True, ambiguous=method == "POST"
                ) from exc
            if resp.status_code == 401 and attempt == 1:
                continue
            if resp.status_code == 404 and path.startswith("/history"):
                raise HistoryExpired("Gmail history cursor expired", 404)
            if resp.status_code == 429:
                raise GmailError("Gmail rate limit / quota reached; try again later.", 429, retryable=True)
            if resp.status_code >= 500:
                raise GmailError(
                    f"Gmail server error (HTTP {resp.status_code})", resp.status_code, retryable=True, ambiguous=method == "POST"
                )
            if resp.status_code == 403 and "insufficient" in resp.text.lower():
                raise GmailError(
                    "Gmail permission missing for this action (insufficient scope) — reconnect Gmail and grant the requested access.",
                    403,
                )
            if resp.status_code >= 400:
                raise GmailError(f"Gmail API error (HTTP {resp.status_code}): {_safe_error(resp)}", resp.status_code)
            return resp.json() if resp.content else {}
        raise GmailNotConnected("Gmail rejected the access token — reconnect Gmail.", 401)

    # --- endpoints
    def get_profile(self) -> dict[str, Any]:
        return self._request("GET", "/profile")

    def send_raw(self, raw: str, thread_id: str = "") -> dict[str, Any]:
        body: dict[str, Any] = {"raw": raw}
        if thread_id:
            body["threadId"] = thread_id
        return self._request("POST", "/messages/send", json=body)

    def create_draft(self, raw: str, thread_id: str = "") -> dict[str, Any]:
        message: dict[str, Any] = {"raw": raw}
        if thread_id:
            message["threadId"] = thread_id
        return self._request("POST", "/drafts", json={"message": message})

    def list_message_ids(self, q: str, max_results: int = 100) -> list[str]:
        ids: list[str] = []
        page = None
        while len(ids) < max_results:
            params: dict[str, Any] = {"q": q, "maxResults": min(100, max_results - len(ids))}
            if page:
                params["pageToken"] = page
            data = self._request("GET", "/messages", params=params)
            ids.extend(m["id"] for m in data.get("messages", []))
            page = data.get("nextPageToken")
            if not page:
                break
        return ids

    def get_message(self, message_id: str, fmt: str = "full") -> dict[str, Any]:
        params: dict[str, Any] = {"format": fmt}
        if fmt == "metadata":
            params["metadataHeaders"] = [
                "From",
                "To",
                "Subject",
                "Date",
                "Message-ID",
                "In-Reply-To",
                "Auto-Submitted",
                "X-Autoreply",
                "Precedence",
            ]
        return self._request("GET", f"/messages/{message_id}", params=params)

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/threads/{thread_id}",
            params={
                "format": "metadata",
                "metadataHeaders": ["From", "To", "Subject", "Date", "Message-ID", "Auto-Submitted", "X-Autoreply", "Precedence"],
            },
        )

    def list_history(self, start_history_id: str) -> tuple[list[str], str]:
        """Return (added message ids, latest history id). Raises HistoryExpired if the cursor is too old."""
        added: list[str] = []
        page = None
        latest = start_history_id
        for _ in range(20):
            params: dict[str, Any] = {"startHistoryId": start_history_id, "historyTypes": "messageAdded", "maxResults": 500}
            if page:
                params["pageToken"] = page
            data = self._request("GET", "/history", params=params)
            for h in data.get("history", []):
                for ma in h.get("messagesAdded", []):
                    mid = ma.get("message", {}).get("id")
                    if mid and mid not in added:
                        added.append(mid)
            latest = str(data.get("historyId", latest))
            page = data.get("nextPageToken")
            if not page:
                break
        return added, latest
