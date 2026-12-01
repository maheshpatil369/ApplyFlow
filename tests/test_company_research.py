"""Company research (official pages only), careers/ATS discovery, SSRF protection and role matching. No network."""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.models import Company, JobPosting, JobSource
from app.services.company_research import (
    ResearchError,
    detect_ats,
    find_or_create_company,
    normalize_domain,
    parse_page,
    research_company,
)
from app.services.matching import match_job, rank
from app.services.safe_http import SafeHttp, UnsafeDestination, is_public_ip, validate_url
from app.sources.base import PoliteHttp, RobotsDisallowed
from tests.conftest import fixture_text, setup_profile, store_resume_fixture

PUBLIC = {"acme.example.org": ["93.184.216.34"], "www.acme.example.org": ["93.184.216.34"], "careers.acme.example.org": ["93.184.216.34"]}

HOME = """<!doctype html><html><head><title>Acme | Home</title>
<meta name="description" content="Acme builds developer tools for payments teams.">
<meta property="og:site_name" content="Acme Corp">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Organization","name":"Acme Corp",
 "description":"Acme builds developer tools for payments teams.","numberOfEmployees":{"@type":"QuantitativeValue","minValue":51,"maxValue":200}}</script>
</head><body><nav><a href="/products/gateway">Payment Gateway</a><a href="/products/ledger">Ledger API</a><a href="/blog">Blog</a>
<a href="/careers">Careers</a></nav><p>We use Python, Django and React.</p></body></html>"""
CAREERS = """<html><body><h1>Join us</h1><a href="https://boards.greenhouse.io/acme">See open roles</a>
<p>Our engineers work with Python, PostgreSQL and Kubernetes.</p></body></html>"""


def _resolver(host: str) -> list[str]:
    return PUBLIC.get(host, ["10.0.0.5"])


def _site(routes: dict[str, httpx.Response]):  # type: ignore[no-untyped-def]
    def handler(req: httpx.Request) -> httpx.Response:
        key = f"{req.url.host}{req.url.path}"
        return routes.get(key, httpx.Response(404, text="not found"))

    return handler


def _http(routes: dict[str, httpx.Response]) -> SafeHttp:
    return SafeHttp(transport=httpx.MockTransport(_site(routes)), resolver=_resolver, sleep=lambda _s: None, min_interval=0)


def _ats(payload: str):  # type: ignore[no-untyped-def]
    return lambda: PoliteHttp(
        min_interval=0, transport=httpx.MockTransport(lambda req: httpx.Response(200, text=payload)), sleep=lambda _s: None
    )


# ---------------------------------------------------------------- input / SSRF


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://www.Acme.example.org/about", "acme.example.org"),
        ("acme.example.org", "acme.example.org"),
        ("ACME.EXAMPLE.ORG/", "acme.example.org"),
    ],
)
def test_normalize_domain(raw: str, expected: str) -> None:
    assert normalize_domain(raw) == expected


@pytest.mark.parametrize("bad", ["", "localhost", "10.0.0.1", "intranet.local", "nodot", "exa mple.com", "http://[::1]/"])
def test_normalize_domain_rejects(bad: str) -> None:
    with pytest.raises(ResearchError):
        normalize_domain(bad)


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "::1",
        "fe80::1",
        "0.0.0.0",  # noqa: S104 - an address under test, nothing binds to it
        "::ffff:127.0.0.1",
    ],
)
def test_private_addresses_are_not_public(ip: str) -> None:
    assert not is_public_ip(ip)


def test_validate_url_blocks_unsafe_destinations() -> None:
    assert validate_url("https://acme.example.org/careers", _resolver) == "acme.example.org"
    for url in (
        "http://169.254.169.254/latest/meta-data",
        "https://internal.example.org/",  # resolves to 10.0.0.5
        "https://acme.example.org:8443/",
        "ftp://acme.example.org/",
        "https://user:pw@acme.example.org/",
        "http://localhost/",
    ):
        with pytest.raises(UnsafeDestination):
            validate_url(url, _resolver)


def test_redirect_to_private_network_is_refused() -> None:
    routes = {
        "acme.example.org/robots.txt": httpx.Response(404),
        "acme.example.org/": httpx.Response(302, headers={"location": "http://169.254.169.254/latest/"}),
    }
    with _http(routes) as http, pytest.raises(UnsafeDestination):
        http.get("https://acme.example.org/")


def test_robots_disallow_is_respected() -> None:
    routes = {"acme.example.org/robots.txt": httpx.Response(200, text="User-agent: *\nDisallow: /")}
    with _http(routes) as http, pytest.raises(RobotsDisallowed):
        http.get("https://acme.example.org/")


def test_oversized_page_is_refused() -> None:
    routes = {"acme.example.org/robots.txt": httpx.Response(404), "acme.example.org/": httpx.Response(200, text="x" * 5000)}
    http = SafeHttp(transport=httpx.MockTransport(_site(routes)), resolver=_resolver, sleep=lambda _s: None, max_bytes=1000)
    with http, pytest.raises(Exception, match="too large"):
        http.get("https://acme.example.org/")


# ---------------------------------------------------------------- parsing


def test_detect_ats_variants() -> None:
    html = """<a href="https://jobs.lever.co/acme-inc">jobs</a><script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>
    <iframe src="https://jobs.ashbyhq.com/acme"></iframe><a href="https://careers.smartrecruiters.com/AcmeCorp">x</a>"""
    found = detect_ats(html, [])
    assert (
        ("greenhouse", "acme") in found
        and ("lever", "acme-inc") in found
        and ("ashby", "acme") in found
        and ("smartrecruiters", "AcmeCorp") in found
    )
    assert not any(i == "embed" for _, i in found)


def test_parse_page_reads_organization_data() -> None:
    page = parse_page(HOME, "https://acme.example.org/")
    assert page.organization["name"] == "Acme Corp" and page.description.startswith("Acme builds")
    assert ("https://acme.example.org/careers", "Careers") in page.links


# ---------------------------------------------------------------- research end-to-end


def test_research_with_greenhouse_board(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    company = find_or_create_company(db, "", "acme.example.org")
    db.commit()
    routes = {
        "acme.example.org/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /"),
        "acme.example.org/": httpx.Response(200, text=HOME, headers={"content-type": "text/html"}),
        "acme.example.org/careers": httpx.Response(200, text=CAREERS, headers={"content-type": "text/html"}),
    }
    payload = fixture_text("greenhouse.json")
    report = research_company(db, company, http_factory=lambda: _http(routes), ats_http_factory=_ats(payload))
    db.refresh(company)
    assert company.name == "Acme Corp" and company.research_status == "done"
    assert company.description.startswith("Acme builds") and company.company_size == "51–200 employees"
    assert company.products == "Payment Gateway, Ledger API"
    assert {"Python", "PostgreSQL", "Kubernetes"} <= set(company.tech_focus)
    assert company.careers_url == "https://acme.example.org/careers"
    assert (company.ats_type, company.ats_identifier) == ("greenhouse", "acme")
    assert company.research_sources["description"] == "https://acme.example.org/"
    jobs = db.scalars(select(JobPosting).where(JobPosting.company_id == company.id)).all()
    assert len(jobs) == len(json.loads(payload)["jobs"]) == report.jobs_found
    assert all(j.apply_url.startswith("http") for j in jobs)
    # the board is followed by daily discovery
    src = db.get(JobSource, company.source_id)
    assert src is not None and src.adapter_type == "greenhouse"


def test_research_with_jsonld_careers_page_and_no_ats(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    company = find_or_create_company(db, "Kappa Software", "acme.example.org")
    db.commit()
    routes = {
        "acme.example.org/robots.txt": httpx.Response(404),
        "acme.example.org/": httpx.Response(200, text="<html><title>Kappa</title><a href='/jobs'>Jobs</a></html>"),
        "acme.example.org/jobs": httpx.Response(200, text=fixture_text("careers_page.html")),
    }
    report = research_company(db, company, http_factory=lambda: _http(routes), ats_http_factory=_ats("{}"))
    assert report.jobs_found >= 1 and company.ats_type == ""
    assert any("structured schema.org" in line for line in company.research_log)


def test_research_reports_honestly_when_nothing_is_published(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    company = find_or_create_company(db, "", "acme.example.org")
    db.commit()
    routes = {
        "acme.example.org/robots.txt": httpx.Response(404),
        "acme.example.org/": httpx.Response(200, text="<html><title>Acme</title></html>"),
    }
    report = research_company(db, company, http_factory=lambda: _http(routes), ats_http_factory=_ats("{}"))
    assert report.jobs_found == 0 and company.careers_url == "" and company.description == ""
    assert db.scalar(select(JobPosting.id)) is None


def test_research_of_private_domain_fails_safely(db) -> None:  # type: ignore[no-untyped-def]
    company = Company(name="Evil", norm_name="evil", domain="internal.example.org")
    db.add(company)
    db.commit()
    research_company(db, company, http_factory=lambda: _http({}), ats_http_factory=_ats("{}"))
    assert company.research_status == "failed" and "private" in company.research_error


# ---------------------------------------------------------------- matching


def test_match_scores_are_transparent_and_ranked(db) -> None:  # type: ignore[no-untyped-def]
    profile = setup_profile(db, skills=["Python", "Django", "PostgreSQL"])
    be = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer"])
    fe = store_resume_fixture(db, "resume_frontend.pdf", "Frontend", ["frontend developer"])
    company = find_or_create_company(db, "Acme", "acme.example.org")
    backend = JobPosting(
        title="Backend Developer",
        company="Acme",
        location="Bengaluru, India",
        description="Freshers welcome. Python, Django, PostgreSQL, Docker.",
        job_url="https://x.example.org/1",
        canonical_url="https://x.example.org/1",
        dedup_key="a",
        skills=["Python", "Django", "PostgreSQL", "Docker"],
        company_id=company.id,
    )
    sales = JobPosting(
        title="Senior Sales Manager",
        company="Acme",
        location="New York",
        description="10+ years experience in sales.",
        job_url="https://x.example.org/2",
        canonical_url="https://x.example.org/2",
        dedup_key="b",
        skills=[],
        company_id=company.id,
    )
    db.add_all([backend, sales])
    db.flush()
    m_back = match_job(profile, [be, fe], backend.title, backend)
    m_sales = match_job(profile, [be, fe], sales.title, sales)
    comps = {c.key: c for c in m_back.components}
    assert comps["skills"].percent == 100 and comps["experience"].percent == 100 and comps["role"].percent == 100
    assert comps["projects"].percent is not None and comps["projects"].percent > 0
    assert m_back.resume["recommended_id"] == be.id
    assert {c.key: c for c in m_sales.components}["skills"].percent is None  # no data -> not guessed
    ranked = rank([m_sales, m_back])
    assert ranked[0].title == "Backend Developer" and ranked[0].rank == "Best match" and ranked[1].overall < ranked[0].overall
