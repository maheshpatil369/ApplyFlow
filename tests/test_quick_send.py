"""Quick Send: email + position -> one email through the normal checked send path. Gmail is faked; nothing is sent for real."""

from __future__ import annotations

import hashlib
import re

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import Application, AuditLog, Company, Contact, EmailDraft, EmailTemplate
from app.services import drafts as ds
from app.services.common import get_profile
from app.services.gmail import GmailError
from app.services.quick_send import QUICK_TEMPLATE, company_domain, quick_send
from tests.conftest import FakeGmail, connect_gmail, decode_raw, setup_profile, store_resume_fixture

EMAIL = "hr@abctech.example.org"


@pytest.fixture
def env(db):  # type: ignore[no-untyped-def]
    setup_profile(db, send_mode="live", skills=["Python", "Django", "Git"])
    connect_gmail(db)
    be = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer", "python developer"])
    fe = store_resume_fixture(db, "resume_frontend.pdf", "Frontend", ["frontend developer"])
    db.commit()
    return {"db": db, "be": be, "fe": fe}


def _send(db, email=EMAIL, position="Backend Developer", fake=None):  # type: ignore[no-untyped-def]
    fake = fake or FakeGmail(db)
    return quick_send(db, email, position, gmail_factory=lambda _db: fake), fake


def _counts(db) -> tuple[int, int, int]:  # type: ignore[no-untyped-def]
    return tuple(db.scalar(select(func.count(m.id))) for m in (Contact, Application, EmailDraft))  # type: ignore[return-value]


# ---------------------------------------------------------------- sending


def test_only_email_and_position_are_needed_and_the_email_is_sent_in_live_mode(env) -> None:  # type: ignore[no-untyped-def]
    db, be = env["db"], env["be"]
    res, fake = _send(db)
    assert res.status == "sent" and res.ok and "Sent to hr@abctech.example.org" in res.message
    assert len(fake.sent) == 1
    msg = decode_raw(fake.sent[0]["raw"])
    assert msg["To"] == EMAIL and msg["Subject"] == "Application for Backend Developer — Test User"
    body = msg.get_body(("plain",)).get_content()
    assert "Hello Hiring Team," in body and "abctech" not in body.split("Best regards")[0].lower() and "{" not in body
    assert "Backend Developer" in body and "Backend Intern" in body  # internship line taken verbatim from the resume
    att = list(msg.iter_attachments())
    assert len(att) == 1 and hashlib.sha256(att[0].get_content()).hexdigest() == be.sha256  # the matching resume, not the other one
    assert res.attachment == be.attachment_filename and res.subject == msg["Subject"]
    d = res.draft
    assert d is not None and d.status == "sent" and d.kind == "initial" and d.application.email_status == "Sent"


def test_records_are_created_for_later_editing(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    res, _ = _send(db)
    c, co = res.contact, res.company
    assert c.verified and c.source_type == "quick_send" and c.verified_note == "Provided by you in Quick Send"
    assert co is not None and co.domain == "abctech.example.org" and co.name == "abctech.example.org" and co.status == "Contacted"
    assert c.company_id == co.id and res.draft.application.company_id == co.id
    assert "Quick Send" in res.draft.application.notes
    assert db.scalar(select(AuditLog).where(AuditLog.action == "quick_send.done")) is not None
    # nothing about the company was invented or researched
    assert co.description == "" and co.industry == "" and co.research_status == "not_started" and co.careers_url == ""


def test_personal_mail_addresses_get_no_company_record(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    assert (
        company_domain("someone@gmail.com") is None
        and company_domain("hr@tcs.com") == "tcs.com"
        and company_domain("a@example.com") is None
    )
    res, _ = _send(db, email="recruiter@gmail.com")
    assert res.status == "sent" and res.company is None and res.draft.application.company == "Not listed"
    assert db.scalar(select(func.count(Company.id))) == 0


def test_draft_mode_creates_a_gmail_draft_and_sends_nothing(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    get_profile(db).send_mode = "draft_only"
    res, fake = _send(db)
    assert res.status == "gmail_draft" and fake.sent == [] and len(fake.drafts) == 1
    assert "Nothing was sent" in res.message and res.draft.status == "gmail_draft"


def test_test_mode_sends_a_copy_to_yourself_only(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    get_profile(db).send_mode = "test_self"
    res, fake = _send(db)
    assert res.status == "test_sent" and len(fake.sent) == 1
    msg = decode_raw(fake.sent[0]["raw"])
    assert msg["To"] == "me@gmail.com" and msg["Subject"].startswith("[TEST] ") and res.draft.status == "draft"
    assert "was not emailed" in res.message


# ---------------------------------------------------------------- refusals (nothing is created)


@pytest.mark.parametrize(
    ("email", "position", "needle"), [("nope", "Dev", "valid email"), ("a@b", "Dev", "valid email"), (EMAIL, "   ", "position or role")]
)
def test_bad_input_is_rejected_without_side_effects(env, email, position, needle) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    res, fake = _send(db, email=email, position=position)
    assert res.status == "error" and needle in res.message and fake.sent == [] and _counts(db) == (0, 0, 0)


@pytest.mark.parametrize(
    ("flag", "needle"), [("do_not_contact", "do-not-contact"), ("hard_bounced", "hard-bounced"), ("invalid", "invalid")]
)
def test_suppressed_addresses_are_never_emailed(env, flag, needle) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    db.add(Contact(email=EMAIL, **{flag: True}))
    db.commit()
    before = _counts(db)
    res, fake = _send(db)
    assert res.status == "error" and needle in res.message and fake.sent == [] and _counts(db) == before


def test_the_same_email_and_position_is_never_sent_twice(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    first, fake = _send(db)
    assert first.status == "sent"
    again, _ = _send(db, position="  backend   developer ", fake=fake)
    assert again.status == "error" and "already sent" in again.message and again.draft.id == first.draft.id
    assert len(fake.sent) == 1 and _counts(db) == (1, 1, 1)


def test_another_position_for_the_same_person_within_the_cooldown_is_refused_with_advice(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    _send(db)
    res, fake = _send(db, position="Frontend Developer")
    assert res.status == "error" and "HR Outreach" in res.message and "30 days" in res.message and fake.sent == []
    assert _counts(db) == (1, 1, 1)


# ---------------------------------------------------------------- needs-attention cases keep a draft instead of failing


def test_missing_name_is_kept_as_a_draft_with_the_reason(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    get_profile(db).full_name = ""
    res, fake = _send(db)
    assert res.status == "saved" and fake.sent == [] and any("full name" in r for r in res.reasons)
    assert res.draft.status == "draft" and _counts(db) == (1, 1, 1)


def test_no_resume_uploaded_is_explained(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db, send_mode="live")
    connect_gmail(db)
    res, fake = _send(db)
    assert res.status == "saved" and fake.sent == [] and any("No resume uploaded" in r for r in res.reasons)


def test_gmail_not_connected_is_kept_as_a_draft(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db, send_mode="live")
    store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer"])
    db.commit()
    res, fake = _send(db)
    assert res.status == "saved" and any("Gmail is not connected" in r for r in res.reasons) and fake.sent == []


def test_gmail_refusing_the_email_keeps_a_draft(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    res, fake = _send(db, fake=FakeGmail(db, fail=GmailError("Gmail API error (HTTP 400): bad request", 400)))
    assert res.status == "saved" and any("did not accept" in r for r in res.reasons)
    assert res.draft.status == "failed" and fake.sent == []


def test_unsure_resume_match_depends_on_the_resume_check_setting(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    res, fake = _send(db, position="Embedded Firmware Engineer")
    assert res.status == "saved" and fake.sent == [] and any("Resume match" in r for r in res.reasons)
    db.delete(res.draft)  # start clean for the second attempt
    db.delete(db.get(Application, res.draft.application_id))
    db.commit()
    get_profile(db).resume_check_mode = "approve_all"
    res2, fake2 = _send(db, position="Embedded Firmware Engineer")
    assert res2.status == "sent" and len(fake2.sent) == 1 and res2.attachment


# ---------------------------------------------------------------- templates and HR outreach are untouched


def test_quick_template_is_a_separate_editable_template(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    _send(db)
    t = db.scalar(select(EmailTemplate).where(EmailTemplate.name == QUICK_TEMPLATE))
    assert t is not None and t.kind == "quick"
    assert db.scalar(select(func.count(EmailTemplate.id)).where(EmailTemplate.name == "HR outreach — position")) == 1


# ---------------------------------------------------------------- web


def _prepare_web(mode: str = "live") -> None:
    with SessionLocal() as s:
        setup_profile(s, send_mode=mode)
        connect_gmail(s)
        store_resume_fixture(s, "resume_backend.pdf", "Backend", ["backend developer"])
        s.commit()


def test_popup_form_shows_the_mode_and_only_two_fields(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare_web("live")
    html = auth_client.get("/quick-send").text
    assert 'name="email"' in html and 'name="position"' in html
    assert len(re.findall(r"<input [^>]*name=\"(?!csrf_token)", html)) == 2  # email + position, nothing else to fill in
    assert "Live mode is ON" in html and "Send now" in html and 'data-suggest="qs-emails"' in html and 'data-suggest="qs-positions"' in html
    assert '<datalist id="qs-emails">' in html and '<datalist id="qs-positions">' in html
    with SessionLocal() as s:
        get_profile(s).send_mode = "draft_only"
        s.commit()
    html = auth_client.get("/quick-send").text
    assert "Live mode is OFF" in html and "Create Gmail draft" in html and "Send now" not in html


def test_popup_warns_about_missing_prerequisites(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        setup_profile(s, send_mode="live", full_name="")
        get_profile(s).full_name = ""
        s.commit()
    html = auth_client.get("/quick-send").text
    assert "Add your full name" in html and "Upload a resume" in html and "Connect Gmail" in html


def test_popup_post_sends_and_reports_the_result(auth_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _prepare_web("live")
    sent: list = []

    def factory(db):  # type: ignore[no-untyped-def]
        f = FakeGmail(db)
        f.sent = sent
        return f

    monkeypatch.setattr(ds, "default_gmail_factory", factory)
    r = auth_client.post("/quick-send", data={"csrf_token": auth_client.csrf, "email": EMAIL, "position": "Backend Developer"})
    assert r.status_code == 200 and "Sent to hr@abctech.example.org" in r.text and "Send another" in r.text
    assert "Company name, website" in r.text and "Contact name" in r.text and len(sent) == 1
    again = auth_client.post("/quick-send", data={"csrf_token": auth_client.csrf, "email": EMAIL, "position": "Backend Developer"})
    assert "already sent" in again.text and 'name="email"' in again.text and len(sent) == 1  # error + the form again, no second email
    bad = auth_client.post("/quick-send", data={"csrf_token": auth_client.csrf, "email": "oops@", "position": "Dev"})
    assert "valid email" in bad.text and 'value="oops@"' in bad.text  # typed values are kept


def test_popup_post_requires_login_and_csrf(auth_client, client) -> None:  # type: ignore[no-untyped-def]
    assert auth_client.post("/quick-send", data={"email": EMAIL, "position": "Dev"}).status_code == 403
    assert auth_client.get("/quick-send").status_code == 200


def test_button_and_dialog_are_in_the_layout_and_hr_outreach_is_unchanged(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare_web()
    home = auth_client.get("/").text
    assert '<dialog id="quick-send"' in home and home.count('data-open-dialog="quick-send"') >= 2
    out = auth_client.get("/outreach").text
    assert 'data-open-dialog="quick-send"' in out
    # the existing HR outreach form is exactly as before
    for needle in (
        "Generate emails for review",
        "1 · Company",
        "2 · HR / recruiter email",
        "3 · Hiring positions",
        "4 · Email &amp; schedule",
        'name="provenance_confirmed"',
    ):
        assert needle in out, needle
    assert "Quick Send — short intro" not in out  # the quick template isn't offered as an HR outreach template


def test_quick_template_is_listed_in_email_studio(auth_client) -> None:  # type: ignore[no-untyped-def]
    assert "Quick Send — short intro" in auth_client.get("/studio").text


def test_dialog_assets_are_shipped() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "app" / "static"
    js = (root / "js" / "app.js").read_text()
    assert "data-open-dialog" in js and 'closest("dialog[open]")' in js and "showModal" in js
