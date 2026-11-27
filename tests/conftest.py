"""Shared test fixtures. Every test gets a fresh SQLite database; nothing touches the network."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

_TMP = tempfile.mkdtemp(prefix="applyflow-tests-")
os.environ.update(
    {
        "APPLYFLOW_ENV": "test",
        "APPLYFLOW_DATA_DIR": _TMP,
        "SCHEDULER_ENABLED": "false",
        "AUTO_MIGRATE": "false",
        "APPLYFLOW_SECRET_KEY": "test-secret-key-that-is-long-enough-1234567890",
        "GOOGLE_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
        "GOOGLE_CLIENT_SECRET": "test-client-secret",
        "APPLYFLOW_BASE_URL": "http://testserver",
    }
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db import Base, SessionLocal, reset_engine, utcnow  # noqa: E402
from app.models import Application, Contact, EmailTemplate, User  # noqa: E402
from app.security import encrypt, hash_password, rate_limiter  # noqa: E402
from app.services.common import get_gmail_state, get_profile  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
PASSWORD = "correct horse battery staple"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_json(name: str) -> Any:
    return json.loads(fixture_text(name))


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture(autouse=True)
def fresh_db(tmp_path: Path) -> Iterator[None]:
    engine = reset_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(engine)
    rate_limiter.reset()
    yield
    engine.dispose()


@pytest.fixture
def db() -> Iterator[Session]:
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def client() -> Iterator[TestClient]:
    from app.main import app

    with TestClient(app, base_url="http://testserver") as c:
        yield c


def csrf_of(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m, "csrf token not found in page"
    return m.group(1)


@pytest.fixture
def auth_client(client: TestClient) -> TestClient:
    with SessionLocal() as s:
        s.add(User(username="owner", password_hash=hash_password(PASSWORD)))
        get_profile(s)
        s.commit()
    page = client.get("/login")
    r = client.post("/login", data={"csrf_token": csrf_of(page.text), "username": "owner", "password": PASSWORD}, follow_redirects=False)
    assert r.status_code == 303, r.text
    client.csrf = csrf_of(client.get("/settings").text)  # type: ignore[attr-defined]
    return client


# ---------------------------------------------------------------- domain helpers


def setup_profile(db: Session, **kw: Any) -> Any:
    p = get_profile(db)
    p.full_name = kw.get("full_name", "Test User")
    p.skills = kw.get("skills", ["Python", "Django", "SQL", "Git"])
    p.send_mode = kw.get("send_mode", "live")
    p.daily_send_cap = kw.get("daily_send_cap", 10)
    p.preferred_locations = kw.get("preferred_locations", [])
    db.flush()
    return p


def connect_gmail(db: Session, email: str = "me@gmail.com", scopes: str = "") -> None:
    from app.services.gmail import SCOPE_COMPOSE, SCOPE_READONLY, SCOPE_SEND

    st = get_gmail_state(db)
    st.email_address = email
    st.refresh_token_enc = encrypt("fake-refresh-token")
    st.access_token_enc = encrypt("fake-access-token")
    st.access_token_expires_at = utcnow() + timedelta(hours=1)
    st.scopes = scopes or f"{SCOPE_SEND} {SCOPE_COMPOSE} {SCOPE_READONLY}"
    db.flush()


def store_resume_fixture(db: Session, name: str, label: str, tags: list[str]) -> Any:
    from app.services.resumes import store_resume

    return store_resume(db, fixture_bytes(name), name, label, tags)


def make_contact(db: Session, email: str = "careers@acme.example.org", verified: bool = True, **kw: Any) -> Contact:
    c = Contact(
        email=email,
        name=kw.get("name", "Priya Sharma"),
        company=kw.get("company", "Acme"),
        verified=verified,
        source_url="https://acme.example.org/careers" if verified else "",
        source_type="manual",
    )
    db.add(c)
    db.flush()
    return c


def make_app(db: Session, contact: Contact | None = None, title: str = "Python Developer", company: str = "Acme") -> Application:
    a = Application(company=company, job_title=title, contact_id=contact.id if contact else None)
    db.add(a)
    db.flush()
    return a


def default_template(db: Session, kind: str = "application") -> EmailTemplate:
    from app.services.drafts import default_template as dt

    t = dt(db, kind)
    assert t is not None
    return t


class FakeGmail:
    """In-memory stand-in for GmailClient. Records every call."""

    def __init__(
        self,
        db: Session,
        *,
        fail: Exception | None = None,
        sent_ids: dict[str, str] | None = None,
        threads: dict[str, dict[str, Any]] | None = None,
        messages: dict[str, dict[str, Any]] | None = None,
        history: tuple[list[str], str] | Exception | None = None,
        can_read: bool = True,
    ) -> None:
        self.db = db
        self.state = get_gmail_state(db)
        self.fail = fail
        self.sent: list[dict[str, Any]] = []
        self.drafts: list[dict[str, Any]] = []
        self.searches: list[str] = []
        self.sent_ids = sent_ids or {}
        self.threads = threads or {}
        self.messages = messages or {}
        self.history = history
        self._can_read = can_read

    def __enter__(self) -> FakeGmail:
        return self

    def __exit__(self, *exc: object) -> None:
        pass

    def close(self) -> None:
        pass

    def can_read(self) -> bool:
        return self._can_read

    def send_raw(self, raw: str, thread_id: str = "") -> dict[str, Any]:
        if self.fail:
            raise self.fail
        n = len(self.sent) + 1
        self.sent.append({"raw": raw, "thread_id": thread_id})
        return {"id": f"gm-{n}", "threadId": thread_id or f"th-{n}", "labelIds": ["SENT"]}

    def create_draft(self, raw: str, thread_id: str = "") -> dict[str, Any]:
        n = len(self.drafts) + 1
        self.drafts.append({"raw": raw, "thread_id": thread_id})
        return {"id": f"dr-{n}", "message": {"id": f"dm-{n}", "threadId": thread_id or f"dth-{n}"}}

    def list_message_ids(self, q: str, max_results: int = 100) -> list[str]:
        self.searches.append(q)
        if q.startswith("rfc822msgid:"):
            mid = q.split()[0].split(":", 1)[1]
            return [self.sent_ids[mid]] if mid in self.sent_ids else []
        return [m for m, v in self.messages.items() if "mailer-daemon" in json.dumps(v).lower()]

    def get_message(self, message_id: str, fmt: str = "full") -> dict[str, Any]:
        if message_id in self.messages:
            return self.messages[message_id]
        return {"id": message_id, "threadId": "th-x", "labelIds": ["SENT"], "payload": {"headers": []}}

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        return self.threads.get(thread_id, {"messages": []})

    def list_history(self, start: str) -> tuple[list[str], str]:
        if isinstance(self.history, Exception):
            raise self.history
        return self.history or ([], start)

    def get_profile(self) -> dict[str, Any]:
        return {"emailAddress": self.state.email_address, "historyId": "5000"}


def decode_raw(raw: str):  # type: ignore[no-untyped-def]
    import base64
    import email
    from email import policy

    data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    return email.message_from_bytes(data, policy=policy.default)
