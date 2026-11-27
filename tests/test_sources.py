"""Source adapters (saved fixtures), robots.txt policy, rate limits, and the discovery pipeline."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from app.models import JobPosting, JobSource, SourceRun
from app.services.discovery import run_source
from app.sources.base import PoliteHttp, RateLimited, RobotsDisallowed, get_adapter
from tests.conftest import fixture_text, setup_profile


def http_with(handler) -> PoliteHttp:  # type: ignore[no-untyped-def]
    return PoliteHttp(min_interval=0, timeout=5, transport=httpx.MockTransport(handler), sleep=lambda s: None)


# ---------------------------------------------------------------- parsing


def test_greenhouse_parse() -> None:
    jobs = get_adapter("greenhouse").parse(fixture_text("greenhouse.json"), {"board_token": "acme"}, "https://x")
    assert len(jobs) == 5
    j = jobs[0]
    assert j.title == "Software Engineer - New Grad"
    assert j.company == "Acme Corp"
    assert j.location == "Bengaluru, India"
    assert "freshers" in j.description and "<" not in j.description  # double-escaped HTML decoded and stripped
    assert j.posted_at is not None and j.posted_at.year == 2026
    assert jobs[1].company == "Acme"  # falls back to board token


def test_lever_parse() -> None:
    jobs = get_adapter("lever").parse(fixture_text("lever.json"), {"company": "beta", "company_name": "Beta"}, "https://x")
    assert [j.work_mode for j in jobs] == ["remote", "onsite"]
    assert "Python" in jobs[0].description and "Git" in jobs[0].description
    assert jobs[0].apply_url.endswith("/apply")
    assert "INR" in jobs[0].salary


def test_ashby_parse_skips_unlisted() -> None:
    jobs = get_adapter("ashby").parse(fixture_text("ashby.json"), {"board": "gamma"}, "https://x")
    assert [j.external_id for j in jobs] == ["x1", "x2"]
    assert jobs[0].work_mode == "remote" and "India" in jobs[0].location
    assert jobs[0].salary == "INR 6L – 9L"


def test_smartrecruiters_parse_and_detail() -> None:
    adapter = get_adapter("smartrecruiters")
    jobs = adapter.parse(fixture_text("smartrecruiters.json"), {"company_id": "DeltaTech"}, "https://x")
    assert jobs[0].job_url == "https://jobs.smartrecruiters.com/DeltaTech/744000"
    assert jobs[0].description == ""

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.smartrecruiters.com"
        return httpx.Response(200, text=fixture_text("smartrecruiters_detail.json"))

    with http_with(handler) as http:
        enriched = adapter.fetch_detail(http, jobs[0], {})
    assert "fresher" in enriched.description and enriched.apply_url.endswith("/apply")


def test_remotive_parse() -> None:
    jobs = get_adapter("remotive").parse(fixture_text("remotive.json"), {}, "https://x")
    assert jobs[0].location == "Remote (Worldwide)" and jobs[1].location == "Remote (USA Only)"


def test_rss_parse_company_colon_title() -> None:
    jobs = get_adapter("rss").parse(
        fixture_text("feed.rss"),
        {"feed_url": "https://feeds.example.org/jobs.rss", "title_format": "company_colon_title"},
        "https://feeds.example.org/jobs.rss",
    )
    assert jobs[0].company == "Omega Labs" and jobs[0].title == "Junior Web Developer"
    assert jobs[0].posted_at is not None


def test_careers_page_jsonld() -> None:
    jobs = get_adapter("careers_page").parse(
        fixture_text("careers_page.html"), {"page_url": "https://kappa.example.org/careers"}, "https://kappa.example.org/careers"
    )
    assert len(jobs) == 2
    assert jobs[0].job_url == "https://kappa.example.org/careers/k-77"
    assert "Noida" in jobs[0].location and "INR" in jobs[0].salary
    assert jobs[1].work_mode == "remote" and "India" in jobs[1].location
    assert jobs[1].closes_at is not None


def test_careers_page_without_structured_data_errors() -> None:
    from app.sources.base import ParseError

    with pytest.raises(ParseError):
        get_adapter("careers_page").parse("<html><body>No data</body></html>", {}, "https://x")


def test_no_scraping_adapters_for_restricted_sites() -> None:
    from app.sources.base import all_adapters

    names = " ".join(a.adapter_type + a.label for a in all_adapters()).lower()
    for banned in ("linkedin", "indeed", "naukri", "glassdoor"):
        assert banned not in names


# ---------------------------------------------------------------- robots / rate limits


def test_robots_disallow_blocks_fetch() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /jobs\n")
        raise AssertionError("must not fetch disallowed URL")

    with http_with(handler) as http, pytest.raises(RobotsDisallowed):
        http.get("https://site.example.org/jobs/feed.rss", check_robots=True)


def test_robots_404_allows_and_5xx_disallows() -> None:
    def ok404(req: httpx.Request) -> httpx.Response:
        return httpx.Response(404) if req.url.path == "/robots.txt" else httpx.Response(200, text="ok")

    with http_with(ok404) as http:
        assert http.get("https://a.example.org/feed", check_robots=True).text == "ok"

    def err503(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    with http_with(err503) as http, pytest.raises(RobotsDisallowed):
        http.get("https://b.example.org/feed", check_robots=True)


def test_crawl_delay_respected() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nCrawl-delay: 9\nAllow: /\n")
        return httpx.Response(200, text="ok")

    with http_with(handler) as http:
        http.get("https://c.example.org/feed", check_robots=True)
        assert http.min_interval == 9


def test_rate_limited_raises_without_retry() -> None:
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "7200"})

    with http_with(handler) as http, pytest.raises(RateLimited) as exc:
        http.get("https://api.example.org/jobs", check_robots=False)
    assert exc.value.retry_after_seconds == 7200 and len(calls) == 1


def _source(db, adapter="greenhouse", config=None, url="https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true") -> JobSource:  # type: ignore[no-untyped-def]
    s = JobSource(name="Acme", adapter_type=adapter, source_url=url, config=config or {"board_token": "acme", "company_name": "Acme Corp"})
    db.add(s)
    db.commit()
    return s


def test_run_source_pauses_on_robots_disallow(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    src = _source(db, "rss", {"feed_url": "https://feeds.example.org/jobs.rss"}, "https://feeds.example.org/jobs.rss")

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="User-agent: *\nDisallow: /\n")

    run = run_source(db, src, http_factory=lambda s: http_with(handler))
    db.refresh(src)
    assert run.status == "error" and src.paused and src.robots_policy == "disallowed"
    assert "robots" in src.pause_reason.lower()
    # paused sources are skipped
    assert run_source(db, src, http_factory=lambda s: http_with(handler)).status == "skipped"


def test_auto_pause_after_repeated_failures(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    src = _source(db)

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    for _ in range(5):
        src.next_run_at = None
        run_source(db, src, http_factory=lambda s: http_with(handler))
    db.refresh(src)
    assert src.paused and src.consecutive_failures == 5


# ---------------------------------------------------------------- pipeline


def test_discovery_pipeline_filters_scores_and_extracts_email(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db, skills=["Python", "Django", "SQL"])
    src = _source(db)
    payload = fixture_text("greenhouse.json")

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=payload)

    run = run_source(db, src, http_factory=lambda s: http_with(handler))
    assert run.status == "success", run.error
    assert run.fetched == 5 and run.new == 1 and run.filtered == 4
    reasons = run.filter_reasons
    assert reasons.get("Senior / lead title") == 1
    assert reasons.get("Non-technical role") == 1
    assert reasons.get("Requires too much experience") == 1
    assert reasons.get("Location outside preferences") == 1
    job = db.scalar(select(JobPosting))
    assert job.canonical_url == "https://boards.greenhouse.io/acme/jobs/101"  # gh_src stripped
    assert job.fresher_eligible is True
    assert job.recruitment_email == "careers@acme.example.org"
    assert job.recruitment_email_source_url.startswith("https://boards.greenhouse.io/")
    factors = {r["factor"]: r for r in job.relevance_reasons}
    assert factors["Role match"]["points"] == 30
    assert factors["Skills overlap"]["points"] > 0
    assert 0 < job.relevance_score <= 100

    # second run: same job is updated, not duplicated
    src.next_run_at = None
    run2 = run_source(db, src, http_factory=lambda s: http_with(handler))
    assert run2.new == 0 and run2.updated == 1
    assert db.query(JobPosting).count() == 1


def test_complete_listing_marks_missing_jobs_expired(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    src = _source(db)
    full = fixture_text("greenhouse.json")
    state = {"payload": full}

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=state["payload"])

    run_source(db, src, http_factory=lambda s: http_with(handler))
    import json

    data = json.loads(full)
    data["jobs"] = data["jobs"][1:]  # job 101 removed from the board
    state["payload"] = json.dumps(data)
    run = run_source(db, src, http_factory=lambda s: http_with(handler))
    assert run.expired == 1
    assert db.scalar(select(JobPosting)).status == "Expired"


def test_no_fabrication_when_sources_return_nothing(db) -> None:  # type: ignore[no-untyped-def]
    from app.services.discovery import leads_today

    setup_profile(db)
    src = _source(db)
    run_source(db, src, http_factory=lambda s: http_with(lambda r: httpx.Response(200, text='{"jobs": []}')))
    assert leads_today(db) == 0 and db.query(JobPosting).count() == 0
    assert db.scalar(select(SourceRun)).new == 0
