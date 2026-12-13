"""UI smoke tests (pages, responsive markup, no CDN) and end-to-end flows through the web routes."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Application, EmailDraft, JobPosting, JobSource, Resume
from tests.conftest import connect_gmail, fixture_bytes, fixture_text

PAGES = [
    "/",
    "/onboarding",
    "/onboarding?step=2",
    "/onboarding?step=3",
    "/onboarding?step=4",
    "/jobs",
    "/jobs/new",
    "/applications",
    "/applications/new",
    "/contacts",
    "/resumes",
    "/studio",
    "/studio/templates/new",
    "/queue",
    "/followups",
    "/followups?interval=7",
    "/tracking",
    "/analytics",
    "/sources",
    "/sources/new?type=greenhouse",
    "/sources/new?type=workday",
    "/sources/new?type=oracle",
    "/sources/directory",
    "/sources/directory?q=nvidia",
    "/referrals",
    "/referrals?company=Google&role=software+engineer",
    "/messages",
    "/messages?kind=connection&style=short&company=Stripe&job_title=SDE",
    "/applications/board",
    "/applications/calendar",
    "/interviews",
    "/sources/new?type=careers_page",
    "/settings",
]


@pytest.mark.parametrize("path", PAGES)
def test_pages_render(auth_client, path: str) -> None:  # type: ignore[no-untyped-def]
    r = auth_client.get(path)
    assert r.status_code == 200, r.text[:300]
    assert '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">' in r.text
    assert "data-toggle-sidebar" in r.text  # mobile navigation control
    assert 'aria-label="Main navigation"' in r.text


def test_navigation_has_all_sections(auth_client) -> None:  # type: ignore[no-untyped-def]
    html = auth_client.get("/").text
    # every section of the integrated platform (Job Alert + ApplyFlow)
    for label, href in [
        ("Dashboard", "/"),
        ("Find Jobs", "/jobs"),
        ("Companies", "/companies"),
        ("Referral Finder", "/referrals"),
        ("Message Studio", "/messages"),
        ("Interview Prep", "/interviews"),
        ("HR Outreach", "/outreach"),
        ("Email Studio", "/studio"),
        ("Campaign Automation", "/campaigns"),
        ("Email Tracking", "/tracking"),
        ("Follow-ups", "/followups"),
        ("Applications", "/applications"),
        ("Resumes", "/resumes"),
        ("Job Alerts &amp; Sources", "/sources"),
        ("Settings &amp; Security", "/settings"),
        ("Contacts", "/contacts"),
        ("Sending Queue", "/queue"),
        ("Analytics", "/analytics"),
    ]:
        assert label in html, label
        assert f'href="{href}"' in html, href
        assert auth_client.get(href).status_code == 200, href


def test_no_runtime_cdn_or_inline_scripts() -> None:
    root = Path(__file__).resolve().parent.parent / "app" / "templates"
    for f in root.rglob("*.html"):
        text = f.read_text()
        assert not re.search(r"<script[^>]+src=[\"']https?://", text), f
        assert not re.search(r"<link[^>]+href=[\"']https?://", text), f
        assert not re.search(r"<script>(?!\s*</script>)", text), f"inline script in {f}"
        assert " onclick=" not in text and " onsubmit=" not in text, f
    assert (root.parent / "static" / "css" / "app.css").stat().st_size > 10_000
    assert (root.parent / "static" / "js" / "htmx.min.js").is_file()


def test_empty_states_are_honest(auth_client) -> None:  # type: ignore[no-untyped-def]
    assert "No new leads yet" in auth_client.get("/").text
    assert "No data yet" in auth_client.get("/analytics").text


def test_onboarding_flow(auth_client) -> None:  # type: ignore[no-untyped-def]
    c = auth_client
    c.post("/onboarding", data={"csrf_token": c.csrf, "step": "1", "full_name": "Asha Rao", "github_url": "https://github.com/asha"})
    c.post(
        "/onboarding",
        data={
            "csrf_token": c.csrf,
            "step": "2",
            "target_roles": ["python developer", "backend developer"],
            "experience_levels": ["fresher"],
            "max_experience_years": "1",
        },
    )
    c.post(
        "/onboarding",
        data={"csrf_token": c.csrf, "step": "3", "preferred_locations": "Pune, Bengaluru", "work_modes": ["remote", "hybrid"]},
    )
    r = c.post("/onboarding", data={"csrf_token": c.csrf, "step": "4", "skills": "python, django, sql"}, follow_redirects=False)
    assert r.headers["location"] == "/"
    from app.services.common import get_profile

    with SessionLocal() as s:
        p = get_profile(s)
        assert p.full_name == "Asha Rao" and p.skills == ["Python", "Django", "SQL"] and p.onboarding_completed
        assert p.preferred_locations == ["Pune", "Bengaluru"] and p.max_experience_years == 1


def test_end_to_end_source_job_resume_draft(auth_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    c = auth_client
    c.post("/onboarding", data={"csrf_token": c.csrf, "step": "4", "skills": "Python, Django, SQL"})
    c.post("/settings/profile", data={"csrf_token": c.csrf, "section": "about", "full_name": "Asha Rao"})
    # add a source (terms acknowledgement required)
    r = c.post("/sources", data={"csrf_token": c.csrf, "adapter_type": "greenhouse", "board_token": "acme"}, follow_redirects=False)
    with SessionLocal() as s:
        assert s.query(JobSource).count() == 0
    r = c.post(
        "/sources",
        data={"csrf_token": c.csrf, "adapter_type": "greenhouse", "board_token": "acme", "terms_ack": "1"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    # run discovery against the saved fixture
    from app.services import discovery
    from app.sources.base import PoliteHttp

    payload = fixture_text("greenhouse.json")
    monkeypatch.setattr(
        discovery,
        "default_http_factory",
        lambda src: PoliteHttp(min_interval=0, transport=httpx.MockTransport(lambda req: httpx.Response(200, text=payload))),
    )
    with SessionLocal() as s:
        src = s.scalar(select(JobSource))
        discovery.run_source(s, src)
        job = s.scalar(select(JobPosting))
        job_id = job.id
    page = c.get(f"/jobs/{job_id}")
    assert "Software Engineer - New Grad" in page.text and "careers@acme.example.org" in page.text and "Why" not in page.text[:10]
    assert "Role match" in page.text
    # htmx table partial + quick action
    part = c.get("/jobs", headers={"HX-Request": "true", "HX-Target": "job-table"})
    assert part.text.lstrip().startswith('<div id="job-table"')
    row = c.post(f"/jobs/{job_id}/status", data={"status": "Saved", "row": "1"}, headers={"HX-Request": "true", "X-CSRF-Token": c.csrf})
    assert row.text.lstrip().startswith("<tr") and "Saved" in row.text
    # open official link redirects to employer site
    r = c.get(f"/jobs/{job_id}/open", follow_redirects=False)
    assert r.headers["location"].startswith("https://boards.greenhouse.io/")
    # upload resume
    r = c.post(
        "/resumes",
        data={"csrf_token": c.csrf, "label": "Backend", "role_tags": ["software developer", "python developer"]},
        files={"file": ("my resume.pdf", fixture_bytes("resume_backend.pdf"), "application/pdf")},
        follow_redirects=False,
    )
    assert r.status_code == 303
    rid = int(r.headers["location"].rsplit("/", 1)[1])
    assert c.get(f"/resumes/{rid}").status_code == 200
    dl = c.get(f"/resumes/{rid}/download")
    assert dl.headers["content-type"] == "application/pdf" and "attachment" in dl.headers["content-disposition"]
    # mark applied
    c.post(f"/jobs/{job_id}/applied", data={"csrf_token": c.csrf, "applied_on": "2026-11-27", "portal_reference": "REF-1"})
    # create draft
    r = c.post(f"/jobs/{job_id}/draft", data={"csrf_token": c.csrf}, follow_redirects=False)
    assert r.headers["location"].startswith("/drafts/")
    did = int(r.headers["location"].rsplit("/", 1)[1])
    # second click opens the same draft instead of creating another
    r2 = c.post(f"/jobs/{job_id}/draft", data={"csrf_token": c.csrf}, follow_redirects=False)
    assert r2.headers["location"] == f"/drafts/{did}"
    with SessionLocal() as s:
        connect_gmail(s)
        s.commit()
        d = s.get(EmailDraft, did)
        app = s.get(Application, d.application_id)
        assert app.portal_reference == "REF-1" and app.portal_applied_at.isoformat() == "2026-11-27"
        assert [e.kind for e in app.events][:2] == ["discovered", "portal_applied"]
        assert s.query(Resume).count() == 1
    page = c.get(f"/drafts/{did}")
    assert "Final preview" in page.text and "Approve &amp; create Gmail draft" in page.text  # default mode is draft-only
    # edit + save keeps revision history
    r = c.post(
        f"/drafts/{did}",
        data={
            "csrf_token": c.csrf,
            "subject": "Application for Software Engineer — Asha Rao",
            "body_text": "Hello,\n\nShort body.",
            "resume_choice": str(rid),
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    with SessionLocal() as s:
        assert len(s.get(EmailDraft, did).revisions) == 2
    assert c.get("/queue").status_code == 200
    assert c.get(f"/applications/{d.application_id}").status_code == 200


def test_template_preview_htmx(auth_client) -> None:  # type: ignore[no-untyped-def]
    r = auth_client.post(
        "/studio/templates/preview",
        headers={"X-CSRF-Token": auth_client.csrf, "HX-Request": "true"},
        data={
            "subject": "Application for {job_title}",
            "body": "Hi {recruiter_name_or_team}. I know {relevant_skills}.",
            "sample_company": "Acme",
            "sample_title": "Dev",
        },
    )
    assert r.status_code == 200 and "Acme Hiring Team" in r.text and "{" not in r.text.split("Omitted")[0]


def test_exports_download(auth_client) -> None:  # type: ignore[no-untyped-def]
    for name in ("jobs", "contacts", "applications", "analytics"):
        assert auth_client.get(f"/export/{name}.csv").status_code == 200
        x = auth_client.get(f"/export/{name}.xlsx")
        assert x.status_code == 200 and x.content[:2] == b"PK"
    assert auth_client.get("/export/users.csv").status_code == 404


def test_backup_download_and_restore_route(auth_client) -> None:  # type: ignore[no-untyped-def]
    b = auth_client.get("/settings/backup")
    assert b.status_code == 200 and b.content[:2] == b"PK"
    r = auth_client.post(
        "/settings/restore",
        data={"csrf_token": auth_client.csrf, "confirm": "nope"},
        files={"file": ("b.zip", b.content)},
        follow_redirects=False,
    )
    assert r.status_code == 303
    r = auth_client.post(
        "/settings/restore", data={"csrf_token": auth_client.csrf, "confirm": "RESTORE"}, files={"file": ("b.zip", b.content)}
    )
    assert r.status_code == 200 and "Restored" in r.text


def test_live_mode_requires_ack_and_gmail(auth_client) -> None:  # type: ignore[no-untyped-def]
    r = auth_client.post("/settings/sending", data={"csrf_token": auth_client.csrf, "send_mode": "live", "daily_send_cap": "5"})
    assert "acknowledgement" in r.text
    r = auth_client.post("/settings/sending", data={"csrf_token": auth_client.csrf, "send_mode": "live", "live_ack": "1"})
    assert "Connect Gmail" in r.text
    r = auth_client.post(
        "/settings/sending",
        data={"csrf_token": auth_client.csrf, "send_mode": "test_self", "daily_send_cap": "500", "followup_default_days": "30"},
    )
    from app.services.common import get_profile

    with SessionLocal() as s:
        p = get_profile(s)
        assert p.send_mode == "test_self" and p.daily_send_cap == 50 and p.followup_default_days == 7
