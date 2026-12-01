"""Header Live/Draft toggle (safe, confirmed, audited) and typing suggestions on form fields."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.deps import safe_back
from app.models import AuditLog, Company, Contact, JobPosting
from app.services import suggestions
from app.services.common import get_profile
from tests.conftest import connect_gmail, setup_profile

# ---------------------------------------------------------------- toggle


def _toggle(html: str) -> str:
    m = re.search(r'<button[^>]*role="switch"[^>]*>', html)
    assert m, "toggle not found"
    return m.group(0)


def _set_mode(mode: str, gmail: bool = True) -> None:
    with SessionLocal() as s:
        setup_profile(s, send_mode=mode)
        if gmail:
            connect_gmail(s)
        s.commit()


def test_toggle_renders_off_and_on_states(auth_client) -> None:  # type: ignore[no-untyped-def]
    _set_mode("draft_only")
    html = auth_client.get("/").text
    assert 'aria-checked="false"' in _toggle(html) and "Live OFF" in html and "bg-brand-600" in _toggle(html)
    assert 'data-confirm="Turn LIVE mode ON?' in html  # turning ON must be confirmed
    _set_mode("live")
    html = auth_client.get("/").text
    assert 'aria-checked="true"' in _toggle(html) and "Live ON" in html and "bg-emerald-600" in _toggle(html)
    assert 'data-confirm="Turn LIVE mode ON?' not in html  # turning OFF is immediate
    _set_mode("test_self")
    html = auth_client.get("/").text
    assert 'aria-checked="false"' in _toggle(html) and "Test mode" in html and "bg-amber-400" in _toggle(html)


def test_turning_live_on_needs_gmail_and_is_audited(auth_client) -> None:  # type: ignore[no-untyped-def]
    _set_mode("draft_only", gmail=False)
    r = auth_client.post(
        "/settings/send-mode", data={"csrf_token": auth_client.csrf, "mode": "live", "back": "/jobs"}, follow_redirects=True
    )
    assert "Connect Gmail first" in r.text
    with SessionLocal() as s:
        assert get_profile(s).send_mode == "draft_only"
        connect_gmail(s)
        s.commit()
    r = auth_client.post(
        "/settings/send-mode", data={"csrf_token": auth_client.csrf, "mode": "live", "back": "/jobs"}, follow_redirects=True
    )
    assert "Live mode is ON" in r.text and 'aria-checked="true"' in r.text
    with SessionLocal() as s:
        assert get_profile(s).send_mode == "live"
        a = s.scalar(select(AuditLog).where(AuditLog.action == "settings.send_mode_toggle"))
        assert a is not None and a.detail == {"old": "draft_only", "new": "live"}
    r = auth_client.post("/settings/send-mode", data={"csrf_token": auth_client.csrf, "mode": "draft_only"}, follow_redirects=True)
    assert "Live mode is OFF" in r.text and "nothing is sent" in r.text
    with SessionLocal() as s:
        assert get_profile(s).send_mode == "draft_only"


def test_toggle_route_validation_and_safe_redirect(auth_client) -> None:  # type: ignore[no-untyped-def]
    _set_mode("draft_only")
    assert auth_client.post("/settings/send-mode", data={"csrf_token": auth_client.csrf, "mode": "test_self"}).status_code == 400
    assert auth_client.post("/settings/send-mode", data={"mode": "live"}).status_code == 403  # CSRF
    for evil in ("//evil.example.org", "https://evil.example.org", "/\\evil"):
        r = auth_client.post(
            "/settings/send-mode", data={"csrf_token": auth_client.csrf, "mode": "live", "back": evil}, follow_redirects=False
        )
        assert r.headers["location"] == "/settings#sending", evil
        auth_client.post("/settings/send-mode", data={"csrf_token": auth_client.csrf, "mode": "draft_only"})
    r = auth_client.post(
        "/settings/send-mode",
        data={"csrf_token": auth_client.csrf, "mode": "live", "back": "/tracking?status=sent"},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/tracking?status=sent"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("/jobs?q=a", "/jobs?q=a"), ("//x.org", "/d"), ("https://x.org", "/d"), ("", "/d"), (None, "/d"), ("/a\nb", "/d"), ("/a\\b", "/d")],
)
def test_safe_back(value, expected) -> None:  # type: ignore[no-untyped-def]
    assert safe_back(value, "/d") == expected


def test_other_back_redirects_are_safe(auth_client) -> None:  # type: ignore[no-untyped-def]
    _set_mode("draft_only")
    with SessionLocal() as s:
        j = JobPosting(
            title="Dev", company="Acme", job_url="https://a.example.org/1", canonical_url="https://a.example.org/1", dedup_key="k"
        )
        s.add(j)
        s.commit()
        jid = j.id
    r = auth_client.post(
        f"/jobs/{jid}/status",
        data={"csrf_token": auth_client.csrf, "status": "Saved", "back": "//evil.example.org"},
        follow_redirects=False,
    )
    assert r.headers["location"] == f"/jobs/{jid}"


# ---------------------------------------------------------------- suggestions service


def test_positions_mix_your_data_first_then_common_roles_without_duplicates(db) -> None:  # type: ignore[no-untyped-def]
    db.add(
        JobPosting(
            title="Rust Platform Engineer",
            company="Acme",
            job_url="https://a.example.org/1",
            canonical_url="https://a.example.org/1",
            dedup_key="a",
        )
    )
    db.add(
        JobPosting(
            title="full stack developer",
            company="Acme",
            job_url="https://a.example.org/2",
            canonical_url="https://a.example.org/2",
            dedup_key="b",
        )
    )
    db.commit()
    got = suggestions.get(db, "positions")
    assert got.index("Rust Platform Engineer") < got.index("Backend Developer")  # your own jobs come first
    assert [g.lower() for g in got].count("full stack developer") == 1  # case-insensitive de-dup
    assert len(got) >= 50 and "Python Developer" in got


def test_companies_emails_skills_locations_education(db) -> None:  # type: ignore[no-untyped-def]
    p = setup_profile(db, skills=["Zig", "Python"])
    p.preferred_locations = ["Goa"]
    p.education = "B.Tech in Robotics"
    db.add(Company(name="Orbit Labs", norm_name="orbit labs", domain="orbit.example.org"))
    db.add(Contact(email="talent@orbit.example.org", company="Orbit Labs"))
    db.commit()
    assert suggestions.get(db, "companies")[0] == "Orbit Labs" and "Infosys" in suggestions.get(db, "companies")
    assert suggestions.get(db, "domains") == ["orbit.example.org"]
    assert suggestions.get(db, "emails") == ["talent@orbit.example.org"]
    assert suggestions.get(db, "skills")[:2] == ["Zig", "Python"] and "Django" in suggestions.get(db, "skills")
    assert suggestions.get(db, "locations")[0] == "Goa" and "Pune" in suggestions.get(db, "locations")
    assert suggestions.get(db, "education")[0] == "B.Tech in Robotics"
    for key in suggestions.KEYS:
        assert isinstance(suggestions.get(db, key), list)
    with pytest.raises(KeyError):
        suggestions.get(db, "nope")


def test_datalist_html_is_escaped(db) -> None:  # type: ignore[no-untyped-def]
    db.add(Company(name='"><script>alert(1)</script>', norm_name="x", domain="x.example.org"))
    db.commit()
    html = str(suggestions.datalist_html(db, "companies"))
    assert "<script>" not in html and "&lt;script&gt;" in html and html.startswith('<datalist id="sg-companies">')


# ---------------------------------------------------------------- pages


def test_pages_render_with_suggestion_lists(auth_client) -> None:  # type: ignore[no-untyped-def]
    _set_mode("draft_only")
    for url in (
        "/outreach",
        "/settings",
        "/onboarding",
        "/companies",
        "/jobs/new",
        "/applications/new",
        "/contacts",
        "/tracking",
        "/followups",
        "/followups?tab=pending",
    ):
        r = auth_client.get(url)
        assert r.status_code == 200, url
        used = set(re.findall(r'data-suggest="(sg-[a-z-]+)"', r.text))
        defined = set(re.findall(r'<datalist id="(sg-[a-z-]+)"', r.text))
        assert used and used <= defined, (url, used - defined)  # every field points at a list that exists on the page
        assert len(re.findall(r'<datalist id="(sg-[a-z-]+)"', r.text)) == len(defined), f"duplicate datalist ids on {url}"


def test_outreach_fields_have_suggestions(auth_client) -> None:  # type: ignore[no-untyped-def]
    _set_mode("draft_only")
    html = auth_client.get("/outreach").text
    assert '<option value="Full Stack Developer">' in html
    assert (
        'data-suggest="sg-positions"' in html and html.count('data-suggest="sg-positions"') >= 2
    )  # the row and the "Add position" template
    assert re.search(r'<textarea[^>]*data-suggest="sg-emails" data-suggest-multi="space"', html)
    assert 'data-suggest="sg-companies"' in html and 'data-suggest="sg-domains"' in html and 'data-suggest="sg-provenance"' in html


def test_settings_lists_are_multi_value(auth_client) -> None:  # type: ignore[no-untyped-def]
    _set_mode("draft_only")
    html = auth_client.get("/settings").text
    for key in ("sg-skills", "sg-locations", "sg-include-keywords", "sg-exclude-keywords"):
        assert re.search(rf'data-suggest="{key}" data-suggest-multi="comma"', html), key


def test_widget_assets_are_shipped() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "app" / "static"
    js = (root / "js" / "app.js").read_text()
    assert "[data-suggest]" in js and "var MAX = 8;" in js and "aria-activedescendant" in js
    css = (root / "css" / "suggest.css").read_text()
    assert ".suggest-popup" in css and "rgb(var(--c-surface))" in css  # themed with tokens, so dark mode works
