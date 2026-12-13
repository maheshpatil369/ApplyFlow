"""Referral Finder: LinkedIn people-search links per company/job, and the people you saved from them."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import csrf_protect, render, require_user
from app.models import CONTACT_STATUSES, Company, Contact, ContactJob, JobPosting
from app.services.common import get_profile
from app.services.normalize import norm_company
from app.services.referrals import college_of, referral_links

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/referrals")
def referral_finder(
    request: Request, company: str = "", role: str = "", job_id: int | None = None, db: Session = Depends(get_db)
) -> Response:
    profile = get_profile(db)
    job = db.get(JobPosting, job_id) if job_id else None
    if job is not None:
        company = company or job.company
        role = role or job.title
    company, role = company.strip()[:200], role.strip()[:200]
    links = referral_links(company, role, profile) if company else []
    contacts: list[Contact] = []
    jobs: list[JobPosting] = []
    if company:
        key = norm_company(company)
        contacts = list(
            db.scalars(
                select(Contact).where(func.lower(Contact.company) == company.lower()).order_by(Contact.updated_at.desc()).limit(100)
            ).all()
        )
        if job is not None:
            linked = db.scalars(
                select(Contact).join(ContactJob, ContactJob.contact_id == Contact.id).where(ContactJob.job_id == job.id)
            ).all()
            contacts = list({c.id: c for c in [*linked, *contacts]}.values())
        jobs = list(
            db.scalars(
                select(JobPosting)
                .where(JobPosting.norm_company == key, JobPosting.status.not_in(("Expired", "Duplicate", "Not Relevant")))
                .order_by(JobPosting.relevance_score.desc(), JobPosting.first_seen_at.desc())
                .limit(15)
            ).all()
        )
    # Quick picks: companies you research plus companies with good recent jobs.
    picks = [n for (n,) in db.execute(select(Company.name).order_by(Company.updated_at.desc()).limit(20))]
    picks += [
        n
        for (n,) in db.execute(
            select(JobPosting.company)
            .where(JobPosting.status.in_(("New", "Reviewed", "Saved")), JobPosting.company != "Not listed")
            .group_by(JobPosting.company)
            .order_by(func.max(JobPosting.relevance_score).desc())
            .limit(20)
        )
    ]
    picks = list(dict.fromkeys(p for p in picks if p))[:24]
    return render(
        request,
        db,
        "referrals/index.html",
        {
            "company": company,
            "role": role,
            "job": job,
            "links": links,
            "contacts": contacts,
            "jobs": jobs,
            "picks": picks,
            "college": college_of(profile),
            "statuses": CONTACT_STATUSES,
            "nav": "referrals",
        },
    )
