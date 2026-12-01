"""HR outreach + campaign automation: input handling, per-position emails/resumes, approval binding, scheduler,
duplicate prevention and every automatic stopping condition. Gmail is always faked; nothing touches the network."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select

from app.db import utcnow
from app.models import Application, CampaignTarget, Contact, EmailDraft, EmailSendEvent, OutreachCampaign
from app.services import campaigns as cs
from app.services import drafts as ds
from app.services.common import get_gmail_state, get_profile
from app.services.gmail import GmailError
from app.services.outreach import OutreachInput, ScheduleInput, build_campaign, parse_emails, parse_positions, preflight
from tests.conftest import FakeGmail, connect_gmail, decode_raw, setup_profile, store_resume_fixture


@pytest.fixture
def env(db):  # type: ignore[no-untyped-def]
    p = setup_profile(db, skills=["Python", "Django", "React", "Git"])
    p.education = "B.Tech Computer Science"
    p.graduation_year = 2025
    p.phone = "+91 90000 00000"
    p.github_url = "https://github.com/example"
    connect_gmail(db)
    be = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer", "python developer"])
    fe = store_resume_fixture(db, "resume_frontend.pdf", "Frontend", ["frontend developer"])
    db.commit()
    return {"db": db, "be": be, "fe": fe}


def _input(**kw: Any) -> OutreachInput:
    base: dict[str, Any] = {
        "company_name": "ABC Technologies",
        "domain": "",
        "emails_text": "hr@abctech.example.org",
        "positions": ["Backend Developer", "Frontend Developer", "Python Developer"],
        "provenance_note": "Listed on their careers page",
        "provenance_confirmed": True,
        "schedule": ScheduleInput(schedule_kind="interval", interval_days=2, max_attempts=3, max_per_day=10),
    }
    base.update(kw)
    return OutreachInput(**base)


def _activate(db, c: OutreachCampaign) -> None:  # type: ignore[no-untyped-def]
    profile = get_profile(db)
    profile.automation_opt_in = True
    cs.approve(db, c, cs.approval_hash(c), "owner")
    cs.activate(db, c, "owner")
    c.start_at = utcnow() - timedelta(minutes=1)
    for t in c.targets:
        cs._set_next(t)
    db.commit()


def _tick(db, fake: FakeGmail, now=None):  # type: ignore[no-untyped-def]
    return cs.process_due(db, gmail_factory=lambda _db: fake, now=now)


# ---------------------------------------------------------------- input handling


def test_parse_emails_validates_and_dedupes() -> None:
    out = parse_emails("HR@abc.example.org, talent@abc.example.org;\nhr@abc.example.org not-an-email")
    assert out.valid == ["hr@abc.example.org", "talent@abc.example.org"]
    assert out.duplicates == ["hr@abc.example.org"]
    assert out.invalid == ["not-an-email"]


def test_parse_positions_removes_duplicates_case_insensitively() -> None:
    kept, dupes = parse_positions(["Backend Developer", "backend developer", " ", "Full Stack Developer"])
    assert kept == ["Backend Developer", "Full Stack Developer"] and dupes == ["backend developer"]


def test_preflight_requires_provenance_and_blocks_suppressed(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    pf = preflight(db, _input(provenance_confirmed=False))
    assert not pf.ok and any("Confirm where you got" in e for e in pf.errors)
    db.add(Contact(email="hr@abctech.example.org", do_not_contact=True, dnc_reason="asked"))
    db.commit()
    pf = preflight(db, _input())
    assert any("do-not-contact" in e for e in pf.errors)


def test_preflight_rejects_bad_input(env) -> None:  # type: ignore[no-untyped-def]
    pf = preflight(env["db"], _input(emails_text="nope", positions=[], domain="192.168.1.1"))
    joined = " ".join(pf.errors)
    assert "Not valid email" in joined and "position" in joined and "IP address" in joined


# ---------------------------------------------------------------- campaign building


def test_three_positions_get_three_personalised_emails_with_the_right_resumes(env) -> None:  # type: ignore[no-untyped-def]
    db, be, fe = env["db"], env["be"], env["fe"]
    c, pf = build_campaign(db, _input())
    assert c is not None and pf.ok
    assert len(c.positions) == 3 and len(c.targets) == 3
    initials = {t.position.title: next(d for d in t.drafts if d.sequence == 1) for t in c.targets}
    assert len({d.subject for d in initials.values()}) == 3
    assert len({d.body_text for d in initials.values()}) == 3
    assert initials["Backend Developer"].resume_id == be.id
    assert initials["Frontend Developer"].resume_id == fe.id
    assert initials["Python Developer"].resume_id == be.id
    back = initials["Backend Developer"].body_text
    assert "Backend Developer" in back and "ABC Technologies" in back and "{" not in back
    assert "Job Tracker API" in back or "Inventory System" in back  # project line taken verbatim from the resume
    assert "Backend Intern" in back  # internship line from the resume
    assert "B.Tech Computer Science" in back and "+91 90000 00000" in back
    front = initials["Frontend Developer"].body_text
    assert "Backend Intern" not in front  # the frontend resume has no internship: nothing is invented
    for t in c.targets:
        assert [d.sequence for d in t.drafts] == [1, 2, 3]
        assert all(d.kind == "followup" and not d.attach_resume for d in t.drafts[1:])
        assert t.drafts[1].subject == "Re: " + t.drafts[0].subject
    contact = db.scalar(select(Contact))
    assert contact.verified and contact.verified_note.startswith("Provided by you") and contact.company_id == c.company_id
    assert db.scalar(select(func.count(Application.id))) == 3


def test_multiple_recipients_create_a_thread_per_pair(env) -> None:  # type: ignore[no-untyped-def]
    c, _ = build_campaign(
        env["db"], _input(emails_text="a@abc.example.org, b@abc.example.org", positions=["Backend Developer", "Frontend Developer"])
    )
    assert c is not None and len(c.targets) == 4
    assert {(t.position.title, t.contact.email) for t in c.targets} == {
        ("Backend Developer", "a@abc.example.org"),
        ("Backend Developer", "b@abc.example.org"),
        ("Frontend Developer", "a@abc.example.org"),
        ("Frontend Developer", "b@abc.example.org"),
    }


def test_duplicate_campaign_needs_explicit_confirmation(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    build_campaign(db, _input(positions=["Backend Developer"]))
    c2, pf = build_campaign(db, _input(positions=["Backend Developer"]))
    assert c2 is None and pf.duplicate_campaigns and any("Create anyway" in e for e in pf.errors)
    c3, _ = build_campaign(db, _input(positions=["Backend Developer"], allow_duplicates=True))
    assert c3 is not None


def test_one_time_schedule_has_no_followups(env) -> None:  # type: ignore[no-untyped-def]
    c, _ = build_campaign(env["db"], _input(schedule=ScheduleInput(schedule_kind="once", max_attempts=5)))
    assert c is not None and c.max_attempts == 1
    assert all(len(t.drafts) == 1 for t in c.targets)


# ---------------------------------------------------------------- approval binding


def test_approval_is_bound_to_content_and_edits_pause_automation(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    with pytest.raises(cs.CampaignError, match="changed after"):
        cs.approve(db, c, "0" * 64, "owner")
    _activate(db, c)
    assert cs.approval_current(c) and c.status == "active"
    d = c.targets[0].drafts[0]
    ds.update_draft(db, d, d.subject + " (edited)", d.body_text, d.resume_id, True)
    db.commit()
    assert not cs.approval_current(c) and c.status == "paused" and d.approved_content_hash == ""
    fake = FakeGmail(db)
    _tick(db, fake)
    assert fake.sent == []


def test_activation_requires_global_opt_in_and_no_emergency_stop(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    cs.approve(db, c, cs.approval_hash(c), "owner")
    with pytest.raises(cs.CampaignError, match="Turn on campaign automation"):
        cs.activate(db, c, "owner")
    p = get_profile(db)
    p.automation_opt_in, p.automation_emergency_stop = True, True
    with pytest.raises(cs.CampaignError, match="emergency stop"):
        cs.activate(db, c, "owner")


def test_low_confidence_resume_blocks_approval(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Embedded Firmware Engineer"]))
    assert c.positions[0].resume_choice_required
    issues = cs.approval_issues(db, c)
    assert any("choose the resume" in b for b in issues.blockers)
    from app.services.outreach import set_position_resume

    set_position_resume(db, c.positions[0], env["be"].id)
    db.commit()
    assert not cs.approval_issues(db, c).blockers


# ---------------------------------------------------------------- scheduler


def test_scheduler_sends_due_initials_with_correct_attachments_once(env) -> None:  # type: ignore[no-untyped-def]
    db, be, fe = env["db"], env["be"], env["fe"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer", "Frontend Developer"]))
    _activate(db, c)
    fake = FakeGmail(db)
    rep = _tick(db, fake)
    assert rep.sent == 2 and len(fake.sent) == 2
    import hashlib

    by_subject = {decode_raw(s["raw"])["Subject"]: decode_raw(s["raw"]) for s in fake.sent}
    for t in c.targets:
        msg = by_subject[t.drafts[0].subject]
        att = list(msg.iter_attachments())
        expected = be if t.position.title == "Backend Developer" else fe
        assert len(att) == 1 and hashlib.sha256(att[0].get_content()).hexdigest() == expected.sha256
    # second tick: nothing is due (follow-ups are two days away) -> no duplicates
    assert _tick(db, fake).sent == 0 and len(fake.sent) == 2
    assert all(t.next_send_at and t.next_send_at > utcnow() + timedelta(days=1) for t in c.targets)


def test_followup_after_interval_threads_correctly(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    _activate(db, c)
    fake = FakeGmail(db)
    _tick(db, fake)
    t = c.targets[0]
    first = t.drafts[0]
    first.sent_at = utcnow() - timedelta(days=2, minutes=5)
    db.commit()
    assert _tick(db, fake).sent == 1
    fu = decode_raw(fake.sent[-1]["raw"])
    assert fu["Subject"].startswith("Re: ") and fu["In-Reply-To"] == first.rfc822_message_id
    assert fake.sent[-1]["thread_id"] == t.application.gmail_thread_id
    db.refresh(t)
    assert t.emails_sent == 2 and t.drafts[1].status == "sent"


def test_max_attempts_completes_the_thread(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(
        db, _input(positions=["Backend Developer"], schedule=ScheduleInput(interval_days=1, max_attempts=2, max_per_day=10))
    )
    _activate(db, c)
    fake = FakeGmail(db)
    _tick(db, fake)
    c.targets[0].drafts[0].sent_at = utcnow() - timedelta(days=1, minutes=1)
    db.commit()
    _tick(db, fake)
    _tick(db, fake)
    db.refresh(c)
    assert len(fake.sent) == 2 and c.targets[0].status == "completed" and c.status == "completed"


def test_campaign_daily_limit_defers_the_rest(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(schedule=ScheduleInput(interval_days=2, max_attempts=2, max_per_day=2)))
    _activate(db, c)
    fake = FakeGmail(db)
    rep = _tick(db, fake)
    assert rep.sent == 2 and rep.deferred == 1 and "per day" in c.last_run_note


def test_global_daily_cap_is_respected(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    get_profile(db).daily_send_cap = 1
    c, _ = build_campaign(db, _input(positions=["Backend Developer", "Frontend Developer"]))
    _activate(db, c)
    fake = FakeGmail(db)
    rep = _tick(db, fake)
    assert rep.sent == 1 and len(fake.sent) == 1
    waiting = [t for t in c.targets if t.drafts[0].status == "draft"][0]
    assert waiting.retry_after and waiting.retry_after > utcnow()


@pytest.mark.parametrize("mode", ["draft_only", "test_self"])
def test_automation_waits_unless_live(env, mode) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    _activate(db, c)
    get_profile(db).send_mode = mode
    db.commit()
    fake = FakeGmail(db)
    _tick(db, fake)
    assert fake.sent == [] and fake.drafts == [] and "Live" in c.last_run_note


def test_emergency_stop_halts_everything(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    _activate(db, c)
    get_profile(db).automation_emergency_stop = True
    db.commit()
    fake = FakeGmail(db)
    _tick(db, fake)
    assert fake.sent == [] and "Emergency stop" in c.last_run_note
    with pytest.raises(ds.DraftError):
        d = c.targets[0].drafts[0]
        ds.send_draft(db, d.id, d.approved_content_hash, lambda _db: fake, automation=True)


def test_reply_stops_that_thread_and_pauses_same_recipient_only(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer", "Frontend Developer"]))
    other, _ = build_campaign(db, _input(company_name="XYZ Corp", emails_text="jobs@xyz.example.org", positions=["Backend Developer"]))
    _activate(db, c)
    _activate(db, other)
    fake = FakeGmail(db)
    _tick(db, fake)
    replied = next(t for t in c.targets if t.position.title == "Backend Developer")
    from app.services.sync import apply_label_effects

    apply_label_effects(db, replied.application, "reply")
    db.commit()
    sibling = next(t for t in c.targets if t.position.title == "Frontend Developer")
    assert replied.status == "stopped" and "replied" in replied.stop_reason
    assert all(d.status in ("sent", "cancelled") for d in replied.drafts)
    assert sibling.status == "paused"
    assert other.targets[0].status in ("pending", "active")  # unrelated campaign untouched
    assert c.company.status == "Replied"


def test_hard_bounce_and_opt_out_stop_all_threads_to_that_address(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer", "Frontend Developer"]))
    _activate(db, c)
    fake = FakeGmail(db)
    _tick(db, fake)
    from app.services.sync import apply_label_effects

    apply_label_effects(db, c.targets[0].application, "hard_bounce")
    db.commit()
    assert all(t.status == "stopped" for t in c.targets)
    assert db.scalar(select(Contact)).hard_bounced


def test_dnc_and_invalid_contacts_stop_before_sending(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    _activate(db, c)
    db.scalar(select(Contact)).do_not_contact = True
    db.commit()
    fake = FakeGmail(db)
    rep = _tick(db, fake)
    assert fake.sent == [] and rep.stopped == 1 and c.targets[0].status == "stopped"


def test_gmail_auth_expiry_pauses_active_campaigns(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    _activate(db, c)
    from app.services.gmail import record_auth_error

    record_auth_error(db, "Gmail authorization expired")
    db.refresh(c)
    assert c.status == "paused" and "authorization" in c.paused_reason
    assert get_gmail_state(db).auth_error
    with pytest.raises(cs.CampaignError, match="Reconnect"):
        cs.resume(db, c)


def test_failed_send_retries_later_and_stops_after_three_rejections(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    _activate(db, c)
    fake = FakeGmail(db, fail=GmailError("Gmail API error (HTTP 400): bad", 400))
    t = c.targets[0]
    now = utcnow()
    for i in range(3):
        _tick(db, fake, now=now + timedelta(hours=2 * i))
        t.retry_after = None
        db.commit()
    db.refresh(t)
    assert t.status == "stopped" and "3 times" in t.stop_reason
    assert db.scalar(select(func.count(EmailSendEvent.id)).where(EmailSendEvent.status == "failed")) == 3


def test_ambiguous_send_is_reconciled_not_duplicated(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    _activate(db, c)
    t = c.targets[0]
    _tick(db, FakeGmail(db, fail=GmailError("Gmail API timed out", retryable=True, ambiguous=True)))
    d = t.drafts[0]
    assert d.status == "unknown"
    t.retry_after = None
    db.commit()
    fake = FakeGmail(db, sent_ids={d.rfc822_message_id.strip("<>"): "gm-already"})
    _tick(db, fake)
    db.refresh(d)
    assert d.status == "sent" and d.gmail_message_id == "gm-already" and fake.sent == []


def test_recipient_cooldown_does_not_block_positions_of_the_same_campaign(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(
        db,
        _input(
            positions=["Backend Developer", "Frontend Developer"],
            schedule=ScheduleInput(max_attempts=1, schedule_kind="once", max_per_day=10),
        ),
    )
    _activate(db, c)
    fake = FakeGmail(db)
    assert _tick(db, fake).sent == 2
    # ...but a separate campaign to the same address within the cooldown is blocked
    c2, _ = build_campaign(db, _input(positions=["Python Developer"], schedule=ScheduleInput(schedule_kind="once")))
    d = c2.targets[0].drafts[0]
    assert any("already emailed" in b for b in ds.check_draft(db, d).blockers)


def test_stale_sending_draft_is_recovered_as_unknown(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    d = c.targets[0].drafts[0]
    d.status = "sending"
    db.commit()
    db.execute(EmailDraft.__table__.update().where(EmailDraft.id == d.id).values(updated_at=utcnow() - timedelta(hours=1)))
    db.commit()
    assert ds.recover_stale_sending(db) == 1
    db.refresh(d)
    assert d.status == "unknown"


def test_lease_allows_only_one_scheduler(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    assert cs.acquire_lease(db, "campaigns", owner="a")
    assert not cs.acquire_lease(db, "campaigns", owner="b")
    rep = cs.process_due(db, gmail_factory=lambda _db: FakeGmail(db))
    assert rep.ran is False
    cs.release_lease(db, "campaigns", owner="a")
    assert cs.acquire_lease(db, "campaigns", owner="b")


def test_send_now_path_respects_test_mode(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    get_profile(db).send_mode = "test_self"
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    d = c.targets[0].drafts[0]
    fake = FakeGmail(db)
    ds.send_draft(db, d.id, ds.content_hash(d), lambda _db: fake)
    assert decode_raw(fake.sent[0]["raw"])["To"] == "me@gmail.com"
    db.refresh(d)
    assert d.status == "draft"  # a test copy never counts as sending the real email


def test_targets_unique_per_position_and_contact(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    c, _ = build_campaign(db, _input(positions=["Backend Developer"]))
    from sqlalchemy.exc import IntegrityError

    t = c.targets[0]
    db.add(CampaignTarget(campaign_id=c.id, position_id=t.position_id, contact_id=t.contact_id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
