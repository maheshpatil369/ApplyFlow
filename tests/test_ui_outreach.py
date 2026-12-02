"""Web flows for HR outreach, campaigns, company pages, tracking, follow-ups and settings (TestClient, no network)."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Company, EmailDraft, OutreachCampaign
from app.services.common import get_profile
from tests.conftest import connect_gmail, setup_profile, store_resume_fixture

TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "templates"


def _prepare() -> None:
    with SessionLocal() as s:
        setup_profile(s, send_mode="live")
        connect_gmail(s)
        store_resume_fixture(s, "resume_backend.pdf", "Backend", ["backend developer", "python developer"])
        store_resume_fixture(s, "resume_frontend.pdf", "Frontend", ["frontend developer"])
        s.commit()


def _create(client, **extra) -> int:  # type: ignore[no-untyped-def]
    data = {
        "csrf_token": client.csrf,
        "company_name": "ABC Technologies",
        "emails": "hr@abctech.example.org",
        "positions": ["Backend Developer", "Frontend Developer"],
        "provenance_note": "Careers page",
        "provenance_confirmed": "1",
        "schedule_kind": "interval",
        "interval_days": "2",
        "max_attempts": "3",
        "max_per_day": "5",
        "start_date": "",
        "start_time": "",
    }
    data.update(extra)
    r = client.post("/outreach", data=data, follow_redirects=False)
    assert r.status_code == 303, r.text[:2000]
    return int(r.headers["location"].rsplit("/", 1)[1])


def test_outreach_form_validation_and_duplicate_warning(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare()
    page = auth_client.get("/outreach")
    assert page.status_code == 200 and "HR Outreach" in page.text and "data-repeat-template" in page.text
    bad = auth_client.post("/outreach", data={"csrf_token": auth_client.csrf, "emails": "x@", "positions": [""]})
    assert bad.status_code == 422 and "Not valid email" in bad.text
    _create(auth_client)
    dup = auth_client.post(
        "/outreach",
        data={
            "csrf_token": auth_client.csrf,
            "company_name": "ABC Technologies",
            "emails": "hr@abctech.example.org",
            "positions": ["Backend Developer"],
            "provenance_note": "x",
            "provenance_confirmed": "1",
            "schedule_kind": "once",
            "interval_days": "2",
            "max_attempts": "1",
            "max_per_day": "3",
        },
    )
    assert dup.status_code == 422 and "Create anyway" in dup.text
    lookup = auth_client.get("/outreach/contact-lookup", params={"emails": "hr@abctech.example.org"})
    assert "Backend Developer" in lookup.text


def test_full_review_approve_and_send_now_flow(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare()
    cid = _create(auth_client)
    page = auth_client.get(f"/campaigns/{cid}")
    assert page.status_code == 200 and "Backend Developer" in page.text and "Frontend Developer" in page.text
    assert "resume_backend.pdf" in page.text and "resume_frontend.pdf" in page.text
    h = re.search(r'name="approval_hash" value="([0-9a-f]{64})"', page.text).group(1)  # type: ignore[union-attr]
    # approval needs the tick
    r = auth_client.post(f"/campaigns/{cid}/approve", data={"csrf_token": auth_client.csrf, "approval_hash": h}, follow_redirects=True)
    assert "Tick the confirmation" in r.text
    import app.services.drafts as ds
    from tests.conftest import FakeGmail

    sent: list = []

    def factory(db):  # type: ignore[no-untyped-def]
        f = FakeGmail(db)
        f.sent = sent
        return f

    orig = ds.default_gmail_factory
    ds.default_gmail_factory = factory
    try:
        r = auth_client.post(
            f"/campaigns/{cid}/approve",
            data={"csrf_token": auth_client.csrf, "approval_hash": h, "confirm_reviewed": "1", "then": "send_now"},
            follow_redirects=True,
        )
    finally:
        ds.default_gmail_factory = orig
    assert "Sent (accepted by Gmail) 2 email(s)" in r.text
    assert len(sent) == 2
    with SessionLocal() as s:
        c = s.get(OutreachCampaign, cid)
        assert c.approved_at and all(t.drafts[0].status == "sent" for t in c.targets)
    # tracking pages show them
    t = auth_client.get("/tracking")
    assert t.status_code == 200 and "Backend Developer" in t.text and ">sent" in t.text
    with SessionLocal() as s:
        did = s.scalar(select(EmailDraft.id).where(EmailDraft.status == "sent"))
    e = auth_client.get(f"/tracking/emails/{did}")
    assert e.status_code == 200 and "Accepted by Gmail" in e.text
    for status in ("sent", "replied", "drafted"):
        assert auth_client.get("/tracking", params={"status": status, "company": "ABC"}).status_code == 200
    for tab in ("inbound", "log", "audit"):
        assert auth_client.get("/tracking", params={"tab": tab}).status_code == 200


def test_activation_requires_opt_in_then_works(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare()
    cid = _create(auth_client)
    page = auth_client.get(f"/campaigns/{cid}")
    h = re.search(r'name="approval_hash" value="([0-9a-f]{64})"', page.text).group(1)  # type: ignore[union-attr]
    auth_client.post(
        f"/campaigns/{cid}/approve", data={"csrf_token": auth_client.csrf, "approval_hash": h, "confirm_reviewed": "1", "then": "activate"}
    )
    act = auth_client.get(f"/campaigns/{cid}/activate")
    assert act.status_code == 200 and "Campaign automation is off" in act.text
    r = auth_client.post(
        f"/campaigns/{cid}/activate", data={"csrf_token": auth_client.csrf, "confirm_activation": "1"}, follow_redirects=True
    )
    assert "Turn on campaign automation" in r.text
    # opt in (requires acknowledgement)
    r = auth_client.post("/settings/automation", data={"csrf_token": auth_client.csrf, "action": "enable"}, follow_redirects=True)
    assert "Tick the acknowledgement" in r.text
    auth_client.post("/settings/automation", data={"csrf_token": auth_client.csrf, "action": "enable", "automation_ack": "1"})
    r = auth_client.post(
        f"/campaigns/{cid}/activate", data={"csrf_token": auth_client.csrf, "confirm_activation": "1"}, follow_redirects=True
    )
    assert "Automation activated" in r.text
    with SessionLocal() as s:
        c = s.get(OutreachCampaign, cid)
        assert c.status == "active" and c.automation_enabled
    # pause / resume / emergency stop
    assert (
        "Campaign paused" in auth_client.post(f"/campaigns/{cid}/pause", data={"csrf_token": auth_client.csrf}, follow_redirects=True).text
    )
    assert (
        "Campaign resumed"
        in auth_client.post(f"/campaigns/{cid}/resume", data={"csrf_token": auth_client.csrf}, follow_redirects=True).text
    )
    r = auth_client.post("/settings/automation", data={"csrf_token": auth_client.csrf, "action": "emergency_stop"}, follow_redirects=True)
    assert "Emergency stop is ON" in r.text and "Automation stopped" in auth_client.get("/").text
    assert auth_client.get("/campaigns").status_code == 200
    assert auth_client.get("/followups", params={"tab": "scheduled"}).status_code == 200


def test_thread_controls_and_followup_views(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare()
    cid = _create(auth_client)
    with SessionLocal() as s:
        tid = s.get(OutreachCampaign, cid).targets[0].id
    for action in ("pause", "resume"):
        r = auth_client.post(f"/campaign-threads/{tid}/{action}", data={"csrf_token": auth_client.csrf}, follow_redirects=True)
        assert r.status_code == 200
    r = auth_client.post(
        f"/campaign-threads/{tid}/reschedule",
        data={"csrf_token": auth_client.csrf, "date": "2030-01-05", "time": "10:00"},
        follow_redirects=True,
    )
    assert "rescheduled" in r.text
    r = auth_client.post(f"/campaign-threads/{tid}/stop", data={"csrf_token": auth_client.csrf}, follow_redirects=True)
    assert "unsent emails were cancelled" in r.text
    for tab in ("manager", "pending", "scheduled", "overdue", "sent"):
        assert auth_client.get("/followups", params={"tab": tab, "company": "ABC"}).status_code == 200


def test_resume_change_and_regenerate(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare()
    cid = _create(auth_client)
    with SessionLocal() as s:
        c = s.get(OutreachCampaign, cid)
        pos = c.positions[0]
        fe_id = next(r for r in (pos.resume_recommendation or {}).get("matches", []) if r["label"] == "Frontend")["resume_id"]
        did = c.targets[0].drafts[0].id
    r = auth_client.post(
        f"/campaigns/{cid}/positions/{pos.id}/resume", data={"csrf_token": auth_client.csrf, "resume_id": str(fe_id)}, follow_redirects=True
    )
    assert "regenerated" in r.text
    with SessionLocal() as s:
        assert s.get(EmailDraft, did).resume_id == fe_id
    r = auth_client.post(f"/campaigns/{cid}/drafts/{did}/regenerate", data={"csrf_token": auth_client.csrf}, follow_redirects=True)
    assert "regenerated" in r.text.lower()
    assert auth_client.get(f"/drafts/{did}").status_code == 200


def test_company_pages(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare()
    r = auth_client.post(
        "/companies",
        data={"csrf_token": auth_client.csrf, "name": "Zeta Labs", "domain": "https://www.zeta.example.org/x"},
        follow_redirects=True,
    )
    assert r.status_code == 200 and "Zeta Labs" in r.text and "zeta.example.org" in r.text
    with SessionLocal() as s:
        cid = s.scalar(select(Company.id).where(Company.domain == "zeta.example.org"))
    assert "Not researched yet" in auth_client.get(f"/companies/{cid}").text
    r = auth_client.post(f"/companies/{cid}/status", data={"csrf_token": auth_client.csrf, "status": "Interview"}, follow_redirects=True)
    assert "Status set to Interview" in r.text
    r = auth_client.post(
        f"/companies/{cid}/update", data={"csrf_token": auth_client.csrf, "careers_url": "javascript:alert(1)"}, follow_redirects=True
    )
    assert "must be an http(s) URL" in r.text
    assert auth_client.get("/companies", params={"q": "zeta", "status": "Interview"}).status_code == 200
    bad = auth_client.post("/companies", data={"csrf_token": auth_client.csrf, "domain": "10.0.0.1"}, follow_redirects=True)
    assert "IP address" in bad.text


def test_post_routes_require_csrf(auth_client) -> None:  # type: ignore[no-untyped-def]
    for url in ("/outreach", "/companies", "/settings/automation", "/campaigns/1/approve", "/campaign-threads/1/stop"):
        assert auth_client.post(url, data={}).status_code == 403, url


def test_dashboard_and_theme_assets(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare()
    html = auth_client.get("/").text
    for label in (
        "Companies",
        "HR contacts",
        "Discovered jobs",
        "Emails sent",
        "Scheduled campaigns",
        "Pending follow-ups",
        "Replies received",
        "Applications submitted",
        "Weekly email activity",
        "Reply rate",
        "Campaign performance",
    ):
        assert label in html, label
    assert re.search(r'<script src="/static/js/theme-init\.js\?v=[0-9a-f]{10}"></script>', html) and "data-theme-toggle" in html
    css = auth_client.get("/static/css/app.css").text
    assert "html.dark" in css and "--c-surface" in css


def test_templates_have_no_inline_styles_or_handlers() -> None:
    for f in TEMPLATES.rglob("*.html"):
        text = f.read_text()
        assert not re.search(r"\sstyle=", text), f
        assert not re.search(r"\son[a-z]+=", text), f
        assert "js:" not in text, f


def test_help_buttons_only_where_needed(auth_client) -> None:  # type: ignore[no-untyped-def]
    _prepare()
    html = auth_client.get("/settings").text
    # a handful of contextual help buttons, not one per control
    assert 1 <= html.count('class="info-icon"') <= 6
    assert "Campaign automation" in html and "Emergency stop" in html
    with SessionLocal() as s:
        assert get_profile(s).automation_opt_in is False  # never switched on implicitly
