"""Company Directory: search/filter, facets, "not applied yet", and transparent recommendations.

Every value shown comes from a stored record (Excel import, company research, discovered jobs or your own edits).
Recommendations only rank companies you already have; they never invent companies, openings or contacts.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.models import Application, Company, Contact, JobPosting, UserProfile
from app.services.company_import import city_terms

SUBMITTED_STAGES = ("Applied", "Assessment", "Interview", "Offer", "Selected", "Rejected", "On Hold")
OPEN_JOB_STATUSES = ("New", "Reviewed", "Saved")
STARTUP_WORDS = ("startup", "remote-first", "start-up")


@dataclass
class DirectoryFilters:
    q: str = ""
    city: str = ""
    industry: str = ""
    company_type: str = ""
    status: str = ""
    priority: str = ""
    skill: str = ""
    role: str = ""
    not_applied: bool = False
    has_contacts: bool = False
    has_openings: bool = False

    @classmethod
    def from_query(cls, params: Any) -> DirectoryFilters:
        def g(k: str) -> str:
            return str(params.get(k, "") or "").strip()[:100]

        return cls(
            q=g("q"),
            city=g("city"),
            industry=g("industry"),
            company_type=g("type"),
            status=g("status"),
            priority=g("priority"),
            skill=g("skill"),
            role=g("role"),
            not_applied=g("not_applied") in ("1", "on", "true"),
            has_contacts=g("has_contacts") in ("1", "on", "true"),
            has_openings=g("has_openings") in ("1", "on", "true"),
        )

    def active(self) -> bool:
        return any(v for v in vars(self).values())


def applied_company_ids(db: Session) -> set[int]:
    return {
        cid
        for (cid,) in db.execute(
            select(Application.company_id).where(Application.company_id.is_not(None), Application.stage.in_(SUBMITTED_STAGES))
        )
        if cid is not None
    }


def _like(col: Any, text: str) -> Any:
    return col.ilike(f"%{text}%")


def filtered(db: Session, f: DirectoryFilters) -> Select[Company]:
    stmt = select(Company)
    if f.q:
        stmt = stmt.where(or_(_like(Company.name, f.q), _like(Company.domain, f.q), _like(Company.description, f.q)))
    if f.city:
        stmt = stmt.where(or_(*[_like(Company.city, t) for t in city_terms(f.city)]))
    if f.industry:
        stmt = stmt.where(_like(Company.industry, f.industry))
    if f.company_type:
        if f.company_type.lower() == "startup":
            stmt = stmt.where(or_(*[_like(Company.company_type, w) for w in STARTUP_WORDS]))
        else:
            stmt = stmt.where(_like(Company.company_type, f.company_type))
    if f.status:
        stmt = stmt.where(Company.status == f.status)
    if f.priority:
        stmt = stmt.where(_like(Company.fit_priority, f.priority))
    if f.skill:
        stmt = stmt.where(
            or_(_like(Company.required_skills, f.skill), _like(Company.description, f.skill), _like(Company.roles_of_interest, f.skill))
        )
    if f.role:
        job_cids = select(JobPosting.company_id).where(_like(JobPosting.title, f.role), JobPosting.company_id.is_not(None))
        stmt = stmt.where(or_(_like(Company.roles_of_interest, f.role), Company.id.in_(job_cids)))
    if f.not_applied:
        ids = applied_company_ids(db)
        if ids:
            stmt = stmt.where(Company.id.not_in(ids))
    if f.has_contacts:
        stmt = stmt.where(Company.id.in_(select(Contact.company_id).where(Contact.company_id.is_not(None))))
    if f.has_openings:
        stmt = stmt.where(Company.id.in_(select(JobPosting.company_id).where(JobPosting.status.in_(OPEN_JOB_STATUSES))))
    return stmt


def facets(db: Session) -> dict[str, list[tuple[str, int]]]:
    """Most common values for the filter menus (cities split on ';')."""
    cities: Counter[str] = Counter()
    types: Counter[str] = Counter()
    industries: Counter[str] = Counter()
    for city, ctype, ind in db.execute(select(Company.city, Company.company_type, Company.industry)):
        for c in (city or "").split(";"):
            if c.strip():
                cities[c.strip()] += 1
        if ctype:
            types[ctype] += 1
        if ind:
            industries[ind] += 1
    return {"cities": cities.most_common(40), "types": types.most_common(25), "industries": industries.most_common(40)}


def city_distribution(db: Session, top: int = 10) -> list[tuple[str, int]]:
    return facets(db)["cities"][:top]


@dataclass
class Recommendation:
    company: Company
    score: int
    reasons: list[str] = field(default_factory=list)
    openings: int = 0


def recommend(db: Session, profile: UserProfile, f: DirectoryFilters, limit: int = 30) -> list[Recommendation]:
    """Rank stored companies you have not applied to. Points are shown as reasons; missing data scores 0."""
    applied = applied_company_ids(db)
    companies = [c for c in db.scalars(filtered(db, f).limit(2000)).all() if c.id not in applied]
    if not companies:
        return []
    ids = [c.id for c in companies]
    open_jobs: dict[int, list[JobPosting]] = {}
    for j in db.scalars(select(JobPosting).where(JobPosting.company_id.in_(ids), JobPosting.status.in_(OPEN_JOB_STATUSES))).all():
        open_jobs.setdefault(j.company_id or 0, []).append(j)
    contact_counts = dict(
        db.execute(select(Contact.company_id, func.count(Contact.id)).where(Contact.company_id.in_(ids)).group_by(Contact.company_id)).all()
    )
    my_skills = [s.lower() for s in (profile.skills or [])]
    my_places = [p.lower() for p in (profile.preferred_locations or [])]
    my_roles = [r.lower() for r in (profile.target_roles or [])]
    out: list[Recommendation] = []
    for c in companies:
        rec = Recommendation(company=c, score=0)
        text = f"{c.required_skills} {c.description} {' '.join(c.tech_focus or [])} {c.roles_of_interest}".lower()
        shared = [s for s in my_skills if s and s in text]
        if shared:
            pts = min(30, 6 * len(shared))
            rec.score += pts
            rec.reasons.append(f"+{pts} skills you have: {', '.join(shared[:5])}")
        jobs = open_jobs.get(c.id, [])
        if jobs:
            best = max(j.relevance_score for j in jobs)
            pts = 25 if best >= 60 else 15
            rec.score += pts
            rec.openings = len(jobs)
            rec.reasons.append(f"+{pts} {len(jobs)} open job{'s' if len(jobs) != 1 else ''} saved (best match {best})")
        city_low = c.city.lower()
        place_hit = next((p for p in my_places for t in city_terms(p) if t and t in city_low), "")
        if place_hit:
            rec.score += 15
            rec.reasons.append(f"+15 office in {place_hit.title()}")
        role_text = f"{c.roles_of_interest} {' '.join(j.title for j in jobs)}".lower()
        role_hit = next((r for r in my_roles if r and any(w in role_text for w in r.split("/") if len(w) > 3)), "")
        if role_hit:
            rec.score += 10
            rec.reasons.append(f"+10 hires for {role_hit}")
        if c.fresher_info and not c.fresher_info.lower().startswith(("no", "rare")):
            rec.score += 8
            rec.reasons.append(f"+8 fresher hiring: {c.fresher_info[:60]}")
        prio = c.fit_priority.lower().replace("priority", "p").replace(" ", "")
        if prio in ("p1", "1"):
            rec.score += 10
            rec.reasons.append("+10 marked priority 1 in your sheet")
        if contact_counts.get(c.id):
            rec.score += 5
            rec.reasons.append(f"+5 {contact_counts[c.id]} HR contact(s) saved")
        if c.careers_url:
            rec.score += 2
            rec.reasons.append("+2 careers page known")
        if rec.score:
            out.append(rec)
    out.sort(key=lambda r: (-r.score, r.company.name.lower()))
    return out[:limit]


def match_company(db: Session, name: str) -> Company | None:
    """An existing directory company with this (normalised) name, whatever its domain."""
    from app.services import normalize as nz

    key = nz.norm_company(name)
    if not key:
        return None
    return db.scalar(select(Company).where(Company.norm_name == key).order_by(Company.id).limit(1))


def get_or_add_company(db: Session, name: str) -> Company:
    from app.services.company_research import find_or_create_company

    return match_company(db, name) or find_or_create_company(db, name, None)
