"""Smart Email: rough message or company website -> researched, personal, editable email -> queued send.

No AI and no outside writing service. It works in three plain steps:

1. **Read the input.** From whatever you typed it pulls the company website (a URL or domain, or the domain of a work
   email address), the recruiter's email, the role ("for the backend role", or a known role name) and any sentence
   about yourself ("I built ...") to keep in the email in your own words.
2. **Research.** The existing :mod:`app.services.company_research` reads the company's homepage, careers page and public
   job board (robots.txt respected, public addresses only). Results are reused for a few days.
3. **Match and write.** Openings are ranked against the role you asked for and your target roles. The skills they ask
   for and their tech stack are compared with your profile and resume skills. A short email is assembled from many
   casual phrasings, picked with a seeded random choice, so two companies never get the same email. Only real data
   goes in: the opening's title, the skills you share, and a project or internship line from your resume.

Sending goes through :func:`app.services.quick_send.prepare` / ``deliver`` (same checks as every other send: Live /
Draft / Test mode, cooldowns, do-not-contact, daily cap). "Send" creates the draft right away and queues it for
:data:`SEND_DELAY_SECONDS`. You can still cancel it, send it at once, or edit it (an edited draft is not sent unseen).

Progress is kept in an in-memory job list that the toast notifications read. After a restart the list is empty, but
nothing is lost or sent by surprise: a queued email is an ordinary draft in Email Tracking.
"""

from __future__ import annotations

import logging
import random
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.db import SessionLocal, utcnow
from app.models import Company, Contact, EmailDraft, JobPosting, UserProfile
from app.services import drafts as ds
from app.services import email_utils as eu
from app.services import normalize as nz
from app.services import quick_send as qs
from app.services.common import get_profile
from app.services.company_research import (
    AtsHttpFactory,
    HttpFactory,
    ResearchError,
    company_jobs,
    find_or_create_company,
    normalize_domain,
    research_company,
)
from app.services.matching import candidate_skills, match_job
from app.services.outreach import internship_highlight, project_highlight, resume_top_skills
from app.services.resumes import all_resumes
from app.services.skills import canonical_skill, extract_skills, human_join, match_roles
from app.services.templating_engine import OPT_OUT_LINE

log = logging.getLogger("applyflow.smart_email")

SEND_DELAY_SECONDS = 60
RESEARCH_MAX_AGE = timedelta(days=3)
JOB_TTL_SECONDS = 24 * 3600
MAX_JOBS = 60

# Replaced in tests. None = real network / real Gmail.
HTTP_FACTORY: HttpFactory | None = None
ATS_HTTP_FACTORY: AtsHttpFactory | None = None
GMAIL_FACTORY: ds.GmailFactory | None = None
AUTO_WORKER = True  # tests turn the background send-queue thread off and call deliver_job() themselves


# ---------------------------------------------------------------- 1. reading the rough input

_EMAIL_RX = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}")
_URL_RX = re.compile(r"https?://[^\s<>\"']+", re.I)
_DOMAIN_RX = re.compile(r"(?<![@\w.-])((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24})(?:/[^\s]*)?(?![\w@-])", re.I)
_ROLE_RX = re.compile(
    r"\b(?:for|as|about)\s+(?:an?\s+|the\s+|your\s+)?([a-z][a-z0-9/+.#&\- ]{2,60}?)\s+(?:role|position|opening|job|vacancy|post)\b",
    re.I,
)
_SUBDOMAIN = re.compile(r"^(?:careers?|jobs|join|hiring|work|apply)\.(?=[^.]+\.[^.]+)")
_FILE_EXT = {"pdf", "png", "jpg", "jpeg", "gif", "doc", "docx", "txt", "csv", "xlsx", "zip", "js", "py", "html", "css", "md"}
_SELF_FACT = re.compile(
    r"\b(?:i|i've|i'm|i am|i have|my)\b.*\b(?:built|build|made|make|created|developed|worked|work|working|shipped|"
    r"led|wrote|contributed|interned|deployed|designed|know|use|using|have|am|did|won|completed|finished|learned|love)\b",
    re.I,
)
_INSTRUCTION = re.compile(r"\b(?:write|email|mail|send|draft|apply|applying|reach out|contact|message|generate|research)\b", re.I)


@dataclass
class Parsed:
    domain: str = ""
    email: str = ""
    role: str = ""
    note: str = ""


def parse_input(text: str, email: str = "", role: str = "") -> Parsed:
    """Pull website, recruiter email, role and a personal note out of a rough message."""
    raw = (text or "").strip()[:4000]
    out = Parsed()
    found_emails = [e for e in _EMAIL_RX.findall(raw) if eu.is_valid_email_syntax(eu.normalize_email(e))]
    rest = _EMAIL_RX.sub(" ", raw)
    out.email = eu.normalize_email(email) if email.strip() else (eu.normalize_email(found_emails[0]) if found_emails else "")

    candidates = _URL_RX.findall(rest)
    rest = _URL_RX.sub(" ", rest)
    for m in _DOMAIN_RX.finditer(rest):
        if m.group(1).rsplit(".", 1)[-1].lower() not in _FILE_EXT:
            candidates.append(m.group(0))
    rest = _DOMAIN_RX.sub(" ", rest)
    for cand in candidates:
        try:
            out.domain = _SUBDOMAIN.sub("", normalize_domain(cand.rstrip(".,;:!?)")))
            break
        except ResearchError:
            continue
    if not out.domain and out.email:
        out.domain = qs.company_domain(out.email) or ""

    role = nz.collapse_ws(role)
    if not role:
        role_match = _ROLE_RX.search(rest)
        if role_match:
            role = nz.collapse_ws(role_match.group(1))
        else:
            known = match_roles(rest)
            role = known[0] if known else ""
    out.role = role[:120]

    notes = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+|[,;]\s+(?=(?:i|i'\w+|my)\b)", rest, flags=re.I):
        s = nz.collapse_ws(sentence).strip(" ,;-")
        if len(s.split()) >= 4 and _SELF_FACT.search(s) and not _INSTRUCTION.search(s):
            s = s[0].upper() + s[1:]
            notes.append(s if s[-1] in ".!?" else s + ".")
    out.note = " ".join(notes)[:600]
    return out


# ---------------------------------------------------------------- 2. research


def research(db: Session, domain: str, *, actor: str = "owner") -> tuple[Company, str]:
    """Company for ``domain``, researched now or within :data:`RESEARCH_MAX_AGE`. Returns (company, problem)."""
    company = find_or_create_company(db, "", domain)
    db.commit()
    fresh = company.researched_at is not None and utcnow() - company.researched_at < RESEARCH_MAX_AGE
    if fresh and company.research_status in ("done", "partial"):
        return company, ""
    try:
        research_company(db, company, follow_board=False, http_factory=HTTP_FACTORY, ats_http_factory=ATS_HTTP_FACTORY, actor=actor)
    except ResearchError as exc:
        return company, str(exc)
    except Exception as exc:  # a broken site must never lose the email
        log.warning("smart email research for %s failed: %s", domain, exc)
        db.rollback()
        company.research_status = "failed"
        db.commit()
        return company, "The website could not be read."
    if company.research_status == "failed":
        return company, company.research_error or "The website could not be read."
    return company, ""


# ---------------------------------------------------------------- 3a. matching

_GENERIC_PRODUCT = re.compile(
    r"^(?:products?|solutions?|services?|platform|features|overview|all|see all|view all|learn more|more|home|pricing|"
    r"explore|discover|get started|why .*|enterprise|customers?)$",
    re.I,
)
_NAME_SPLIT = re.compile(r"\s+[|\-–—:·•]\s+")
_ROLE_LABELS = {
    "qa/automation": "QA Automation Engineer",
    "devops/cloud": "DevOps Engineer",
    "full-stack developer": "Full Stack Developer",
    "cybersecurity": "Security Engineer",
}


def company_display_name(company: Company | None, domain: str) -> str:
    name = (company.name if company else "") or ""
    if not name or name == domain or ("." in name and " " not in name):
        label = domain.split(".")[0] if domain else ""
        return label[:1].upper() + label[1:] if label else "your team"
    name = _NAME_SPLIT.split(name)[0].strip()
    name = re.sub(r",?\s+(?:inc\.?|llc|ltd\.?|pvt\.? ltd\.?|private limited|limited|corp\.?|corporation)$", "", name, flags=re.I)
    return name[:60] or domain


def role_label(role: str) -> str:
    key = role.strip().lower()
    if key in _ROLE_LABELS:
        return _ROLE_LABELS[key]
    if role.islower():
        return " ".join(w if w in ("and", "of", "for") else w[:1].upper() + w[1:] for w in role.split())
    return role


def _products(company: Company | None) -> list[str]:
    if company is None or not company.products:
        return []
    items = [p.strip() for p in company.products.split(",")]
    return [p for p in items if 3 <= len(p) <= 40 and not _GENERIC_PRODUCT.match(p) and len(p.split()) <= 5][:3]


@dataclass
class Insights:
    domain: str
    company_name: str
    company_id: int | None = None
    research_problem: str = ""
    description: str = ""
    careers_url: str = ""
    website_url: str = ""
    products: list[str] = field(default_factory=list)
    tech_stack: list[str] = field(default_factory=list)
    openings: list[dict[str, Any]] = field(default_factory=list)  # top matches: id, title, url, skills, score
    job_id: int | None = None
    job_title: str = ""
    job_skills: list[str] = field(default_factory=list)
    early_career_ok: bool = False
    role: str = ""
    my_skills: list[str] = field(default_factory=list)
    shared: list[str] = field(default_factory=list)
    resume_id: int | None = None
    resume_label: str = ""
    project: str = ""
    internship: str = ""
    recruiter_email: str = ""
    pages_read: int = 0

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def _job_score(job: JobPosting, role: str, targets: list[str], mine: set[str]) -> float:
    title = job.title or ""
    score = 0.0
    if role:
        if match_roles(title, [role]) or role.lower() in title.lower():
            score += 6
        elif match_roles(role) and set(match_roles(role)) & set(match_roles(title)):
            score += 4
    if match_roles(title, targets):
        score += 3
    skills = list(job.skills or []) or extract_skills(title + "\n" + (job.description or "")[:4000])
    score += min(4, sum(1 for s in skills if s.lower() in mine))
    if job.fresher_eligible:
        score += 1
    return score + job.relevance_score / 100


def analyze(db: Session, company: Company | None, domain: str, role_hint: str = "", problem: str = "") -> Insights:
    profile = get_profile(db)
    resumes = [r for r in all_resumes(db) if r.is_active]
    mine_list = candidate_skills(profile, resumes)
    mine = {s.lower() for s in mine_list}
    ins = Insights(domain=domain, company_name=company_display_name(company, domain), research_problem=problem)
    if company is not None:
        ins.company_id = company.id
        ins.description = company.description[:300]
        ins.careers_url = company.careers_url
        ins.website_url = company.website_url
        ins.products = _products(company)
        ins.pages_read = len([x for x in company.research_log or [] if x.startswith("Read ")])

    jobs = company_jobs(db, company) if company is not None and company.id else []
    targets = list(profile.target_roles or [])
    ranked = sorted(jobs, key=lambda j: _job_score(j, role_hint, targets, mine), reverse=True)
    ranked = [j for j in ranked if _job_score(j, role_hint, targets, mine) >= 3][:3]
    for j in ranked:
        skills = list(j.skills or []) or extract_skills(j.title + "\n" + (j.description or "")[:4000])
        ins.openings.append({"id": j.id, "title": j.title, "url": j.apply_url or j.job_url, "skills": skills[:8], "location": j.location})
    best = ranked[0] if ranked else None
    if best is not None:
        ins.job_id, ins.job_title = best.id, best.title
        ins.job_skills = ins.openings[0]["skills"]
        ins.early_career_ok = bool(best.fresher_eligible) or (best.experience_min_years is not None and best.experience_min_years <= 1)
        if best.recruitment_email:
            ins.recruiter_email = best.recruitment_email

    tech = list(company.tech_focus or []) if company is not None else []
    for o in ins.openings:
        tech.extend(o["skills"])
    ins.tech_stack = list(dict.fromkeys(canonical_skill(t) for t in tech))[:12]

    wanted = ins.job_skills + [t for t in ins.tech_stack if t not in ins.job_skills]
    ins.shared = [s for s in wanted if s.lower() in mine][:4]

    ins.role = ins.job_title or role_label(role_hint) or role_label(targets[0] if targets else "software developer")
    rec = match_job(profile, all_resumes(db), ins.role).resume
    resume = next((r for r in resumes if r.id == rec.get("recommended_id")), None)
    if resume is not None:
        ins.resume_id, ins.resume_label = resume.id, resume.label
        ins.project = project_highlight(resume, ins.shared or ins.job_skills or resume_top_skills(resume))
        ins.internship = internship_highlight(resume)
    ins.my_skills = ins.shared or [canonical_skill(s) for s in (profile.skills or [])][:3] or resume_top_skills(resume)[:3]
    return ins


# ---------------------------------------------------------------- 3b. writing (rule based, many casual phrasings)


def _lower_first(s: str) -> str:
    return s[:1].lower() + s[1:] if s[:2] != s[:2].upper() else s


def _sentence(s: str) -> str:
    s = s.strip().rstrip(".;,")
    return s + "."


def _project_line(project: str, rng: random.Random) -> str:
    project = nz.collapse_ws(project).strip(" .")
    if not project:
        return ""
    first = project.split()[0].lower()
    if first.endswith("ed") or first in ("built", "made", "wrote", "led", "shipped", "ran", "won", "set"):
        return rng.choice(["Recently I " + _lower_first(project) + ".", "One thing I did recently: I " + _lower_first(project) + "."])
    sep = next((x for x in ("|", " - ", " – ", " — ", ": ") if x in project), "")
    if sep:
        name, _, rest = project.partition(sep)
        skills = extract_skills(rest)
        if name.strip() and skills:
            return rng.choice(
                [
                    f"One project I'm happy with is {name.strip()}, which I built with {human_join(skills[:3])}.",
                    f"Recently I built {name.strip()} using {human_join(skills[:3])}.",
                ]
            )
        project = name.strip() or rest.strip()
    return rng.choice([f"A recent project of mine: {project}.", f"Something I built recently: {project}."])


def compose(ins: Insights, profile: UserProfile, *, note: str = "", contact_name: str = "", variant: int = 0) -> tuple[str, str]:
    """Return (subject, body). Same input + variant -> same email; another variant -> different wording."""
    rng = random.Random(f"{ins.domain}|{ins.role}|{variant}")
    co, role = ins.company_name, ins.role
    first_name = (profile.full_name or "").split()[0] if profile.full_name.strip() else ""

    if contact_name.strip():
        greeting = f"Hi {contact_name.split()[0]},"
    else:
        greeting = rng.choice(["Hi there,", f"Hi {co} team,", "Hello,", f"Hey {co} team,"])

    product = ins.products[0] if ins.products else ""
    if ins.job_title:
        where = "on your careers page" if ins.careers_url else "on your job board"
        opening = rng.choice(
            [
                f"I saw the {ins.job_title} opening {where} and wanted to reach out directly.",
                f"Came across the {ins.job_title} role at {co} and thought I'd write to you instead of only filling out the form.",
                f"I noticed you're hiring for a {ins.job_title}, and it lines up really well with what I've been working on.",
                f"Saw that {co} is looking for a {ins.job_title}, so I wanted to say hi.",
            ]
        )
    elif product:
        opening = rng.choice(
            [
                f"I've been looking at {product} and I like what {co} is building, so I wanted to reach out about {role} roles.",
                f"I was going through {co}'s site, {product} especially, and wanted to ask if you're open to a {role} right now.",
            ]
        )
    else:
        opening = rng.choice(
            [
                f"I'm reaching out to see if {co} is looking for a {role} right now.",
                f"I came across {co} recently and wanted to ask if there's room for a {role} on the team.",
                f"Quick note to ask whether {co} has any openings for a {role}.",
            ]
        )

    skills = human_join(ins.my_skills[:3])
    if ins.shared and ins.job_title:
        fit = rng.choice(
            [
                f"The role asks for {skills}, and that's most of what I've been working with.",
                f"Most of my work is in {skills}, which is pretty much what the role asks for.",
                f"I work mostly with {skills}, so the role felt like a natural fit.",
            ]
        )
    elif ins.shared:
        fit = rng.choice(
            [
                f"It looks like your team uses {skills}, which is what I work with day to day.",
                f"Your stack looks a lot like mine. I mostly build with {skills}.",
                f"I noticed you work with {skills}, and that's where most of my experience is.",
            ]
        )
    elif skills:
        fit = rng.choice([f"Most of my work is in {skills}.", f"I mostly build with {skills}."])
    else:
        fit = ""

    proof = _project_line(ins.project, rng) if ins.project else ""
    if not proof and ins.internship:
        proof = rng.choice(
            [f"I've also done an internship: {ins.internship.rstrip('.')}.", f"Experience-wise, {ins.internship.rstrip('.')}."]
        )

    early = ""
    if ins.early_career_ok and set(profile.experience_levels or []) & {"fresher", "entry-level", "0-2 years"} and rng.random() < 0.5:
        early = "The posting looks open to people early in their career, which is where I am."

    ask = rng.choice(
        [
            "I've attached my resume. Would you be open to a quick chat?",
            "My resume's attached. Happy to share more or hop on a short call if that helps.",
            "Resume's attached. Let me know if it makes sense to talk.",
            "I've attached my resume, and I'd love to hear if there's a fit.",
        ]
    )
    sign = rng.choice(["Thanks,", "Thanks!", "Best,", "Cheers,"])
    links = [u for u in (profile.portfolio_url, profile.github_url, profile.linkedin_url) if u.strip()]
    link_line = " · ".join(re.sub(r"^https?://(www\.)?", "", u.strip()).rstrip("/") for u in links[:2])

    if note.strip() and proof:  # "Recently I built X. I built Y." -> "... I also built Y."
        note = re.sub(r"^I (built|made|created|developed|worked|shipped|wrote|led|designed|deployed|won)\b", r"I also \1", note.strip())
    para2 = " ".join(x for x in (fit, proof, _sentence(note) if note.strip() else "", early) if x)
    parts = [greeting, opening, para2, ask, sign + "\n" + (profile.full_name or first_name)]
    body = "\n\n".join(p for p in parts if p)
    if link_line:
        body += "\n" + link_line
    if profile.include_opt_out_line:
        body += "\n\n" + OPT_OUT_LINE

    subject = rng.choice(
        [f"{role} at {co}", f"About the {role} role", f"Interested in the {role} role"]
        if ins.job_title
        else [f"{role} at {co}?", f"Any room for a {role} at {co}?", f"Reaching out about {role} roles"]
    )
    return subject[:300], body


# ---------------------------------------------------------------- job queue (in memory; feeds the toasts)

ACTIVE = ("researching", "queued", "sending")
DONE_OK = ("sent", "gmail_draft", "test_sent")


@dataclass
class SmartJob:
    id: str
    raw: str
    domain: str
    to_email: str = ""
    role_hint: str = ""
    note: str = ""
    status: str = "researching"  # researching|ready|queued|sending|sent|gmail_draft|test_sent|saved|cancelled|error
    step: str = "Starting…"
    message: str = ""
    error: str = ""  # shown in the editor when the email could not be created (bad address, already emailed …)
    reasons: list[str] = field(default_factory=list)
    insights: dict[str, Any] = field(default_factory=dict)
    subject: str = ""
    body: str = ""
    variant: int = 0
    draft_id: int | None = None
    content_hash: str = ""
    send_at: float = 0.0
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    dismissed: bool = False
    actor: str = "owner"
    ip: str = ""

    @property
    def title(self) -> str:
        name = self.insights.get("company_name") or self.domain
        return f"{name}" + (f" · {self.insights.get('role')}" if self.insights.get("role") else "")

    def public(self, queue_pos: int = 0) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "title": self.title,
            "step": self.step,
            "message": self.message,
            "reasons": self.reasons[:4],
            "to": self.to_email,
            "send_in": max(0, round(self.send_at - time.time())) if self.status == "queued" else None,
            "queue_pos": queue_pos,
            "draft_id": self.draft_id,
            "active": self.status in ACTIVE,
            "updated": self.updated,
        }


_JOBS: dict[str, SmartJob] = {}
_JOBS_LOCK = threading.RLock()
_worker: threading.Thread | None = None


def _update(job: SmartJob, **kw: Any) -> None:
    with _JOBS_LOCK:
        for k, v in kw.items():
            setattr(job, k, v)
        job.updated = time.time()


def get_job(job_id: str) -> SmartJob | None:
    with _JOBS_LOCK:
        return _JOBS.get(job_id)


def _prune() -> None:
    cutoff = time.time() - JOB_TTL_SECONDS
    for jid in [j.id for j in _JOBS.values() if j.updated < cutoff and j.status not in ACTIVE]:
        del _JOBS[jid]
    finished = sorted((j for j in _JOBS.values() if j.status not in ACTIVE and j.status != "ready"), key=lambda j: j.updated)
    for j in finished[: max(0, len(_JOBS) - MAX_JOBS)]:
        del _JOBS[j.id]


def notifications() -> list[dict[str, Any]]:
    """Toast feed: everything not dismissed, newest first; queued emails carry their place in the send queue."""
    with _JOBS_LOCK:
        _prune()
        queued = sorted((j for j in _JOBS.values() if j.status == "queued"), key=lambda j: j.send_at)
        pos = {j.id: i + 1 for i, j in enumerate(queued)}
        jobs = sorted((j for j in _JOBS.values() if not j.dismissed), key=lambda j: j.created, reverse=True)
        return [j.public(pos.get(j.id, 0)) for j in jobs]


def dismiss(job_id: str) -> bool:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is None or job.status in ACTIVE:
            return False
        job.dismissed = True
        return True


def start(raw: str, email: str = "", role: str = "", *, actor: str = "owner", ip: str = "", background: bool = True) -> SmartJob:
    """Parse the input and start research + writing. Raises ResearchError when no company website can be found."""
    p = parse_input(raw, email, role)
    if not p.domain:
        raise ResearchError("Add the company's website (like acme.com or a careers page link) or an email at their domain.")
    job = SmartJob(id=secrets.token_urlsafe(9), raw=raw[:4000], domain=p.domain, to_email=p.email, role_hint=p.role, note=p.note)
    job.step = f"Reading {p.domain}…"
    job.actor, job.ip = actor, ip
    with _JOBS_LOCK:
        _prune()
        _JOBS[job.id] = job
    if background:
        threading.Thread(target=run_research, args=(job.id,), name=f"smart-email-{job.id}", daemon=True).start()
    else:
        run_research(job.id)
    return job


def run_research(job_id: str) -> None:
    job = get_job(job_id)
    if job is None:
        return
    try:
        with SessionLocal() as db:
            company, problem = research(db, job.domain, actor=job.actor)
            _update(job, step="Matching openings with your skills…")
            ins = analyze(db, company, job.domain, job.role_hint, problem)
            _update(job, step="Writing the email…")
            profile = get_profile(db)
            contact = db.query(Contact).filter(Contact.email == job.to_email).first() if job.to_email else None
            subject, body = compose(ins, profile, note=job.note, contact_name=contact.name if contact else "")
            to = job.to_email or ins.recruiter_email
            found = (
                f"{len(ins.openings)} matching opening{'' if len(ins.openings) == 1 else 's'}" if ins.openings else "no matching openings"
            )
            msg = f"Draft ready: {found}" + (f", {len(ins.shared)} shared skills." if ins.shared else ".")
            if problem:
                msg = f"Couldn't read much of {job.domain} ({problem}). Wrote it from your profile, so check it."
            _update(job, status="ready", step="", insights=ins.as_dict(), subject=subject, body=body, to_email=to, message=msg)
    except Exception as exc:  # pragma: no cover - surfaced in the toast instead of a silent thread death
        log.exception("smart email job %s failed", job_id)
        _update(job, status="error", step="", message=f"Something went wrong while researching {job.domain}: {exc}")


def rewrite(job_id: str) -> SmartJob | None:
    """Another wording from the same research."""
    job = get_job(job_id)
    if job is None or job.status != "ready":
        return job
    with SessionLocal() as db:
        ins = Insights(**job.insights)
        contact = db.query(Contact).filter(Contact.email == job.to_email).first() if job.to_email else None
        subject, body = compose(ins, get_profile(db), note=job.note, contact_name=contact.name if contact else "", variant=job.variant + 1)
    _update(job, subject=subject, body=body, variant=job.variant + 1)
    return job


def queue(db: Session, job: SmartJob, to: str, subject: str, body: str, *, send: bool = True, delay: float | None = None) -> SmartJob:
    """Create the draft now (all checks run). ``send``: queue it for delivery after ``delay`` seconds; else keep it."""
    if job.status != "ready":
        return job
    _update(job, to_email=eu.normalize_email(to), subject=subject, body=body, error="")
    company = db.get(Company, job.insights["company_id"]) if job.insights.get("company_id") else None
    with qs._LOCK:
        prepared = qs.prepare(
            db,
            to,
            job.insights.get("role") or job.role_hint or "Open role",
            company=company,
            subject=subject,
            body=body,
            notes=f"Created with Smart Email after researching {job.domain}.",
            source="Smart Email",
            actor=job.actor,
            ip=job.ip,
        )
    draft = prepared.draft
    if prepared.status == "error":
        _update(job, error=prepared.message, draft_id=draft.id if draft else None)
        return job  # stays "ready": fix the address in the editor and try again
    if prepared.status == "saved" or not send:
        assert draft is not None
        msg = prepared.message if prepared.status == "saved" else f"Saved as a draft for {job.to_email}. Nothing was sent."
        _update(job, status="saved", message=msg, reasons=prepared.reasons, draft_id=draft.id)
        return job
    assert draft is not None
    when = SEND_DELAY_SECONDS if delay is None else delay
    _update(
        job,
        status="queued",
        draft_id=draft.id,
        content_hash=ds.content_hash(draft),
        send_at=time.time() + when,
        message=f"Queued for {job.to_email}. Sends in about {round(when)}s, so you can still cancel.",
        reasons=[],
    )
    _ensure_worker()
    return job


def cancel(job_id: str) -> bool:
    job = get_job(job_id)
    with _JOBS_LOCK:
        if job is None or job.status != "queued":
            return False
        _update(job, status="cancelled", message="Cancelled. It's kept as a draft, so you can send it later from Email Tracking.")
        return True


def send_now(job_id: str) -> bool:
    job = get_job(job_id)
    with _JOBS_LOCK:
        if job is None or job.status != "queued":
            return False
        job.send_at = time.time()
    _ensure_worker()
    return True


def deliver_job(job_id: str, gmail_factory: ds.GmailFactory | None = None) -> None:
    job = get_job(job_id)
    with _JOBS_LOCK:
        if job is None or job.status != "queued":
            return
        _update(job, status="sending", step="Sending…", message="")
    try:
        with SessionLocal() as db, qs._LOCK:
            draft = db.get(EmailDraft, job.draft_id)
            if draft is None:
                _update(job, status="error", step="", message="The draft was deleted, so nothing was sent.")
                return
            company = db.get(Company, draft.application.company_id) if draft.application.company_id else None
            prepared = qs.QuickSendResult("ready", "", draft=draft, contact=draft.contact, company=company, subject=draft.subject)
            res = qs.deliver(
                db, prepared, gmail_factory=gmail_factory or GMAIL_FACTORY, actor=job.actor, ip=job.ip, expected_hash=job.content_hash
            )
        status = res.status if res.status in DONE_OK else "saved"
        _update(job, status=status, step="", message=res.message, reasons=res.reasons)
    except Exception as exc:  # pragma: no cover
        log.exception("smart email send %s failed", job_id)
        _update(job, status="error", step="", message=f"Sending failed: {exc}. The email is kept as a draft.")


def due_jobs(now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    with _JOBS_LOCK:
        return [j.id for j in sorted(_JOBS.values(), key=lambda j: j.send_at) if j.status == "queued" and j.send_at <= now]


def _worker_loop() -> None:
    global _worker
    while True:
        for jid in due_jobs():
            deliver_job(jid)  # one at a time: the queue order is the send order
        with _JOBS_LOCK:
            if not any(j.status == "queued" for j in _JOBS.values()):
                _worker = None
                return
        time.sleep(1)


def _ensure_worker() -> None:
    global _worker
    if not AUTO_WORKER:
        return
    with _JOBS_LOCK:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_worker_loop, name="smart-email-queue", daemon=True)
            _worker.start()


def reset_for_tests() -> None:
    with _JOBS_LOCK:
        _JOBS.clear()
