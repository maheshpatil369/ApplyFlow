"""Normalization, duplicate detection, relevance scoring and fresher/experience filtering."""

from __future__ import annotations

from datetime import timedelta

from app.db import utcnow
from app.services import normalize as nz
from app.services.discovery import upsert_job
from app.services.experience import parse_experience
from app.services.scoring import JobFacts, Preferences, evaluate, title_prefilter
from app.services.skills import extract_skills, is_technical_title, match_roles
from app.sources.base import RawJob

PREFS = Preferences(
    target_roles=["software developer", "python developer", "backend developer", "frontend developer", "qa/automation"],
    skills=["Python", "Django", "SQL"],
)


def test_canonical_url() -> None:
    assert nz.canonical_url("HTTP://www.Example.com/Jobs/1/?utm_source=x&gh_src=y&id=5#apply") == "https://example.com/Jobs/1?id=5"
    assert nz.canonical_url("https://example.com/a//b/") == "https://example.com/a/b"


def test_norms_and_dedup_key() -> None:
    assert nz.norm_company("Acme Technologies Pvt. Ltd.") == nz.norm_company("ACME Technologies Private Limited")
    assert nz.norm_location("Bengaluru, Karnataka") == "bangalore, karnataka"
    assert nz.dedup_key("Acme Pvt Ltd", "Sr. Python Dev", "Gurugram") == nz.dedup_key("acme", "senior python dev", "gurgaon")


def test_skill_extraction_boundaries() -> None:
    skills = extract_skills("We use JavaScript, MySQL and C++; Java is a plus. Node.js and REST APIs.")
    assert "JavaScript" in skills and "Java" in skills and "MySQL" in skills and "C++" in skills
    assert "SQL" not in skills  # MySQL must not count as SQL
    assert "Node.js" in skills and "REST APIs" in skills
    assert extract_skills("javascript only") == ["JavaScript"]


def test_roles_and_technical_titles() -> None:
    assert match_roles("Associate Software Engineer", ["software developer"]) == ["software developer"]
    assert "qa/automation" in match_roles("SDET - Automation")
    assert is_technical_title("Backend Developer")
    assert not is_technical_title("Business Development Executive")
    assert not is_technical_title("Sales Engineer") or match_roles("Sales Engineer") == []


def test_experience_parsing() -> None:
    assert parse_experience("Developer", "Requires 3+ years of experience in Python").min_years == 3
    assert parse_experience("Developer", "0-2 years experience").min_years == 0
    assert parse_experience("Developer", "Company founded 25 years ago").min_years is None  # no experience context
    info = parse_experience("Graduate Engineer Trainee", "")
    assert info.fresher_eligible is True and not info.internship  # GET roles are full-time entry-level
    assert parse_experience("Python Intern", "").internship
    assert parse_experience("Senior Developer", "").senior_title
    assert parse_experience("Developer", "Minimum 4 years of experience").fresher_eligible is False


def test_title_prefilter() -> None:
    assert title_prefilter("Senior Python Developer", PREFS) == "Senior / lead title"
    assert title_prefilter("Lead QA", PREFS) == "Senior / lead title"
    assert title_prefilter("HR Executive", PREFS) == "Non-technical role"
    assert title_prefilter("Data Scientist", PREFS) == "Role not in target roles"
    assert title_prefilter("Python Developer Intern", PREFS).startswith("Internship")
    assert title_prefilter("Python Developer", PREFS) == ""


def test_scoring_breakdown_and_fresher() -> None:
    now = utcnow()
    job = JobFacts(
        title="Python Developer",
        company="Acme",
        location="Pune, India",
        description="Freshers welcome. Python, Django, SQL, Docker.",
        posted_at=now - timedelta(days=1),
    )
    ev = evaluate(job, PREFS, now)
    assert not ev.excluded
    by = {r["factor"]: r for r in ev.reasons}
    assert by["Role match"]["points"] == 30
    assert by["Experience"]["points"] == 20
    assert by["Recency"]["points"] == 10
    assert by["Skills overlap"]["points"] > 15
    assert ev.score == sum(r["points"] for r in ev.reasons)


def test_experience_exclusion() -> None:
    ev = evaluate(JobFacts("Backend Developer", "Acme", "Pune, India", "At least 5 years of experience required"), PREFS, utcnow())
    assert ev.excluded and ev.exclusion_reason == "Requires too much experience"


def test_international_remote_rules() -> None:
    now = utcnow()
    us_only = JobFacts("Python Developer", "X", "Remote (US only)", "Must live in the United States", work_mode="remote")
    assert evaluate(us_only, PREFS, now).excluded
    worldwide = JobFacts("Python Developer", "X", "Remote (Worldwide)", "Work from anywhere", work_mode="remote")
    assert evaluate(worldwide, PREFS, now).excluded  # disabled by default
    allow = Preferences(**{**PREFS.__dict__, "allow_international_remote": True})
    assert not evaluate(worldwide, allow, now).excluded
    india_remote = JobFacts("Python Developer", "X", "Remote - India", "", work_mode="remote")
    assert not evaluate(india_remote, PREFS, now).excluded


def test_preferred_location_and_work_mode() -> None:
    prefs = Preferences(**{**PREFS.__dict__, "preferred_locations": ["Bengaluru"], "work_modes": ["remote", "hybrid"]})
    now = utcnow()
    assert not evaluate(JobFacts("Python Developer", "X", "Bangalore, India", "hybrid role"), prefs, now).excluded
    assert evaluate(JobFacts("Python Developer", "X", "Chennai, India", ""), prefs, now).excluded
    assert evaluate(JobFacts("Python Developer", "X", "Bengaluru", "This is an onsite role"), prefs, now).excluded


def test_exclude_keywords() -> None:
    prefs = Preferences(**{**PREFS.__dict__, "exclude_keywords": ["bond"]})
    assert evaluate(JobFacts("Python Developer", "X", "Pune, India", "2 year service bond"), prefs, utcnow()).excluded


def test_duplicate_detection_is_conservative(db) -> None:  # type: ignore[no-untyped-def]
    now = utcnow()
    a = upsert_job(db, RawJob("1", "Python Developer", "Acme Pvt Ltd", "https://a.example.org/1", location="Pune, India"), PREFS, None, now)
    b = upsert_job(
        db, RawJob("2", "Python Developer", "ACME Private Limited", "https://b.example.org/xyz", location="Pune, India"), PREFS, None, now
    )
    assert a.outcome == "new" and b.outcome == "duplicate"
    assert b.job.status == "Duplicate" and b.job.duplicate_of_id == a.job.id
    # similar title but different location -> NOT merged
    c = upsert_job(db, RawJob("3", "Python Developer", "Acme", "https://c.example.org/3", location="Hyderabad, India"), PREFS, None, now)
    assert c.outcome == "new"
    # similar (not identical) title -> NOT merged
    d = upsert_job(db, RawJob("4", "Python Developer II", "Acme", "https://d.example.org/4", location="Pune, India"), PREFS, None, now)
    assert d.outcome == "new"
    # same URL with tracking params -> same job (update)
    e = upsert_job(
        db, RawJob("1", "Python Developer", "Acme", "https://a.example.org/1?utm_source=feed", location="Pune, India"), PREFS, None, now
    )
    assert e.outcome == "updated"


def test_missing_details_are_not_invented(db) -> None:  # type: ignore[no-untyped-def]
    res = upsert_job(db, RawJob("1", "Python Developer", "", "https://x.example.org/1"), PREFS, None, utcnow(), keep_filtered=True)
    job = res.job
    assert job.company == "Not listed" and job.salary == "" and job.recruitment_email == ""
    assert job.posted_at is None


def test_recruitment_email_never_guessed() -> None:
    assert nz.published_recruitment_emails("Contact our team for details.") == []
    assert nz.published_recruitment_emails("Email your resume to hiring@acme.example.org") == ["hiring@acme.example.org"]
    assert nz.published_recruitment_emails("Questions? privacy@acme.example.org") == []
