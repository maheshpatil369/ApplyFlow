"""Approval-only sending, idempotency, duplicate prevention, attachment correctness, safety blocks."""

from __future__ import annotations

import hashlib
import inspect

import pytest
from sqlalchemy import select

from app.models import EmailDraft, EmailSendEvent
from app.services import drafts as ds
from app.services.gmail import GmailError
from tests.conftest import (
    FakeGmail,
    connect_gmail,
    decode_raw,
    default_template,
    fixture_bytes,
    make_app,
    make_contact,
    setup_profile,
    store_resume_fixture,
)


@pytest.fixture
def ready(db):  # type: ignore[no-untyped-def]
    setup_profile(db)
    connect_gmail(db)
    be = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer", "python developer"])
    fe = store_resume_fixture(db, "resume_frontend.pdf", "Frontend", ["frontend developer"])
    contact = make_contact(db)
    app = make_app(db, contact, title="Python Backend Developer")
    draft = ds.create_draft(db, app, contact, default_template(db))
    db.commit()
    return {"db": db, "draft": draft, "be": be, "fe": fe, "contact": contact, "app": app}


def _send(db, draft, fake, h=None):  # type: ignore[no-untyped-def]
    return ds.send_draft(db, draft.id, h or ds.content_hash(draft), lambda _db: fake)


def test_draft_uses_profile_and_recommended_resume(ready) -> None:  # type: ignore[no-untyped-def]
    d = ready["draft"]
    assert d.status == "draft" and d.to_email == "careers@acme.example.org"
    assert d.resume_id == ready["be"].id
    assert "Python" in d.body_text and "{" not in d.body_text
    assert d.revisions and d.revisions[0].reason == "created"


def test_send_requires_matching_approval_hash(ready) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    fake = FakeGmail(db)
    with pytest.raises(ds.DraftError, match="changed after you reviewed"):
        _send(db, d, fake, h="0" * 64)
    old = ds.content_hash(d)
    ds.update_draft(db, d, d.subject + " (edited)", d.body_text, d.resume_id, True)
    db.commit()
    with pytest.raises(ds.DraftError, match="changed after you reviewed"):
        _send(db, d, fake, h=old)
    assert fake.sent == []


def test_live_send_records_everything_and_attaches_approved_resume(ready) -> None:  # type: ignore[no-untyped-def]
    db, d, be = ready["db"], ready["draft"], ready["be"]
    fake = FakeGmail(db)
    out = _send(db, d, fake)
    assert out.status == "sent" and len(fake.sent) == 1
    db.refresh(d)
    assert d.status == "sent" and d.gmail_message_id == "gm-1" and d.rfc822_message_id.startswith("<")
    ev = db.scalar(select(EmailSendEvent))
    assert ev.status == "accepted" and ev.gmail_thread_id and ev.to_email == d.to_email
    assert ev.attachment_sha256 == be.sha256 and ev.attachment_name == be.attachment_filename
    msg = decode_raw(fake.sent[0]["raw"])
    assert msg["To"] == "careers@acme.example.org" and msg["Message-ID"] == d.rfc822_message_id
    pdf = [p for p in msg.iter_attachments()]
    assert len(pdf) == 1 and hashlib.sha256(pdf[0].get_content()).hexdigest() == be.sha256
    app = d.application
    assert app.email_status == "Sent" and app.gmail_thread_id == ev.gmail_thread_id and app.next_followup_on


def test_manual_resume_override_is_what_gets_attached(ready) -> None:  # type: ignore[no-untyped-def]
    db, d, fe = ready["db"], ready["draft"], ready["fe"]
    ds.update_draft(db, d, d.subject, d.body_text, fe.id, True)
    db.commit()
    fake = FakeGmail(db)
    _send(db, d, fake)
    att = list(decode_raw(fake.sent[0]["raw"]).iter_attachments())
    assert hashlib.sha256(att[0].get_content()).hexdigest() == fe.sha256 != ready["be"].sha256


def test_no_attachment_choice(ready) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    ds.update_draft(db, d, d.subject, d.body_text, None, False)
    db.commit()
    fake = FakeGmail(db)
    _send(db, d, fake)
    assert list(decode_raw(fake.sent[0]["raw"]).iter_attachments()) == []


def test_duplicate_send_prevented(ready) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    fake = FakeGmail(db)
    h = ds.content_hash(d)
    _send(db, d, fake, h)
    with pytest.raises(ds.DraftError):
        _send(db, d, fake, h)
    assert len(fake.sent) == 1


def test_concurrent_claim_only_once(ready) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    d.status = "sending"  # simulates another request that already claimed the draft
    db.commit()
    with pytest.raises(ds.DraftError):
        _send(db, d, FakeGmail(db))


def test_ambiguous_failure_then_retry_reconciles_without_resending(ready) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    failing = FakeGmail(db, fail=GmailError("timeout", retryable=True, ambiguous=True))
    with pytest.raises(ds.DraftError, match="uncertain"):
        _send(db, d, failing)
    db.refresh(d)
    assert d.status == "unknown" and d.attempts == 1 and d.rfc822_message_id
    # Gmail actually accepted it: the retry finds it by Message-ID and does not send again.
    found = FakeGmail(db, sent_ids={d.rfc822_message_id.strip("<>"): "gm-real"})
    out = _send(db, d, found)
    assert out.status == "sent" and found.sent == []
    assert any(q.startswith("rfc822msgid:") for q in found.searches)
    db.refresh(d)
    assert d.status == "sent" and d.gmail_message_id == "gm-real"


def test_non_ambiguous_failure_and_max_attempts(ready) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    bad = FakeGmail(db, fail=GmailError("400 bad", status=400))
    for _ in range(ds.MAX_SEND_ATTEMPTS):
        with pytest.raises(ds.DraftError):
            _send(db, d, bad)
    db.refresh(d)
    assert d.status == "failed" and d.attempts == ds.MAX_SEND_ATTEMPTS
    with pytest.raises(ds.DraftError, match="Maximum send attempts"):
        _send(db, d, FakeGmail(db))


def test_test_mode_sends_only_to_self(ready) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    from app.services.common import get_profile

    get_profile(db).send_mode = "test_self"
    db.commit()
    fake = FakeGmail(db)
    out = _send(db, d, fake)
    assert out.status == "test_sent"
    msg = decode_raw(fake.sent[0]["raw"])
    assert msg["To"] == "me@gmail.com" and msg["Subject"].startswith("[TEST]")
    db.refresh(d)
    assert d.status == "draft" and d.application.email_status != "Sent"


def test_draft_only_mode_creates_gmail_draft(ready) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    from app.services.common import get_profile

    get_profile(db).send_mode = "draft_only"
    db.commit()
    fake = FakeGmail(db)
    out = _send(db, d, fake)
    assert out.status == "gmail_draft" and fake.sent == [] and len(fake.drafts) == 1
    db.refresh(d)
    assert d.status == "gmail_draft" and d.gmail_draft_id == "dr-1"


@pytest.mark.parametrize("flag", ["do_not_contact", "hard_bounced", "invalid"])
def test_suppressed_recipients_blocked(ready, flag) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    setattr(ready["contact"], flag, True)
    db.commit()
    assert not ds.check_draft(db, d).ok
    with pytest.raises(ds.DraftError):
        _send(db, d, FakeGmail(db))


def test_unverified_recipient_blocked_by_default(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    connect_gmail(db)
    c = make_contact(db, "guess@acme.example.org", verified=False)
    a = make_app(db, c)
    d = ds.create_draft(db, a, c, default_template(db))
    d.attach_resume = False
    d.resume_choice_required = False
    db.commit()
    chk = ds.check_draft(db, d)
    assert any("unverified" in b.lower() for b in chk.blockers)


def test_low_confidence_resume_requires_explicit_choice(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    connect_gmail(db)
    store_resume_fixture(db, "resume_backend.pdf", "A", [])
    store_resume_fixture(db, "resume_frontend.pdf", "B", [])
    c = make_contact(db)
    a = make_app(db, c, title="Embedded Firmware Engineer")
    d = ds.create_draft(db, a, c, default_template(db))
    db.commit()
    assert d.resume_choice_required
    assert any("choose a resume" in b.lower() for b in ds.check_draft(db, d).blockers)


def test_daily_cap_and_recontact_cooldown(ready) -> None:  # type: ignore[no-untyped-def]
    db, d, contact = ready["db"], ready["draft"], ready["contact"]
    _send(db, d, FakeGmail(db))
    a2 = make_app(db, contact, title="Another role")
    d2 = ds.create_draft(db, a2, contact, default_template(db))
    db.commit()
    assert any("already emailed" in b for b in ds.check_draft(db, d2).blockers)
    from app.services.common import get_profile

    get_profile(db).daily_send_cap = 1
    c3 = make_contact(db, "jobs@other.example.org")
    a3 = make_app(db, c3)
    d3 = ds.create_draft(db, a3, c3, default_template(db))
    db.commit()
    assert any("Daily sending cap" in b for b in ds.check_draft(db, d3).blockers)


def test_no_background_auto_send() -> None:
    """Background jobs must never call the send path."""
    from app.services import followups, scheduler, sync

    for mod in (scheduler, followups, sync):
        src = inspect.getsource(mod)
        assert "send_draft" not in src and "send_raw" not in src, mod.__name__


def test_scheduler_jobs_do_not_send(ready, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    calls = []
    monkeypatch.setattr(ds, "send_draft", lambda *a, **k: calls.append(1))
    from app.services import scheduler

    scheduler.job_followups()
    scheduler.job_discovery()
    assert calls == []
    db.refresh(d)
    assert d.status == "draft"


def test_send_via_route_requires_confirmation(ready, auth_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    fake = FakeGmail(db)
    monkeypatch.setattr(ds, "default_gmail_factory", lambda _db: fake)
    page = auth_client.get(f"/drafts/{d.id}")
    assert page.status_code == 200 and ds.content_hash(d) in page.text
    r = auth_client.post(
        f"/drafts/{d.id}/send", data={"csrf_token": auth_client.csrf, "content_hash": ds.content_hash(d)}, follow_redirects=False
    )
    assert r.status_code == 303 and fake.sent == []  # no confirmation tick -> nothing sent
    r = auth_client.post(
        f"/drafts/{d.id}/send",
        data={"csrf_token": auth_client.csrf, "content_hash": ds.content_hash(d), "confirm_reviewed": "1"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and len(fake.sent) == 1
    assert db.scalar(select(EmailDraft.status).where(EmailDraft.id == d.id)) == "sent"


def test_attachment_bytes_match_file(ready) -> None:  # type: ignore[no-untyped-def]
    assert ready["be"].sha256 == hashlib.sha256(fixture_bytes("resume_backend.pdf")).hexdigest()


def test_draft_only_mode_requires_compose_scope(ready) -> None:  # type: ignore[no-untyped-def]
    db, d = ready["db"], ready["draft"]
    from app.services.common import get_gmail_state, get_profile
    from app.services.gmail import SCOPE_READONLY, SCOPE_SEND

    get_profile(db).send_mode = "draft_only"
    get_gmail_state(db).scopes = f"{SCOPE_SEND} {SCOPE_READONLY}"
    db.commit()
    assert any("gmail.compose" in b for b in ds.check_draft(db, d).blockers)
