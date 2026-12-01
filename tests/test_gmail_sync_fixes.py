"""Regression tests for the Gmail integration fixes (sync robustness, timestamps, draft-sent detection,
new-thread replies, expired authorization, ambiguous retries). Gmail is mocked."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest

from app.db import utcnow
from app.models import InboundMessage
from app.services import drafts as ds
from app.services import gmail
from app.services.common import get_gmail_state, get_profile
from app.services.gmail import GmailError
from app.services.sync import received_at, sync
from tests.conftest import FakeGmail, connect_gmail, decode_raw, default_template, fixture_json, make_app, make_contact, setup_profile


@pytest.fixture
def sent_app(db):  # type: ignore[no-untyped-def]
    setup_profile(db)
    connect_gmail(db)
    c = make_contact(db, "hr@acme.example.org")
    a = make_app(db, c)
    d = ds.create_draft(db, a, c, default_template(db))
    d.attach_resume, d.resume_choice_required = False, False
    db.commit()
    ds.send_draft(db, d.id, ds.content_hash(d), lambda _db: FakeGmail(db))
    a.sent_at = utcnow() - timedelta(days=2)
    a.gmail_thread_id = "t-100"
    a.original_message_id = d.rfc822_message_id
    db.commit()
    return a


class MissingGmail(FakeGmail):
    """FakeGmail where some message ids were deleted (404) or fail with a server error."""

    def __init__(self, db, missing=(), broken=(), **kw: Any) -> None:  # type: ignore[no-untyped-def]
        super().__init__(db, **kw)
        self.missing, self.broken = set(missing), set(broken)

    def get_message(self, message_id: str, fmt: str = "full") -> dict[str, Any]:
        if message_id in self.missing:
            raise GmailError("Gmail API error (HTTP 404): Not Found", 404)
        if message_id in self.broken:
            raise GmailError("Gmail server error (HTTP 503)", 503, retryable=True)
        return super().get_message(message_id, fmt)


def test_date_header_is_converted_to_utc() -> None:
    assert received_at({}, {"date": "Fri, 28 Nov 2026 09:00:00 +0530"}) == datetime(2026, 11, 28, 3, 30)
    assert received_at({"internalDate": "1764300600000"}, {"date": "garbage"}) == datetime(2025, 11, 28, 3, 30)


def test_deleted_message_does_not_block_the_history_cursor(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    get_gmail_state(db).history_id = "100"
    db.commit()
    reply = fixture_json("gmail_reply.json")
    fake = MissingGmail(db, missing={"gone"}, messages={reply["id"]: reply}, history=(["gone", reply["id"]], "300"))
    rep = sync(db, fake)
    assert rep.skipped_missing == 1 and rep.replies == 1 and not rep.errors
    assert get_gmail_state(db).history_id == "300"


def test_server_error_keeps_cursor_and_records_error(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    get_gmail_state(db).history_id = "100"
    db.commit()
    fake = MissingGmail(db, broken={"m1"}, history=(["m1"], "300"))
    rep = sync(db, fake)
    st = get_gmail_state(db)
    assert st.history_id == "100" and "503" in st.last_sync_error and rep.errors


def test_full_sync_error_is_recorded_not_raised(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    class Broken(FakeGmail):
        def list_message_ids(self, q: str, max_results: int = 100) -> list[str]:
            raise GmailError("Gmail rate limit / quota reached; try again later.", 429)

    rep = sync(db, Broken(db))
    assert rep.mode == "full" and "rate limit" in get_gmail_state(db).last_sync_error and get_gmail_state(db).last_sync_at


def test_reply_in_a_new_thread_from_the_contacted_address(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    get_gmail_state(db).history_id = "100"
    db.commit()
    reply = copy.deepcopy(fixture_json("gmail_reply.json"))
    reply["id"], reply["threadId"] = "m-new", "t-new"
    for h in reply["payload"]["headers"]:
        if h["name"] == "From":
            h["value"] = "HR Team <hr@acme.example.org>"
    rep = sync(db, FakeGmail(db, messages={"m-new": reply}, history=(["m-new"], "200")))
    assert rep.replies == 1
    msg = db.query(InboundMessage).one()
    assert msg.application_id == sent_app.id and "new thread" in msg.classification_reason
    db.refresh(sent_app)
    assert sent_app.replied_at is not None


def test_unrelated_sender_is_ignored(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    get_gmail_state(db).history_id = "100"
    db.commit()
    other = copy.deepcopy(fixture_json("gmail_reply.json"))
    other["id"], other["threadId"] = "m-x", "t-x"
    other["payload"]["headers"][0]["value"] = "news@shop.example.org"
    assert sync(db, FakeGmail(db, messages={"m-x": other}, history=(["m-x"], "200"))).replies == 0


def test_gmail_draft_sent_from_gmail_with_a_new_message_id(db) -> None:  # type: ignore[no-untyped-def]
    p = setup_profile(db, send_mode="draft_only")
    connect_gmail(db)
    c = make_contact(db, "hr@acme.example.org")
    a = make_app(db, c)
    d = ds.create_draft(db, a, c, default_template(db))
    d.attach_resume, d.resume_choice_required = False, False
    db.commit()
    fake = FakeGmail(db)
    ds.send_draft(db, d.id, ds.content_hash(d), lambda _db: fake)
    db.refresh(d)
    assert d.status == "gmail_draft" and p.send_mode == "draft_only"
    sent_msg = {
        "id": "gm-real",
        "threadId": a.gmail_thread_id,
        "labelIds": ["SENT"],
        "internalDate": str(int((utcnow() - timedelta(minutes=5)).timestamp() * 1000)),
        "payload": {
            "headers": [{"name": "Message-ID", "value": "<CAGmailWebUI123@mail.gmail.com>"}, {"name": "From", "value": "me@gmail.com"}]
        },
    }
    rep = sync(db, FakeGmail(db, threads={a.gmail_thread_id: {"messages": [sent_msg]}}))
    db.refresh(d)
    db.refresh(a)
    assert rep.newly_sent == 1 and d.status == "sent" and a.sent_at is not None
    assert a.original_message_id == "<CAGmailWebUI123@mail.gmail.com>"  # follow-ups thread to the real message


def test_expired_refresh_token_is_recorded_and_blocks_sending(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    st = get_gmail_state(db)
    st.access_token_expires_at = utcnow() - timedelta(minutes=1)
    db.commit()

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."})

    with gmail.GmailClient(db, transport=httpx.MockTransport(handler)) as c, pytest.raises(gmail.GmailNotConnected):
        c.get_profile()
    assert gmail.needs_reconnect(db)
    c2 = make_contact(db, "jobs@other.example.org")
    a2 = make_app(db, c2, company="Other")
    d2 = ds.create_draft(db, a2, c2, default_template(db))
    assert any("reconnect" in b for b in ds.check_draft(db, d2).blockers)


def test_ambiguous_retry_without_read_scope_needs_manual_confirmation(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    connect_gmail(db)
    c = make_contact(db)
    a = make_app(db, c)
    d = ds.create_draft(db, a, c, default_template(db))
    d.attach_resume, d.resume_choice_required = False, False
    db.commit()
    with pytest.raises(ds.DraftError):
        ds.send_draft(db, d.id, ds.content_hash(d), lambda _db: FakeGmail(db, fail=GmailError("timeout", ambiguous=True)))
    db.refresh(d)
    assert d.status == "unknown"
    blind = FakeGmail(db, can_read=False)
    with pytest.raises(ds.DraftError, match="Sent folder"):
        ds.send_draft(db, d.id, ds.content_hash(d), lambda _db: blind)
    assert blind.sent == []
    out = ds.send_draft(db, d.id, ds.content_hash(d), lambda _db: blind, confirmed_not_sent=True)
    assert out.status == "sent" and len(blind.sent) == 1


def test_missing_resume_file_blocks_sending(db) -> None:  # type: ignore[no-untyped-def]
    from app.services.resumes import resume_path
    from tests.conftest import store_resume_fixture

    setup_profile(db)
    connect_gmail(db)
    r = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer"])
    c = make_contact(db)
    a = make_app(db, c, title="Python Backend Developer")
    d = ds.create_draft(db, a, c, default_template(db))
    db.commit()
    assert d.resume_id == r.id and ds.check_draft(db, d).ok
    # the disk copy disappears (e.g. redeploy without a volume): the database copy is used and the file restored
    resume_path(r).unlink()
    assert ds.check_draft(db, d).ok
    fake = FakeGmail(db)
    ds.send_draft(db, d.id, ds.content_hash(d), lambda _db: fake)
    import hashlib

    att = list(decode_raw(fake.sent[0]["raw"]).iter_attachments())
    assert hashlib.sha256(att[0].get_content()).hexdigest() == r.sha256 and resume_path(r).is_file()
    # only when both copies are gone is sending blocked, with instructions
    d2 = ds.create_draft(
        db,
        make_app(db, make_contact(db, "x@other.example.org"), title="Python Backend Developer"),
        db.get(type(c), c.id + 1),
        default_template(db),
    )
    resume_path(r).unlink()
    r.file_data = None
    db.commit()
    assert any("Replace PDF" in b for b in ds.check_draft(db, d2).blockers)


def test_emergency_stop_does_not_block_manual_approval(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    get_profile(db).automation_emergency_stop = True
    c = make_contact(db, "x@other.example.org")
    a = make_app(db, c, company="Other")
    d = ds.create_draft(db, a, c, default_template(db))
    d.attach_resume, d.resume_choice_required = False, False
    db.commit()
    assert ds.send_draft(db, d.id, ds.content_hash(d), lambda _db: FakeGmail(db)).status == "sent"
