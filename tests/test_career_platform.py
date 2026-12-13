"""Features merged from Job Alert and the new career-platform modules: enterprise job sources, company directory,
referral finder, message studio, LinkedIn contacts, application stages and interview prep."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import utcnow
from app.models import (
    Application,
    ApplicationEvent,
    Contact,
    ContactJob,
    Interview,
    InterviewQuestion,
    JobPosting,
    JobSource,
    OutreachMessage,
)
from app.services.common import set_stage
from app.services.discovery import run_source
from app.services.drafts import DraftError, create_draft
from app.services.messages import CONNECTION_LIMIT, Facts, gather_facts, generate
from app.services.referrals import college_of, referral_links
from app.sources.base import PoliteHttp, get_adapter
from app.sources.detect import detect_source, find_in_directory, load_directory
from app.sources.enterprise import parse_workday_url, workday_days
from tests.conftest import default_template, make_app, setup_profile


def http_with(handler) -> PoliteHttp:  # type: ignore[no-untyped-def]
    return PoliteHttp(min_interval=0, timeout=5, transport=httpx.MockTransport(handler), sleep=lambda s: None)


def post(client, url: str, data: dict[str, Any] | None = None, **kw: Any):  # type: ignore[no-untyped-def]
    return client.post(url, data={"csrf_token": client.csrf, **(data or {})}, follow_redirects=False, **kw)


def add_job(db, title: str = "Software Engineer", company: str = "Acme", skills: list[str] | None = None) -> JobPosting:  # type: ignore[no-untyped-def]
    url = f"https://jobs.example.org/{company}/{title}".replace(" ", "-")
    j = JobPosting(
        title=title,
        company=company,
        norm_company=company.lower(),
        job_url=url,
        canonical_url=url,
        dedup_key=url[-60:],
        skills=skills or ["Python", "SQL"],
        relevance_score=70,
    )
    db.add(j)
    db.commit()
    return j


# ---------------------------------------------------------------- enterprise sources (ported from Job Alert)


WORKDAY_PAGE = {
    "total": 2,
    "jobPostings": [
        {
            "title": "Software Engineer, New College Grad",
            "externalPath": "/job/Bangalore/SWE_JR1",
            "locationsText": "India, Bengaluru",
            "postedOn": "Posted Today",
        },
        {
            "title": "Senior Architect",
            "externalPath": "/job/Pune/Arch_JR2",
            "locationsText": "2 Locations",
            "postedOn": "Posted 3 Days Ago",
        },
        {"title": "", "externalPath": "/job/x"},
    ],
}


def test_workday_helpers() -> None:
    assert workday_days("Posted Today") == 0
    assert workday_days("Posted Yesterday") == 1
    assert workday_days("Posted 30+ Days Ago") == 30
    assert workday_days("") is None
    loc = parse_workday_url("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/x")
    assert loc["api"] == "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite"
    assert loc["web"] == "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
    with pytest.raises(ValueError):
        parse_workday_url("https://example.com/careers")


def test_workday_fetch_posts_json_respects_robots_and_parses() -> None:
    seen: list[tuple[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path))
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        assert req.method == "POST" and req.url.path.endswith("/jobs")
        assert json.loads(req.content)["limit"] == 20
        return httpx.Response(200, json=WORKDAY_PAGE)

    adapter = get_adapter("workday")
    http = http_with(handler)
    jobs = adapter.fetch(http, {"careers_url": "https://acme.wd1.myworkdayjobs.com/External", "company_name": "Acme"})
    assert http.min_interval >= 4.0  # never faster than Job Alert's WORKDAY_GAP
    assert seen[0] == ("GET", "/robots.txt")
    assert len([s for s in seen if s[0] == "POST"]) == 1  # fewer than 20 postings -> no second page
    assert [j.title for j in jobs] == ["Software Engineer, New College Grad", "Senior Architect"]
    assert jobs[0].job_url == "https://acme.wd1.myworkdayjobs.com/External/job/Bangalore/SWE_JR1"
    assert jobs[0].company == "Acme" and jobs[0].posted_at is not None
    assert (utcnow() - jobs[1].posted_at).days == 3  # type: ignore[operator]


def test_workday_robots_disallow_stops_before_any_post() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /wday/\n")
        raise AssertionError("must not request the job list")

    from app.sources.base import RobotsDisallowed

    with pytest.raises(RobotsDisallowed):
        get_adapter("workday").fetch(http_with(handler), {"careers_url": "https://acme.wd1.myworkdayjobs.com/External"})


def test_workday_source_runs_through_discovery_pipeline(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    src = JobSource(
        name="Acme",
        adapter_type="workday",
        source_url="https://acme.wd1.myworkdayjobs.com/External",
        config={"careers_url": "https://acme.wd1.myworkdayjobs.com/External", "company_name": "Acme", "max_details": "0"},
    )
    db.add(src)
    db.commit()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, json=WORKDAY_PAGE)

    run = run_source(db, src, http_factory=lambda s: http_with(handler))
    assert run.status == "success", run.error
    titles = {j.title for j in db.scalars(select(JobPosting)).all()}
    assert "Software Engineer, New College Grad" in titles
    # running again finds the same jobs as duplicates, not new ones
    run2 = run_source(db, src, http_factory=lambda s: http_with(handler))
    assert run2.new == 0


def test_oracle_amazon_google_parse() -> None:
    oracle = {
        "items": [
            {
                "requisitionList": [
                    {
                        "Id": "123",
                        "Title": "Software Engineer",
                        "PostedDate": "2026-12-10",
                        "PrimaryLocation": "Bengaluru, India",
                        "secondaryLocations": [{"Name": "Hyderabad, India"}],
                        "ShortDescriptionStr": "Build things",
                    }
                ]
            }
        ]
    }
    cfg = {"careers_url": "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001", "company_name": "JPMorgan Chase"}
    o = get_adapter("oracle").parse(json.dumps(oracle), cfg, "x")
    assert o[0].job_url == "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/123"
    assert o[0].location == "Bengaluru, India | Hyderabad, India" and o[0].company == "JPMorgan Chase"
    assert get_adapter("oracle").validate_config({"careers_url": "https://example.com"})

    amazon = {
        "jobs": [
            {
                "id_icims": "999",
                "title": "SDE I",
                "posted_date": "December  1, 2026",
                "normalized_location": "Hyderabad, IND",
                "job_path": "/en/jobs/999/sde-i",
            }
        ]
    }
    a = get_adapter("amazon").parse(json.dumps(amazon), {}, "x")
    assert a[0].job_url == "https://www.amazon.jobs/en/jobs/999/sde-i" and a[0].posted_at.day == 1  # type: ignore[union-attr]

    rows = [
        ["111", "Software Engineer III", None, None, None, None, None, None, None, [["Bengaluru, India"]], None, None, None, [1765000000]]
    ]
    page = "<script>AF_initDataCallback({key: 'ds:1', hash: '2', data:" + json.dumps([rows]) + ", sideChannel: {}});</script>"
    g = get_adapter("google").parse(page, {}, "x")
    assert g[0].title == "Software Engineer III" and g[0].location == "Bengaluru, India"
    assert g[0].job_url.endswith("/111-software-engineer-iii")
    from app.sources.base import FetchError

    with pytest.raises(FetchError):  # page format changed -> clear error, no guessing
        get_adapter("google").parse("<html></html>", {}, "x")


# ---------------------------------------------------------------- link detection & company directory


@pytest.mark.parametrize(
    ("url", "adapter"),
    [
        ("https://boards.greenhouse.io/stripe/jobs/123", "greenhouse"),
        ("https://job-boards.greenhouse.io/embed/job_board?for=figma", "greenhouse"),
        ("https://jobs.lever.co/acme/abc-123", "lever"),
        ("https://jobs.ashbyhq.com/notion/xyz", "ashby"),
        ("https://jobs.smartrecruiters.com/Visa/1234", "smartrecruiters"),
        ("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/x", "workday"),
        ("https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/1", "oracle"),
        ("https://www.amazon.jobs/en/jobs/1", "amazon"),
        ("https://www.google.com/about/careers/applications/jobs/results/1", "google"),
    ],
)
def test_detect_source(url: str, adapter: str) -> None:
    t, cfg = detect_source(url, "X")
    assert t == adapter
    assert get_adapter(t).validate_config(cfg) == []


def test_detect_source_rejects_unsupported() -> None:
    with pytest.raises(ValueError, match="isn't supported"):
        detect_source("https://www.linkedin.com/jobs/view/1")


def test_company_directory_shared_with_job_alert() -> None:
    companies = load_directory()
    assert len(companies) > 100
    nvidia = find_in_directory("nvidia")
    assert nvidia is not None and nvidia.platforms == ["workday"]
    assert find_in_directory("AWS").name == "Amazon"  # type: ignore[union-attr]
    for c in companies:  # every listed board URL is understood by an adapter
        for url in c.urls:
            detect_source(url, c.name)


def test_directory_and_link_ui(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    assert "NVIDIA" in auth_client.get("/sources/directory?q=nvidia").text
    r = post(auth_client, "/sources/directory", {"name": ["NVIDIA", "Dell"]})
    assert r.status_code == 303
    srcs = db.scalars(select(JobSource)).all()
    assert [s.adapter_type for s in srcs] == ["workday"]
    assert srcs[0].robots_policy == "checked each run" and srcs[0].rate_limit_seconds >= 4
    # watching again doesn't duplicate
    post(auth_client, "/sources/directory", {"name": "NVIDIA"})
    assert len(db.scalars(select(JobSource)).all()) == 1
    r = post(auth_client, "/sources/from-link", {"url": "https://jobs.lever.co/acme/123", "company_name": "Acme"})
    assert r.status_code == 303 and r.headers["location"].startswith("/sources/")
    assert db.scalar(select(JobSource).where(JobSource.adapter_type == "lever")) is not None
    r = post(auth_client, "/sources/from-link", {"url": "https://example.org/careers"})
    assert r.headers["location"] == "/sources"


# ---------------------------------------------------------------- referral finder


def test_referral_links_are_linkedin_searches_only(db) -> None:  # type: ignore[no-untyped-def]
    p = setup_profile(db)
    p.education = "B.Tech CSE, XYZ Institute of Technology"
    assert college_of(p) == "XYZ Institute of Technology"
    links = referral_links("Stripe", "backend engineer", p)
    assert [lnk.key for lnk in links] == ["alumni", "role", "senior", "recruiter", "hr"]
    assert all(lnk.url.startswith("https://www.linkedin.com/search/results/people/?keywords=") for lnk in links)
    assert "XYZ%20Institute" in links[0].url and "Stripe" in links[0].url
    p.education = ""
    assert [lnk.key for lnk in referral_links("Stripe", "", p)] == ["role", "senior", "recruiter", "hr"]
    assert referral_links("", "x", p) == []


def test_referral_page_and_save_linkedin_contact(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    job = add_job(db, company="Stripe")
    html = auth_client.get(f"/referrals?job_id={job.id}").text
    assert 'rel="noopener noreferrer"' in html and "linkedin.com/search/results/people" in html
    r = post(
        auth_client,
        "/contacts/new",
        {
            "name": "Rahul Mehta",
            "title": "Senior Engineer",
            "linkedin_url": "linkedin.com/in/rahul",
            "company": "Stripe",
            "job_id": job.id,
            "back": f"/referrals?job_id={job.id}",
        },
    )
    assert r.headers["location"] == f"/referrals?job_id={job.id}"
    c = db.scalar(select(Contact).where(Contact.name == "Rahul Mehta"))
    assert c is not None and c.email is None and c.linkedin_url == "https://linkedin.com/in/rahul"
    assert c.source_type == "linkedin" and db.get(ContactJob, (c.id, job.id)) is not None
    assert "Rahul Mehta" in auth_client.get(f"/referrals?job_id={job.id}").text
    assert "Rahul Mehta" in auth_client.get(f"/jobs/{job.id}").text
    assert auth_client.get(f"/contacts/{c.id}").status_code == 200
    assert auth_client.get("/contacts").status_code == 200
    # same LinkedIn URL is not saved twice
    post(auth_client, "/contacts/new", {"name": "Rahul", "linkedin_url": "https://linkedin.com/in/rahul"})
    assert len(db.scalars(select(Contact)).all()) == 1


def test_contact_requires_email_or_linkedin_and_rejects_other_sites(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    post(auth_client, "/contacts/new", {"name": "Nobody"})
    post(auth_client, "/contacts/new", {"name": "Evil", "linkedin_url": "https://evil.example/in/x"})
    post(auth_client, "/contacts/new", {"name": "Tricky", "linkedin_url": "https://linkedin.com.evil.example/in/x"})
    assert db.scalars(select(Contact)).all() == []


def test_email_draft_refused_for_linkedin_only_contact(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    c = Contact(name="Rahul", linkedin_url="https://www.linkedin.com/in/rahul")
    db.add(c)
    db.flush()
    app = make_app(db)
    with pytest.raises(DraftError, match="no email"):
        create_draft(db, app, c, default_template(db))


def test_contact_status_update_and_dnc_sync(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    c = Contact(name="A", linkedin_url="https://www.linkedin.com/in/a")
    db.add(c)
    db.commit()
    post(auth_client, f"/contacts/{c.id}", {"action": "status", "relationship_status": "Connected"})
    db.refresh(c)
    assert c.relationship_status == "Connected" and c.last_contacted_at is not None
    post(auth_client, f"/contacts/{c.id}", {"action": "status", "relationship_status": "Do Not Contact"})
    db.refresh(c)
    assert c.do_not_contact is True
    post(auth_client, f"/contacts/{c.id}", {"action": "undnc"})
    db.refresh(c)
    assert c.do_not_contact is False and c.relationship_status == "Not Contacted"


# ---------------------------------------------------------------- message studio


def test_messages_never_invent_missing_facts() -> None:
    empty = Facts(company="Stripe")
    for kind in ("connection", "referral", "cold", "hr_email", "followup", "alumni"):
        for style in ("professional", "friendly", "short", "formal", "personalized"):
            for v in range(3):
                g = generate(kind, style, empty, v)
                assert g.body and "None" not in g.body and "{" not in g.body, (kind, style, v)
                assert "graduate" not in g.body and "college" not in g.body.lower()
    assert "your name" in generate("referral", "professional", empty).missing


def test_connection_note_fits_linkedin_limit() -> None:
    f = Facts(
        name="Asha " + "Rao" * 20,
        college="An Extremely Long Institute Name Of Engineering And Technology " * 2,
        degree="B.Tech",
        grad_year=2025,
        job_title="Senior Staff Software Development Engineer In Test II",
        company="Some Very Large Multinational Company Private Limited",
        recipient="Rahul",
    )
    for style in ("professional", "friendly", "personalized", "short", "formal"):
        for v in range(3):
            assert len(generate("connection", style, f, v).body) <= CONNECTION_LIMIT


def test_generated_message_uses_profile_resume_job_and_contact(db) -> None:  # type: ignore[no-untyped-def]
    p = setup_profile(db, full_name="Asha Rao", skills=["Python", "SQL", "React"])
    p.education = "B.Tech CSE, XYZ Institute of Technology"
    p.graduation_year = 2025
    job = add_job(db, title="Backend Engineer", company="Stripe", skills=["Python", "Go"])
    c = Contact(name="Rahul Mehta", title="Staff Engineer", company="Stripe", linkedin_url="https://www.linkedin.com/in/r")
    db.add(c)
    db.flush()
    f = gather_facts(db, p, job, c, None)
    body = generate("referral", "professional", f).body
    assert "Hi Rahul," in body and "Asha Rao" in body and "Backend Engineer role at Stripe" in body
    assert "Python" in body and "React" not in body  # skills matched against the job
    assert job.job_url in body
    assert generate("referral", "professional", f, 1).body != body  # regenerate gives new wording


def test_message_studio_save_sent_template(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    job = add_job(db, company="Stripe")
    c = Contact(name="Rahul", company="Stripe", linkedin_url="https://www.linkedin.com/in/r")
    db.add(c)
    db.commit()
    html = auth_client.get(f"/messages?contact_id={c.id}&job_id={job.id}&kind=connection").text
    assert 'data-counter="#m-count"' in html and 'data-limit="300"' in html and 'data-copy-target="#m-body"' in html
    assert "https://www.linkedin.com/in/r" in html
    post(
        auth_client,
        "/messages",
        {"kind": "connection", "body": "Hi Rahul, let's connect.", "contact_id": c.id, "job_id": job.id, "action": "sent"},
    )
    db.refresh(c)
    msg = db.scalar(select(OutreachMessage))
    assert msg is not None and msg.sent_marked_at is not None and msg.company == "Stripe"
    assert c.relationship_status == "Connection Requested"
    post(auth_client, "/messages", {"kind": "referral", "body": "Please refer me.", "contact_id": c.id, "action": "sent"})
    db.refresh(c)
    assert c.relationship_status == "Message Sent"
    c.relationship_status = "Referral Received"
    db.commit()
    post(auth_client, "/messages", {"kind": "followup", "body": "Thanks!", "contact_id": c.id, "action": "sent"})
    db.refresh(c)
    assert c.relationship_status == "Referral Received"  # never downgraded
    post(auth_client, "/messages", {"kind": "alumni", "body": "Hello fellow alum", "action": "template", "template_name": "Alumni short"})
    t = db.scalar(select(OutreachMessage).where(OutreachMessage.is_template.is_(True)))
    assert t is not None and t.template_name == "Alumni short"
    assert "Hello fellow alum" in auth_client.get(f"/messages?template_id={t.id}").text
    assert post(auth_client, "/messages", {"kind": "bogus", "body": "x"}).status_code == 400


# ---------------------------------------------------------------- application stages


def test_stage_changes_are_recorded_and_automatic_ones_only_move_forward(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    app = Application(company="Acme", job_title="SDE")
    db.add(app)
    db.commit()
    assert app.stage == "Interested"
    post(auth_client, f"/applications/{app.id}/stage", {"stage": "Applied"})
    db.refresh(app)
    assert app.stage == "Applied" and app.portal_applied_at is not None
    post(auth_client, f"/applications/{app.id}/stage", {"stage": "Interview"})
    db.refresh(app)
    kinds = [e.detail for e in db.scalars(select(ApplicationEvent).where(ApplicationEvent.kind == "stage")).all()]
    assert kinds == ["Interested → Applied (changed by you)", "Applied → Interview (changed by you)"]
    assert set_stage(db, app, "Applied", "email sent", only_forward=True) is False
    assert app.stage == "Interview"
    assert post(auth_client, f"/applications/{app.id}/stage", {"stage": "Nope"}).status_code == 400
    board = auth_client.get("/applications/board").text
    assert "SDE" in board and "Withdrawn" in board
    assert "SDE" in auth_client.get("/applications?stage=Interview").text
    assert "SDE" not in auth_client.get("/applications?stage=Offer").text


def test_marking_job_applied_sets_stage(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    job = add_job(db)
    post(auth_client, f"/jobs/{job.id}/applied", {"applied_on": "2026-12-01"})
    app = db.scalar(select(Application).where(Application.job_id == job.id))
    assert app is not None and app.stage == "Applied" and app.application_method == "Company website"


def test_application_record_edits_method_resume_contact(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    app = Application(company="Acme", job_title="SDE")
    c = Contact(name="R", linkedin_url="https://www.linkedin.com/in/r")
    db.add_all([app, c])
    db.commit()
    post(auth_client, f"/applications/{app.id}", {"application_method": "Referral", "contact_id": c.id, "resume_id": "", "notes": "n"})
    db.refresh(app)
    assert app.application_method == "Referral" and app.contact_id == c.id


# ---------------------------------------------------------------- interview prep


def test_interview_schedule_questions_answers_checklist(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    job = add_job(db, title="Python Developer", skills=["Python", "SQL", "Kafka"])
    app = Application(company="Acme", job_title="Python Developer", job_id=job.id, stage="Applied")
    db.add(app)
    db.commit()
    when = (utcnow() + timedelta(days=3)).strftime("%Y-%m-%dT10:30")
    post(auth_client, f"/interviews/{app.id}/schedule", {"round_name": "Tech 1", "scheduled_at": when, "mode": "Video call"})
    db.refresh(app)
    iv = db.scalar(select(Interview))
    assert iv is not None and iv.scheduled_at is not None and app.stage == "Interview"
    assert all(v is False for v in iv.checklist.values()) and len(iv.checklist) == 8
    post(auth_client, f"/interviews/{app.id}/questions", {"action": "generate"})
    qs = db.scalars(select(InterviewQuestion)).all()
    text = " ".join(q.question for q in qs)
    assert "list and a tuple" in text and "JOIN" in text and "Kafka" in text and "Why do you want to work at Acme?" in text
    assert {q.category for q in qs} >= {"technical", "hr", "fresher", "project", "company"}
    post(auth_client, f"/interviews/{app.id}/questions", {"action": "generate"})
    assert len(db.scalars(select(InterviewQuestion)).all()) == len(qs)  # no duplicates
    post(auth_client, f"/interviews/question/{qs[0].id}", {"answer": "My answer"})
    db.refresh(qs[0])
    assert qs[0].answer == "My answer"
    first = next(iter(iv.checklist))
    post(auth_client, f"/interviews/round/{iv.id}", {"action": "checklist", "done": first})
    db.refresh(iv)
    assert iv.checklist[first] is True and sum(iv.checklist.values()) == 1
    assert "Tech 1" in auth_client.get("/interviews").text
    assert "Tech 1" in auth_client.get("/applications/calendar").text
    assert "Interviews scheduled" in auth_client.get("/").text


def test_dashboard_career_kpis_come_from_database(auth_client, db) -> None:  # type: ignore[no-untyped-def]
    html = auth_client.get("/").text
    assert "no applications submitted yet" in html and "Generate Referral Message" in html
    db.add_all([Application(company="A", job_title="x", stage="Applied"), Application(company="B", job_title="y", stage="Interview")])
    db.commit()
    assert "50%" in auth_client.get("/").text
