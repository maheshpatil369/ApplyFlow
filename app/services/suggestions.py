"""Typing suggestions for form fields (positions, companies, HR emails, skills, cities, …).

Each list mixes **your own data first** (positions you used before, titles of jobs you discovered, companies, contacts,
your profile) with a curated list of common values, de-duplicated case-insensitively. Nothing is invented: curated values
are only offered as text you may choose to type — they are never stored or used unless you submit them.

The browser-side widget (``app.js``) shows at most ``MAX_SHOWN`` (8) matches while you type.
"""

from __future__ import annotations

from collections.abc import Iterable

from markupsafe import Markup, escape
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CampaignPosition, Company, Contact, JobPosting
from app.services.common import get_profile
from app.services.skills import SKILLS

MAX_OPTIONS = 250

CURATED_POSITIONS = [
    "Software Engineer",
    "Software Developer",
    "Associate Software Engineer",
    "Software Engineer Trainee",
    "Graduate Engineer Trainee",
    "Full Stack Developer",
    "Backend Developer",
    "Frontend Developer",
    "Web Developer",
    "Python Developer",
    "Java Developer",
    "JavaScript Developer",
    "TypeScript Developer",
    "React Developer",
    "Angular Developer",
    "Node.js Developer",
    "Django Developer",
    "FastAPI Developer",
    "Flask Developer",
    "Spring Boot Developer",
    ".NET Developer",
    "PHP Developer",
    "Go Developer",
    "MERN Stack Developer",
    "API Developer",
    "Mobile App Developer",
    "Android Developer",
    "iOS Developer",
    "Flutter Developer",
    "React Native Developer",
    "DevOps Engineer",
    "Cloud Engineer",
    "Site Reliability Engineer",
    "Platform Engineer",
    "AWS Cloud Engineer",
    "QA Engineer",
    "QA Automation Engineer",
    "Software Development Engineer in Test (SDET)",
    "Manual Tester",
    "Data Analyst",
    "Data Engineer",
    "Data Scientist",
    "Machine Learning Engineer",
    "AI Engineer",
    "Business Intelligence Analyst",
    "Cyber Security Analyst",
    "SOC Analyst",
    "Penetration Tester",
    "Information Security Engineer",
    "Application Security Engineer",
    "Network Engineer",
    "System Administrator",
    "Technical Support Engineer",
    "Database Administrator",
    "Embedded Software Engineer",
    "UI Developer",
    "WordPress Developer",
    "Software Engineer Intern",
    "Backend Developer Intern",
    "Frontend Developer Intern",
    "Full Stack Developer Intern",
    "Python Developer Intern",
    "Data Analyst Intern",
    "Cyber Security Intern",
]

CURATED_COMPANIES = [
    "Infosys",
    "TCS",
    "Wipro",
    "HCLTech",
    "Tech Mahindra",
    "Cognizant",
    "Capgemini",
    "Accenture",
    "Zoho",
    "Freshworks",
    "Razorpay",
    "Postman",
    "Swiggy",
    "Zomato",
    "Flipkart",
    "PhonePe",
    "CRED",
    "Paytm",
    "Meesho",
    "Atlassian",
    "Thoughtworks",
]

CURATED_CONTACT_TITLES = [
    "HR Manager",
    "HR Executive",
    "Talent Acquisition Specialist",
    "Talent Acquisition Manager",
    "Technical Recruiter",
    "Recruiter",
    "Campus Hiring Lead",
    "Head of People",
    "Engineering Manager",
    "Hiring Manager",
]

CURATED_EDUCATION = [
    "B.Tech in Computer Science",
    "B.Tech in Information Technology",
    "B.E. in Computer Science and Engineering",
    "B.Sc in Computer Science",
    "B.Sc in Information Technology",
    "BCA",
    "MCA",
    "M.Tech in Computer Science",
    "M.Sc in Computer Science",
    "Diploma in Computer Engineering",
]

CURATED_PROVENANCE = [
    "Listed on the company's careers page",
    "Published in the job posting",
    "Shared by the recruiter",
    "Recruiter messaged me on LinkedIn",
    "Referral from a friend / colleague",
    "Company website contact page",
    "Campus placement cell",
    "Career fair / hiring event",
]

CURATED_EXCLUDE = [
    "unpaid",
    "bond",
    "sales",
    "marketing",
    "telecaller",
    "commission",
    "night shift",
    "10+ years",
    "principal",
    "architect",
    "manager",
]

CURATED_INCLUDE = [
    "fresher",
    "graduate program",
    "2025 batch",
    "2026 batch",
    "entry level",
    "trainee",
    "internship",
    "campus hiring",
    "remote",
    "work from home",
]

CURATED_LOCATIONS = [
    "Bengaluru",
    "Mumbai",
    "Pune",
    "Hyderabad",
    "Chennai",
    "Delhi NCR",
    "Gurugram",
    "Noida",
    "Kolkata",
    "Ahmedabad",
    "Kochi",
    "Coimbatore",
    "Jaipur",
    "Indore",
    "Chandigarh",
    "Thiruvananthapuram",
    "Mysuru",
    "Nagpur",
    "Bhubaneswar",
    "Visakhapatnam",
    "Remote (India)",
    "Remote",
]

KEYS = (
    "positions",
    "companies",
    "domains",
    "emails",
    "skills",
    "locations",
    "education",
    "provenance",
    "contact_titles",
    "include_keywords",
    "exclude_keywords",
)


def _merge(*groups: Iterable[str], limit: int = MAX_OPTIONS) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for group in groups:
        for raw in group:
            value = " ".join(str(raw or "").split())
            key = value.lower()
            if not value or len(value) > 120 or key in seen:
                continue
            seen.add(key)
            out.append(value)
            if len(out) >= limit:
                return out
    return out


def _frequent(db: Session, column, *where, limit: int = 60) -> list[str]:  # type: ignore[no-untyped-def]
    rows = db.execute(
        select(column, func.count()).where(column != "", *where).group_by(column).order_by(func.count().desc(), column).limit(limit)
    )
    return [r[0] for r in rows]


def get(db: Session, key: str) -> list[str]:
    """Suggestion values for ``key`` (see ``KEYS``), your own data first."""
    profile = get_profile(db)
    if key == "positions":
        used = _frequent(db, CampaignPosition.title)
        found = _frequent(db, JobPosting.title, JobPosting.status.not_in(("Duplicate",)), limit=60)
        return _merge(used, found, CURATED_POSITIONS)
    if key == "companies":
        names = [c for (c,) in db.execute(select(Company.name).order_by(Company.updated_at.desc()).limit(80))]
        jobs = _frequent(db, JobPosting.company, JobPosting.company != "Not listed", limit=80)
        contacts = _frequent(db, Contact.company, limit=60)
        return _merge(names, jobs, contacts, CURATED_COMPANIES)
    if key == "domains":
        rows = db.execute(select(Company.domain).where(Company.domain.is_not(None)).order_by(Company.updated_at.desc()).limit(150))
        return _merge(d for (d,) in rows if d)
    if key == "emails":
        return _merge(e for (e,) in db.execute(select(Contact.email).order_by(Contact.updated_at.desc()).limit(250)) if e)
    if key == "skills":
        return _merge(profile.skills or [], sorted(SKILLS))
    if key == "locations":
        return _merge(profile.preferred_locations or [], _frequent(db, JobPosting.location, limit=30), CURATED_LOCATIONS)
    if key == "education":
        return _merge([profile.education], CURATED_EDUCATION)
    if key == "provenance":
        return _merge(CURATED_PROVENANCE)
    if key == "contact_titles":
        return _merge(_frequent(db, Contact.title, limit=20), CURATED_CONTACT_TITLES)
    if key == "include_keywords":
        return _merge(profile.include_keywords or [], CURATED_INCLUDE)
    if key == "exclude_keywords":
        return _merge(profile.exclude_keywords or [], CURATED_EXCLUDE)
    raise KeyError(key)


def datalist_html(db: Session, key: str, dom_id: str | None = None) -> Markup:
    """A hidden ``<datalist id="sg-<key>">`` that the typing-suggestion widget reads. Values are HTML-escaped.

    ``dom_id`` gives the list another id (e.g. for a pop-up form that may sit on a page that already has ``sg-<key>``).
    """
    options = "".join(f'<option value="{escape(v)}"></option>' for v in get(db, key))
    list_id = dom_id or "sg-" + key.replace("_", "-")
    return Markup(f'<datalist id="{escape(list_id)}">{options}</datalist>')  # noqa: S704 - key is from KEYS, id and values escaped
