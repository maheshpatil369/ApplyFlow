"""Smart Email: rough input -> research -> rule-based personal email -> queued send + toast feed. No network, no AI."""

from __future__ import annotations

import re

import httpx
import pytest
from sqlalchemy import select

from app.models import EmailDraft
from app.services import smart_email as se
from app.services.company_research import ResearchError
from app.services.smart_email import Insights, compose, parse_input
from tests.conftest import FakeGmail, connect_gmail, decode_raw, fixture_text, setup_profile, store_resume_fixture
from tests.test_company_research import CAREERS, HOME, _ats, _http

ROUTES = {
    "acme.example.org/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /"),
    "acme.example.org/": httpx.Response(200, text=HOME, headers={"content-type": "text/html"}),
    "acme.example.org/careers": httpx.Response(200, text=CAREERS, headers={"content-type": "text/html"}),
}
AI_TELLS = re.compile(r"hope this (?:email|message) finds you|passionate|thrilled|delve|leverag|synerg|esteemed|—|\{|\}", re.I)


@pytest.fixture
def env(db, monkeypatch):  # type: ignore[no-untyped-def]
    setup_profile(db, send_mode="live", skills=["Python", "Django", "PostgreSQL", "Git"])
    connect_gmail(db)
    store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer", "python developer"])
    db.commit()
    fake = FakeGmail(db)
    monkeypatch.setattr(se, "HTTP_FACTORY", lambda: _http(ROUTES))
    monkeypatch.setattr(se, "ATS_HTTP_FACTORY", _ats(fixture_text("greenhouse.json")))
    monkeypatch.setattr(se, "GMAIL_FACTORY", lambda _db: fake)
    monkeypatch.setattr(se, "AUTO_WORKER", False)
    se.reset_for_tests()
    yield {"db": db, "fake": fake}
    se.reset_for_tests()


# ---------------------------------------------------------------- reading the rough input


@pytest.mark.parametrize(
    ("text", "domain", "email", "role"),
    [
        ("razorpay.com", "razorpay.com", "", ""),
        ("https://careers.swiggy.com/jobs#/ apply", "swiggy.com", "", ""),
        ("email hr@zepto.co about the backend developer role", "zepto.co", "hr@zepto.co", "backend developer"),
        ("write to freshworks.com for a frontend position", "freshworks.com", "", "frontend"),
        ("look at my resume.pdf then acme.io", "acme.io", "", ""),
    ],
)
def test_parse_input(text: str, domain: str, email: str, role: str) -> None:
    p = parse_input(text)
    assert (p.domain, p.email, p.role) == (domain, email, role)


def test_parse_keeps_your_own_facts_but_not_instructions() -> None:
    p = parse_input("pls write a mail to acme.io, I built a payments dashboard in React and Node. make it short")
    assert p.note == "I built a payments dashboard in React and Node."


def test_personal_mail_domain_is_not_a_company_and_missing_site_is_explained(env) -> None:  # type: ignore[no-untyped-def]
    assert parse_input("someone@gmail.com").domain == ""
    with pytest.raises(ResearchError, match="website"):
        se.start("write something nice", background=False)


# ---------------------------------------------------------------- writing


def _ins(**kw):  # type: ignore[no-untyped-def]
    base = {"domain": "acme.example.org", "company_name": "Acme", "role": "Backend Developer"}
    return Insights(**{**base, **kw})


def test_email_uses_the_opening_shared_skills_and_resume_project(env) -> None:  # type: ignore[no-untyped-def]
    from app.services.common import get_profile

    ins = _ins(
        job_title="Backend Developer",
        careers_url="https://acme.example.org/careers",
        shared=["Python", "PostgreSQL"],
        my_skills=["Python", "PostgreSQL"],
        project="Built a ledger service with Django and PostgreSQL",
    )
    subject, body = compose(ins, get_profile(env["db"]), note="I also run a small Python meetup.")
    assert "Backend Developer" in body and "Python and PostgreSQL" in body
    assert "built a ledger service with Django and PostgreSQL" in body  # the real resume line, lightly rephrased
    assert "I also run a small Python meetup." in body and "I also built" not in body and body.rstrip().endswith("Test User")
    assert not AI_TELLS.search(subject + body)
    assert len(body.split()) < 130  # short


def test_wording_varies_between_companies_and_rewrites_but_is_stable(env) -> None:  # type: ignore[no-untyped-def]
    from app.services.common import get_profile

    profile = get_profile(env["db"])
    ins = _ins(shared=["Python"], my_skills=["Python"])
    first = compose(ins, profile)
    assert compose(ins, profile) == first  # same input, same email
    variants = {compose(ins, profile, variant=v)[1] for v in range(8)}
    others = {
        compose(_ins(domain=f"c{n}.example.org", company_name=f"C{n}", shared=["Python"], my_skills=["Python"]), profile)[1]
        for n in range(8)
    }
    assert len(variants) >= 4 and len({re.sub(r"C\d", "X", b) for b in others}) >= 3


def test_no_opening_found_asks_about_the_role_in_general(env) -> None:  # type: ignore[no-untyped-def]
    from app.services.common import get_profile

    subject, body = compose(_ins(products=["Ledger API"]), get_profile(env["db"]))
    assert "opening" not in body.lower() and "Backend Developer" in body
    assert not AI_TELLS.search(subject + body)


# ---------------------------------------------------------------- research -> draft -> queue -> send


def test_end_to_end_research_write_queue_and_send(env) -> None:  # type: ignore[no-untyped-def]
    db, fake = env["db"], env["fake"]
    job = se.start("email jobs@acme.example.org about the backend developer role", background=False)
    assert job.status == "ready", job.message
    ins = job.insights
    assert ins["company_name"] == "Acme" and ins["job_title"] == "Backend Developer"
    assert "Python" in ins["shared"] and ins["resume_label"] == "Backend"
    assert job.to_email == "jobs@acme.example.org" and "Backend Developer" in job.body
    assert [n["status"] for n in se.notifications()] == ["ready"]

    edited = job.body.replace("Hi", "Hey", 1)
    se.queue(db, job, job.to_email, job.subject, edited, delay=3600)
    assert job.status == "queued" and job.draft_id and not fake.sent
    note = se.notifications()[0]
    assert note["status"] == "queued" and note["queue_pos"] == 1 and 3500 < note["send_in"] <= 3600
    draft = db.get(EmailDraft, job.draft_id)
    assert draft.status == "draft" and draft.body_text == edited.strip() and draft.contact.verified_note == "Provided by you in Smart Email"

    assert se.due_jobs() == []  # not before its time
    assert se.send_now(job.id) and se.due_jobs() == [job.id]
    se.deliver_job(job.id)
    assert job.status == "sent", job.message
    msg = decode_raw(fake.sent[0]["raw"])
    assert msg["To"] == "jobs@acme.example.org" and msg["Subject"] == job.subject
    assert msg.get_body(("plain",)).get_content().strip().startswith("Hey")
    assert len(list(msg.iter_attachments())) == 1


def test_cancel_keeps_a_draft_and_nothing_is_sent(env) -> None:  # type: ignore[no-untyped-def]
    db, fake = env["db"], env["fake"]
    job = se.start("acme.example.org", "jobs@acme.example.org", "backend developer", background=False)
    se.queue(db, job, job.to_email, job.subject, job.body, delay=3600)
    assert se.cancel(job.id) and job.status == "cancelled"
    se.deliver_job(job.id)
    assert not fake.sent and db.get(EmailDraft, job.draft_id).status == "draft"
    assert se.dismiss(job.id) and se.notifications() == []


def test_draft_edited_while_queued_is_not_sent_unseen(env) -> None:  # type: ignore[no-untyped-def]
    db, fake = env["db"], env["fake"]
    job = se.start("acme.example.org", "jobs@acme.example.org", "backend developer", background=False)
    se.queue(db, job, job.to_email, job.subject, job.body, delay=0)
    draft = db.get(EmailDraft, job.draft_id)
    draft.body_text += "\nP.S. edited elsewhere"
    db.commit()
    se.deliver_job(job.id)
    assert job.status == "saved" and not fake.sent


def test_queue_respects_quick_send_checks(env) -> None:  # type: ignore[no-untyped-def]
    db = env["db"]
    first = se.start("acme.example.org", "jobs@acme.example.org", "backend developer", background=False)
    se.queue(db, first, first.to_email, first.subject, first.body, delay=0)
    se.deliver_job(first.id)
    again = se.start("acme.example.org", "jobs@acme.example.org", "backend developer", background=False)
    se.queue(db, again, again.to_email, again.subject, again.body)
    assert again.status == "ready" and "already sent" in again.error  # never emails the same person twice
    bad = se.start("acme.example.org", background=False)
    se.queue(db, bad, "not-an-email", bad.subject, bad.body)
    assert bad.status == "ready" and "valid email" in bad.error


def test_save_draft_only(env) -> None:  # type: ignore[no-untyped-def]
    db, fake = env["db"], env["fake"]
    job = se.start("acme.example.org", "jobs@acme.example.org", "backend developer", background=False)
    se.queue(db, job, job.to_email, job.subject, job.body, send=False)
    assert job.status == "saved" and not fake.sent
    assert db.scalar(select(EmailDraft).where(EmailDraft.id == job.draft_id)).status == "draft"


def test_unreadable_website_still_gives_an_editable_email(env, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(se, "HTTP_FACTORY", lambda: _http({}))
    job = se.start("acme.example.org", background=False)
    assert job.status == "ready" and "Couldn't read" in job.message and job.body and job.subject


# ---------------------------------------------------------------- web


def test_dialog_and_notifications_endpoints(auth_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    se.reset_for_tests()
    monkeypatch.setattr(se, "HTTP_FACTORY", lambda: _http(ROUTES))
    monkeypatch.setattr(se, "ATS_HTTP_FACTORY", _ats(fixture_text("greenhouse.json")))
    real_start = se.start
    monkeypatch.setattr(se, "start", lambda *a, **kw: real_start(*a, **{**kw, "background": False}))
    h = {"X-CSRF-Token": auth_client.csrf}

    page = auth_client.get("/")
    assert 'data-open-dialog="smart-email"' in page.text and "data-toasts" in page.text and "toasts.css" in page.text
    assert "Research &amp; write" in auth_client.get("/smart-email").text
    err = auth_client.post("/smart-email", data={"text": "hello"}, headers=h)
    assert "company&#39;s website" in err.text or "company's website" in err.text

    r = auth_client.post("/smart-email", data={"text": "acme.example.org backend developer"}, headers=h)
    assert r.status_code == 200 and 'name="subject"' in r.text and "What I found about Acme" in r.text
    items = auth_client.get("/notifications").json()["items"]
    assert len(items) == 1 and items[0]["status"] == "ready"
    jid = items[0]["id"]
    assert auth_client.post(f"/smart-email/{jid}/rewrite", headers=h).status_code == 200
    assert auth_client.post(f"/notifications/{jid}/dismiss", headers=h).json() == {"ok": True}
    assert auth_client.get("/notifications").json()["items"] == []
    assert auth_client.post("/smart-email/nope/cancel", headers=h).status_code == 404
    assert auth_client.post(f"/smart-email/{jid}/cancel").status_code == 403  # CSRF
    se.reset_for_tests()
