"""Follow-up limits/exclusions, reply/bounce classification (fixtures) and Gmail sync."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import utcnow
from app.models import EmailDraft, FollowUp, InboundMessage
from app.services import drafts as ds
from app.services.classify import body_text_of, classify, headers_of
from app.services.followups import FollowUpError, create_followup_drafts, eligibility, mark_due, validate_interval
from app.services.gmail import HistoryExpired
from app.services.sync import sync
from tests.conftest import FakeGmail, connect_gmail, default_template, fixture_json, make_app, make_contact, setup_profile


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
    a.sent_at = utcnow() - timedelta(days=5)
    a.gmail_thread_id = "t-100"
    a.original_message_id = "<original-123@gmail.com>"
    d.rfc822_message_id = "<original-123@gmail.com>"
    db.commit()
    return a


@pytest.mark.parametrize("bad", [0, 8, -1, 30])
def test_interval_limits(bad: int) -> None:
    with pytest.raises(FollowUpError):
        validate_interval(bad)
    assert validate_interval(1) == 1 and validate_interval(7) == 7


def test_db_enforces_interval_and_uniqueness(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    db.add(FollowUp(application_id=sent_app.id, interval_days=9, due_on=utcnow().date()))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.add(FollowUp(application_id=sent_app.id, interval_days=3, due_on=utcnow().date()))
    db.commit()
    db.add(FollowUp(application_id=sent_app.id, interval_days=3, due_on=utcnow().date()))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_eligibility_and_exclusions(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    assert eligibility(db, sent_app, 3).eligible
    assert not eligibility(db, sent_app, 7).eligible  # not due yet (5 days)
    sent_app.replied_at = utcnow()
    assert eligibility(db, sent_app, 3).reason == "Reply received"
    sent_app.replied_at = None
    sent_app.bounced_at = utcnow()
    assert eligibility(db, sent_app, 3).reason == "Hard bounce"
    sent_app.bounced_at = None
    sent_app.contact.do_not_contact = True
    assert eligibility(db, sent_app, 3).reason == "Do-not-contact"
    sent_app.contact.do_not_contact = False
    sent_app.contact.invalid = True
    assert eligibility(db, sent_app, 3).reason == "Invalid address"
    sent_app.contact.invalid = False
    sent_app.followup_status = "no_followup"
    assert not eligibility(db, sent_app, 3).eligible


def test_mark_due_never_sends(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    before = db.query(EmailDraft).count()
    assert mark_due(db, 3) == 1
    assert sent_app.email_status == "Follow-up Due" and sent_app.followup_status == "due"
    assert db.query(EmailDraft).count() == before


def test_followup_drafts_threaded_and_not_duplicated(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    created, skipped = create_followup_drafts(db, [sent_app.id], 3)
    assert len(created) == 1 and not skipped
    d = created[0]
    assert d.kind == "followup" and d.in_reply_to == "<original-123@gmail.com>" and d.thread_id == "t-100"
    assert d.subject.startswith("Re: ") and not d.attach_resume
    created2, skipped2 = create_followup_drafts(db, [sent_app.id], 3)
    assert created2 == [] and "already waiting" in skipped2[0]
    # send it, then the same interval is excluded
    d.status = "draft"
    db.commit()
    fake = FakeGmail(db)
    ds.send_draft(db, d.id, ds.content_hash(d), lambda _db: fake)
    assert fake.sent[0]["thread_id"] == "t-100"
    assert db.query(FollowUp).one().status == "sent"
    assert not eligibility(db, sent_app, 3).eligible
    created3, _ = create_followup_drafts(db, [sent_app.id], 5)
    assert created3 == []  # max 1 follow-up per application by default


def test_followup_excluded_after_reply(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    sent_app.replied_at = utcnow()
    db.commit()
    created, skipped = create_followup_drafts(db, [sent_app.id], 3)
    assert created == [] and "Reply received" in skipped[0]


# ---------------------------------------------------------------- classification fixtures


@pytest.mark.parametrize(
    ("fixture", "label"),
    [
        ("gmail_bounce_hard.json", "hard_bounce"),
        ("gmail_bounce_soft.json", "soft_bounce"),
        ("gmail_reply.json", "reply"),
        ("gmail_autoreply.json", "auto_reply"),
        ("gmail_optout.json", "opt_out"),
        ("gmail_own.json", "unrelated"),
    ],
)
def test_classification_fixtures(fixture: str, label: str) -> None:
    msg = fixture_json(fixture)
    result = classify(headers_of(msg), body_text_of(msg), "me@gmail.com")
    assert result.label == label, result.reason


def test_hard_bounce_extracts_failed_recipient() -> None:
    msg = fixture_json("gmail_bounce_hard.json")
    assert classify(headers_of(msg), body_text_of(msg), "me@gmail.com").failed_recipient == "hr@acme.example.org"


# ---------------------------------------------------------------- sync


def test_full_sync_detects_reply(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    reply = fixture_json("gmail_reply.json")
    own = fixture_json("gmail_own.json")
    fake = FakeGmail(db, threads={"t-100": {"messages": [own, reply]}})
    rep = sync(db, fake)
    assert rep.mode == "full" and rep.replies == 1
    db.refresh(sent_app)
    assert sent_app.email_status == "Reply Received" and sent_app.replied_at and sent_app.followup_status == "replied"
    assert db.query(InboundMessage).one().classification == "reply"
    assert fake.state.history_id == "5000"
    # idempotent: second sync doesn't duplicate inbound rows
    sync(db, FakeGmail(db, threads={"t-100": {"messages": [own, reply]}}, history=HistoryExpired("x")))
    assert db.query(InboundMessage).count() == 1


def test_sync_bounce_marks_contact(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    bounce = fixture_json("gmail_bounce_hard.json")
    bounce["threadId"] = "t-other"
    fake = FakeGmail(db, messages={bounce["id"]: bounce})
    rep = sync(db, fake)
    assert rep.bounces == 1
    db.refresh(sent_app)
    assert sent_app.email_status == "Bounce Detected" and sent_app.contact.hard_bounced


def test_incremental_then_expired_cursor_recovers(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    from app.services.common import get_gmail_state

    get_gmail_state(db).history_id = "100"
    db.commit()
    optout = fixture_json("gmail_optout.json")
    fake = FakeGmail(db, messages={optout["id"]: optout}, history=([optout["id"]], "200"))
    rep = sync(db, fake)
    assert rep.mode == "incremental" and rep.opt_outs == 1
    assert get_gmail_state(db).history_id == "200"
    db.refresh(sent_app)
    assert sent_app.contact.do_not_contact
    rep2 = sync(db, FakeGmail(db, history=HistoryExpired("expired")))
    assert rep2.mode == "full" and get_gmail_state(db).history_id == "5000"


def test_sync_without_read_scope(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    rep = sync(db, FakeGmail(db, can_read=False))
    assert rep.errors and "Read-only Gmail scope" in rep.errors[0]


def test_manual_correction(db, sent_app) -> None:  # type: ignore[no-untyped-def]
    from app.services.sync import correct_classification

    auto = fixture_json("gmail_autoreply.json")
    sync(db, FakeGmail(db, threads={"t-100": {"messages": [auto]}}))
    msg = db.query(InboundMessage).one()
    assert msg.classification == "auto_reply"
    correct_classification(db, msg, "reply")
    db.commit()
    db.refresh(sent_app)
    assert msg.manually_corrected and sent_app.replied_at is not None
