"""Auto Apply: the data the browser extension uses to fill application forms.

Sources, in the order the extension trusts them:
1. ``UserProfile`` (name, email, phone, links, education, skills, locations, work modes) — edited on the Auto Apply
   page too, so the dashboard and the extension share one source of truth;
2. ``AutoApplySettings.data`` — answers UserProfile doesn't hold (address, salary, notice period, authorisation...);
3. resumes — skills/experience parsed from your uploaded PDFs, and suggestions you can review and save;
4. ``AnswerRule`` — your Yes / No / Ask-me answers to common questions.

Nothing here is guessed: an empty value stays empty and the extension asks you.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (
    AUTOFILL_STATUSES,
    AnswerRule,
    Application,
    AutoApplySettings,
    AutofillRun,
    ExtensionToken,
    Resume,
    ResumeSkill,
    UserProfile,
)
from app.services import normalize as nz
from app.services.common import add_event, get_profile, local_today, set_stage

TOKEN_PREFIX = "afx_"  # noqa: S105 - a public prefix, not a secret
TOKEN_DAYS = 90

# ---------------------------------------------------------------- settings schema


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    section: str
    kind: str = "text"  # text|number|date|choice|tristate|list
    choices: tuple[str, ...] = ()
    limit: int = 300
    help: str = ""


YES_NO_ASK = ("", "yes", "no")  # "" = not set: the extension asks you

SETTINGS_FIELDS: tuple[Field, ...] = (
    # A. Personal (name/email/phone live in UserProfile)
    Field("address_line", "Street address", "personal", limit=300),
    Field("city", "City", "personal", limit=100),
    Field("state", "State / region", "personal", limit=100),
    Field("pin_code", "PIN / postal code", "personal", limit=20),
    Field("date_of_birth", "Date of birth", "personal", "date", help="Only filled when a form asks for it."),
    # B. Professional
    Field(
        "employment_status",
        "Current employment status",
        "professional",
        "choice",
        ("", "Student", "Employed", "Unemployed", "Self-employed", "Intern"),
    ),
    Field("experience_type", "Fresher or experienced", "professional", "choice", ("", "Fresher", "Experienced")),
    Field("current_company", "Current company", "professional", limit=200),
    Field("current_designation", "Current designation", "professional", limit=200),
    Field("total_experience_years", "Total experience (years)", "professional", "number"),
    Field("relevant_experience_years", "Relevant experience (years)", "professional", "number"),
    Field("degree", "Degree", "professional", limit=200, help="e.g. B.E. Computer Engineering"),
    Field("university", "University / college", "professional", limit=200),
    Field("cgpa", "CGPA / percentage", "professional", limit=20),
    # C. Salary
    Field("current_salary", "Current salary", "salary", "number", help="0 for freshers/students."),
    Field("expected_salary_min", "Minimum expected salary", "salary", "number"),
    Field("expected_salary_preferred", "Preferred expected salary", "salary", "number"),
    Field("expected_salary_max", "Maximum expected salary", "salary", "number"),
    Field("salary_currency", "Currency", "salary", "choice", ("INR", "USD", "EUR", "GBP", "SGD", "AED", "CAD", "AUD")),
    Field("salary_period", "Amounts above are", "salary", "choice", ("annual", "monthly")),
    Field("salary_negotiable", "Salary negotiable", "salary", "tristate", YES_NO_ASK),
    # D. Job preferences
    Field("job_types", "Job types", "preferences", "list", ("Permanent", "Contract", "Internship")),
    Field("employment_types", "Full-time / part-time", "preferences", "list", ("Full-time", "Part-time")),
    Field("willing_to_relocate", "Willing to relocate", "preferences", "tristate", YES_NO_ASK),
    Field("available_immediately", "Available to join immediately", "preferences", "tristate", YES_NO_ASK),
    Field("notice_period_days", "Notice period (days)", "preferences", "number", help="0 = immediately."),
    Field("earliest_start_date", "Earliest start date", "preferences", "date"),
    # E. Work authorisation (never guessed)
    Field("work_auth_country", "Country of work authorisation", "authorization", limit=100),
    Field("legally_authorized", "Legally authorised to work there", "authorization", "tristate", YES_NO_ASK),
    Field(
        "work_auth_category",
        "Citizenship / authorisation category",
        "authorization",
        limit=120,
        help="e.g. Indian citizen. Only used when a form asks.",
    ),
    Field("requires_sponsorship", "Requires visa sponsorship", "authorization", "tristate", YES_NO_ASK),
)
FIELDS_BY_KEY = {f.key: f for f in SETTINGS_FIELDS}
SECTIONS = (
    ("personal", "A. Personal information"),
    ("professional", "B. Professional information"),
    ("salary", "C. Salary preferences"),
    ("preferences", "D. Job preferences"),
    ("authorization", "E. Work authorisation"),
)

# Profile columns edited from the Auto Apply page (same rows the rest of ApplyFlow uses).
PROFILE_TEXT = {
    "full_name": 200,
    "contact_email": 254,
    "phone": 40,
    "linkedin_url": 500,
    "github_url": 500,
    "portfolio_url": 500,
    "education": 300,
    "country": 80,
}


class SettingsError(ValueError):
    pass


def get_settings_row(db: Session) -> AutoApplySettings:
    row = db.get(AutoApplySettings, 1)
    if row is None:
        row = AutoApplySettings(id=1, data={})
        db.add(row)
        db.flush()
    return row


def clean_value(f: Field, raw: Any) -> Any:
    """Validate one submitted value. Empty means "not set"."""
    if f.kind == "list":
        values = raw if isinstance(raw, list) else [raw]
        return [v for v in (str(x).strip() for x in values) if v in f.choices]
    v = nz.collapse_ws(str(raw or ""))
    if not v:
        return ""
    if f.kind == "number":
        try:
            n = float(v.replace(",", ""))
        except ValueError as exc:
            raise SettingsError(f"{f.label}: enter a number.") from exc
        if n < 0 or n > 1e10:
            raise SettingsError(f"{f.label}: out of range.")
        return int(n) if n.is_integer() else round(n, 2)
    if f.kind == "date":
        try:
            return date.fromisoformat(v).isoformat()
        except ValueError as exc:
            raise SettingsError(f"{f.label}: use a valid date.") from exc
    if f.kind in ("choice", "tristate"):
        if v not in f.choices:
            raise SettingsError(f"{f.label}: invalid choice.")
        return v
    return v[: f.limit]


def save_settings(db: Session, profile: UserProfile, form: dict[str, Any]) -> None:
    """``form``: key -> value (lists for list fields). Validates everything before changing anything."""
    new: dict[str, Any] = {}
    for f in SETTINGS_FIELDS:
        if f.key in form:
            new[f.key] = clean_value(f, form[f.key])
    lo, pref, hi = (new.get(k) for k in ("expected_salary_min", "expected_salary_preferred", "expected_salary_max"))
    nums = [x for x in (lo, pref, hi) if isinstance(x, int | float)]
    if nums != sorted(nums):
        raise SettingsError("Expected salary: minimum ≤ preferred ≤ maximum.")
    profile_updates: dict[str, Any] = {}
    for key, limit in PROFILE_TEXT.items():
        if key in form:
            v = nz.collapse_ws(str(form[key] or ""))[:limit]
            if key.endswith("_url") and v and not nz.is_http_url(v):
                raise SettingsError(f"{key.replace('_', ' ').title()}: must start with http:// or https://")
            if key == "contact_email" and v and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
                raise SettingsError("Enter a valid email address.")
            profile_updates[key] = v
    if "graduation_year" in form:
        gy = str(form["graduation_year"] or "").strip()
        if gy and not (gy.isdigit() and 1950 <= int(gy) <= 2100):
            raise SettingsError("Graduation year: enter a 4-digit year.")
        profile_updates["graduation_year"] = int(gy) if gy else None
    for key in ("skills", "preferred_locations"):
        if key in form:
            profile_updates[key] = [s for s in dict.fromkeys(x.strip() for x in str(form[key]).split(",")) if s][:100]
    if "work_modes" in form:
        profile_updates["work_modes"] = [m for m in form["work_modes"] if m in ("remote", "hybrid", "onsite")]
    row = get_settings_row(db)
    row.data = {**(row.data or {}), **new}
    for k, v in profile_updates.items():
        setattr(profile, k, v)
    if "default_resume_id" in form:
        rid = str(form["default_resume_id"] or "")
        row.default_resume_id = int(rid) if rid.isdigit() and db.get(Resume, int(rid)) is not None else None


# ---------------------------------------------------------------- answer rules

# (key, question, extra phrasings, settings field it follows when the rule is "ask"/unset)
BUILTIN_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("relocate", "Are you willing to relocate?", ("open to relocation", "relocate if required", "willing to move")),
    ("available_immediately", "Are you available immediately?", ("join immediately", "immediate joiner", "start immediately")),
    ("legally_authorized", "Are you legally authorized to work?", ("eligible to work", "right to work", "work authorization")),
    ("requires_sponsorship", "Do you require sponsorship?", ("visa sponsorship", "need sponsorship", "require a visa")),
    ("remote_ok", "Are you willing to work remotely?", ("comfortable working remotely", "work from home", "remote work")),
    ("shifts_ok", "Are you comfortable working in shifts?", ("night shift", "rotational shift", "shift timings")),
    ("travel_ok", "Are you willing to travel?", ("travel for work", "travel required", "willing to travel")),
    ("prior_experience", "Do you have previous work experience?", ("prior experience", "worked professionally", "any experience")),
    ("worked_here_before", "Have you worked at this company before?", ("previously employed", "former employee", "worked for us")),
    ("onsite_ok", "Are you willing to work from the office?", ("work from office", "on-site", "onsite")),
    ("background_check", "Do you consent to a background check?", ("background verification", "background screening")),
)


def ensure_builtin_rules(db: Session) -> None:
    have = set(db.scalars(select(AnswerRule.key)))
    for key, q, pats in BUILTIN_RULES:
        if key not in have:
            db.add(AnswerRule(key=key, question=q, patterns=list(pats), answer="ask", builtin=True))
    db.flush()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:50] or "rule"


# ---------------------------------------------------------------- resume-derived information

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s-]?)?(?:\(?\d{3,5}\)?[\s-]?)\d{3,5}[\s-]?\d{3,5}")
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_%-]+/?", re.I)
GITHUB_RE = re.compile(r"(?:https?://)?github\.com/[A-Za-z0-9-]{1,39}/?(?![A-Za-z0-9/])", re.I)
YEAR_RE = re.compile(r"\b(20[0-4]\d|19[89]\d)\b")
DEGREE_RE = re.compile(
    r"\b(B\.?\s?E\.?|B\.?\s?Tech|M\.?\s?Tech|B\.?\s?Sc|M\.?\s?Sc|BCA|MCA|B\.?\s?Com|MBA"
    r"|Bachelor of [A-Za-z ]+|Master of [A-Za-z ]+)\b[^\n]{0,60}"
)


def _url(u: str) -> str:
    return u if u.lower().startswith("http") else "https://" + u


def resume_suggestions(db: Session, profile: UserProfile) -> list[dict[str, str]]:
    """Values found in your resumes for profile fields that are still empty. Shown for review; never auto-saved."""
    resumes = db.scalars(select(Resume).where(Resume.is_active.is_(True)).order_by(Resume.updated_at.desc())).all()
    out: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(key: str, label: str, value: str, resume: Resume) -> None:
        if key in seen or not value:
            return
        seen.add(key)
        out.append({"key": key, "label": label, "value": value, "source": resume.label})

    for r in resumes:
        text = r.extracted_text or ""
        if not text:
            continue
        if not profile.contact_email and (m := EMAIL_RE.search(text)):
            add("contact_email", "Email", m.group(0), r)
        if not profile.phone and (m := PHONE_RE.search(text)):
            digits = re.sub(r"\D", "", m.group(0))
            if 10 <= len(digits) <= 13:
                add("phone", "Phone", m.group(0).strip(), r)
        if not profile.linkedin_url and (m := LINKEDIN_RE.search(text)):
            add("linkedin_url", "LinkedIn", _url(m.group(0).rstrip("/")), r)
        if not profile.github_url and (m := GITHUB_RE.search(text)):
            add("github_url", "GitHub", _url(m.group(0).rstrip("/")), r)
        if not profile.education and (m := DEGREE_RE.search(text)):
            add("education", "Education", nz.collapse_ws(m.group(0))[:200], r)
        if not profile.full_name:
            first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            if 2 <= len(first.split()) <= 4 and re.fullmatch(r"[A-Za-z .'-]{3,60}", first):
                add("full_name", "Full name", first.title() if first.isupper() else first, r)
        if not profile.skills:
            skills = [s.value for s in r.parsed if s.category == "skill"][:30]
            if skills:
                add("skills", "Skills", ", ".join(skills), r)
    return out


def resume_facts(db: Session) -> dict[str, Any]:
    """Skills and project/experience lines parsed from active resumes (for skill checkboxes and experience questions)."""
    rows = db.execute(select(ResumeSkill.category, ResumeSkill.value).join(Resume).where(Resume.is_active.is_(True))).all()
    facts: dict[str, list[str]] = {"skill": [], "project": [], "experience": []}
    for cat, value in rows:
        if cat in facts and value not in facts[cat]:
            facts[cat].append(value)
    return facts


# ---------------------------------------------------------------- payload for the extension


def profile_payload(db: Session) -> dict[str, Any]:
    profile = get_profile(db)
    row = get_settings_row(db)
    ensure_builtin_rules(db)
    data = dict(row.data or {})
    first, _, last = profile.full_name.strip().partition(" ")
    facts = resume_facts(db)
    skills = list(dict.fromkeys([*(profile.skills or []), *facts["skill"]]))
    resumes = db.scalars(select(Resume).where(Resume.is_active.is_(True)).order_by(Resume.label)).all()
    rules = db.scalars(select(AnswerRule).order_by(AnswerRule.id)).all()
    return {
        "version": data_version(db),
        "profile": {
            "full_name": profile.full_name,
            "first_name": first,
            "last_name": last.split()[-1] if last.split() else "",
            "middle_name": " ".join(last.split()[:-1]),
            "email": profile.contact_email,
            "phone": profile.phone,
            "linkedin_url": profile.linkedin_url,
            "github_url": profile.github_url,
            "portfolio_url": profile.portfolio_url,
            "education": profile.education,
            "graduation_year": profile.graduation_year,
            "country": profile.country,
            "preferred_locations": profile.preferred_locations or [],
            "work_modes": profile.work_modes or [],
            "skills": skills,
            "profile_skills": profile.skills or [],
            "target_roles": profile.target_roles or [],
        },
        "settings": data,
        "resume_facts": facts,
        "rules": [
            {"key": r.key, "question": r.question, "patterns": r.patterns or [], "answer": r.answer, "text": r.text_value} for r in rules
        ],
        "resumes": [
            {
                "id": r.id,
                "label": r.label,
                "filename": r.attachment_filename,
                "tags": r.role_tags or [],
                "size": r.size_bytes,
                "default": r.id == row.default_resume_id,
            }
            for r in resumes
        ],
        "default_resume_id": row.default_resume_id,
    }


def data_version(db: Session) -> str:
    """Changes when anything the extension uses changes, so it can refresh its copy."""
    from sqlalchemy import func

    profile = get_profile(db)
    row = get_settings_row(db)
    rules_at = db.scalar(select(func.max(AnswerRule.updated_at)))
    res = db.execute(select(func.count(Resume.id), func.max(Resume.updated_at))).one()
    parts = [profile.updated_at, row.updated_at, rules_at, res[1]]
    return hashlib.sha256("|".join(str(p) for p in [*parts, res[0]]).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- tokens


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(db: Session, user_id: int, label: str) -> str:
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    db.add(
        ExtensionToken(
            user_id=user_id,
            token_hash=hash_token(token),
            label=nz.collapse_ws(label)[:100] or "Browser",
            expires_at=utcnow() + timedelta(days=TOKEN_DAYS),
        )
    )
    db.flush()
    return token


def verify_token(db: Session, token: str) -> ExtensionToken | None:
    if not token.startswith(TOKEN_PREFIX) or len(token) > 100:
        return None
    t = db.scalar(select(ExtensionToken).where(ExtensionToken.token_hash == hash_token(token)))
    now = utcnow()
    if t is None or t.revoked_at is not None or t.expires_at < now:
        return None
    if t.last_used_at is None or now - t.last_used_at > timedelta(minutes=5):
        t.last_used_at = now
    return t


# ---------------------------------------------------------------- runs & application history


class RunError(ValueError):
    pass


def _s(payload: dict[str, Any], key: str, limit: int) -> str:
    return nz.collapse_ws(str(payload.get(key) or ""))[:limit]


def record_run(db: Session, payload: dict[str, Any]) -> AutofillRun:
    """Create or update a run (``client_run_id`` makes retries safe). A verified submission creates or updates the
    matching application (no duplicates) and moves it to Applied with today's date."""
    rid = _s(payload, "client_run_id", 64)
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", rid):
        raise RunError("invalid client_run_id")
    status = str(payload.get("status") or "draft")
    if status not in AUTOFILL_STATUSES:
        raise RunError("invalid status")
    verified = bool(payload.get("verified"))
    if status == "submitted" and not verified:
        status = "ready_for_review"  # a click without a confirmation from the site is not a submission
    url = str(payload.get("url") or "")[:1500]
    if url and not nz.is_http_url(url):
        raise RunError("invalid url")
    run = db.scalar(select(AutofillRun).where(AutofillRun.client_run_id == rid))
    if run is None:
        run = AutofillRun(client_run_id=rid)
        db.add(run)
    elif run.status == "submitted" and status != "submitted":
        return run  # never downgrade a verified submission
    run.url = url or run.url
    run.site = _s(payload, "site", 200) or run.site
    run.company = _s(payload, "company", 200) or run.company
    run.job_title = _s(payload, "job_title", 300) or run.job_title
    run.status = status
    run.verified = verified and status == "submitted"
    for k in ("filled_count", "field_count"):
        try:
            setattr(run, k, max(0, min(10000, int(payload.get(k) or 0))))
        except (TypeError, ValueError):
            pass
    run.missing = [nz.collapse_ws(str(x))[:200] for x in (payload.get("missing") or [])][:100]
    run.errors = [nz.collapse_ws(str(x))[:300] for x in (payload.get("errors") or [])][:50]
    run.reference = _s(payload, "reference", 200) or run.reference
    res_id = payload.get("resume_id")
    if isinstance(res_id, int) and db.get(Resume, res_id) is not None:
        run.resume_id = res_id
    db.flush()
    if status in ("submitted", "already_applied") and run.company and run.job_title:
        _link_application(db, run, submitted=status == "submitted")
    return run


def find_application(db: Session, url: str, company: str, title: str) -> Application | None:
    from app.services.company_import import find_duplicate_application

    if url:
        a = db.scalar(select(Application).where(Application.job_url == url).limit(1))
        if a is not None:
            return a
    return find_duplicate_application(db, company, title) if company and title else None


def _link_application(db: Session, run: AutofillRun, *, submitted: bool) -> None:
    from app.services.directory import get_or_add_company

    app = find_application(db, run.url, run.company, run.job_title)
    if app is None:
        co = get_or_add_company(db, run.company)
        app = Application(company=co.name, company_id=co.id, job_title=run.job_title, job_url=run.url, stage="Interested")
        db.add(app)
        db.flush()
        add_event(db, app, "created", "Created by the Auto Apply extension")
    run.application_id = app.id
    if submitted and app.portal_applied_at is None:
        app.portal_applied_at = local_today()
        app.application_method = app.application_method or "Company website"
        if run.resume_id and app.resume_id is None:
            app.resume_id = run.resume_id
        if run.reference and not app.portal_reference:
            app.portal_reference = run.reference
        if run.url and not app.job_url:
            app.job_url = run.url
        set_stage(db, app, "Applied", "submitted with the Auto Apply extension; the site confirmed it", only_forward=True)
        add_event(
            db,
            app,
            "applied",
            f"Submitted on {run.site or 'the company site'} (confirmed by the site)"
            + (f", reference {run.reference}" if run.reference else ""),
        )
    elif not submitted:
        add_event(db, app, "note", f"The site says you already applied ({run.site})")


def recent_runs(db: Session, limit: int = 20) -> list[AutofillRun]:
    return list(db.scalars(select(AutofillRun).order_by(AutofillRun.updated_at.desc()).limit(limit)))
