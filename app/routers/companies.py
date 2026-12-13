"""Company Research & company profile pages (overview, careers, openings with match scores, contacts, history)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import client_ip, csrf_protect, flash, form_bool, redirect, render, require_user
from app.models import (
    COMPANY_STATUSES,
    Application,
    ApplicationEvent,
    AuditLog,
    Company,
    Contact,
    EmailDraft,
    FollowUp,
    InboundMessage,
    OutreachCampaign,
)
from app.security import rate_limiter
from app.services import normalize as nz
from app.services.common import audit, get_profile
from app.services.company_research import (
    ATS_LABELS,
    SUPPORTED_ATS,
    ResearchError,
    company_jobs,
    find_or_create_company,
    normalize_domain,
    research_company,
)
from app.services.matching import match_job, rank
from app.services.referrals import referral_links
from app.services.resumes import all_resumes

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


def _company(db: Session, cid: int) -> Company:
    c = db.get(Company, cid)
    if c is None:
        raise HTTPException(404, "Company not found")
    return c


def _stats(db: Session, company_ids: list[int]) -> dict[int, dict[str, int]]:
    out: dict[int, dict[str, int]] = {cid: {"jobs": 0, "contacts": 0, "sent": 0, "replies": 0} for cid in company_ids}
    if not company_ids:
        return out
    from app.models import JobPosting

    for cid, n in db.execute(
        select(JobPosting.company_id, func.count(JobPosting.id))
        .where(JobPosting.company_id.in_(company_ids), JobPosting.status.not_in(("Expired", "Duplicate")))
        .group_by(JobPosting.company_id)
    ):
        if cid is not None:
            out[cid]["jobs"] = n
    for cid, n in db.execute(
        select(Contact.company_id, func.count(Contact.id)).where(Contact.company_id.in_(company_ids)).group_by(Contact.company_id)
    ):
        if cid is not None:
            out[cid]["contacts"] = n
    for cid, n in db.execute(
        select(Application.company_id, func.count(EmailDraft.id))
        .join(EmailDraft, EmailDraft.application_id == Application.id)
        .where(Application.company_id.in_(company_ids), EmailDraft.status == "sent")
        .group_by(Application.company_id)
    ):
        if cid is not None:
            out[cid]["sent"] = n
    for cid, n in db.execute(
        select(Application.company_id, func.count(Application.id))
        .where(Application.company_id.in_(company_ids), Application.replied_at.is_not(None))
        .group_by(Application.company_id)
    ):
        if cid is not None:
            out[cid]["replies"] = n
    return out


@router.get("/companies")
def company_list(request: Request, q: str = "", status: str = "", db: Session = Depends(get_db)) -> Response:
    stmt = select(Company)
    if q:
        like = f"%{q[:100]}%"
        stmt = stmt.where(or_(Company.name.ilike(like), Company.domain.ilike(like)))
    if status in COMPANY_STATUSES:
        stmt = stmt.where(Company.status == status)
    companies = db.scalars(stmt.order_by(Company.updated_at.desc()).limit(300)).all()
    return render(
        request,
        db,
        "companies/list.html",
        {
            "companies": companies,
            "stats": _stats(db, [c.id for c in companies]),
            "q": q,
            "status": status,
            "statuses": COMPANY_STATUSES,
            "nav": "companies",
        },
    )


@router.post("/companies")
async def company_create(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    name = nz.collapse_ws(str(form.get("name", "")))[:200]
    raw_domain = str(form.get("domain", "")).strip()
    domain = None
    if raw_domain:
        try:
            domain = normalize_domain(raw_domain)
        except ResearchError as exc:
            flash(request, str(exc), "error")
            return redirect("/companies")
    if not name and not domain:
        flash(request, "Enter a company name or website.", "error")
        return redirect("/companies")
    company = find_or_create_company(db, name, domain)
    audit(db, "company.saved", "company", company.id, actor=request.state.user.username, ip=client_ip(request))
    db.commit()
    if domain and form_bool(form, "research_now"):
        return await _do_research(request, db, company, form_bool(form, "follow_board"))
    flash(request, f"Saved {company.name}.", "success")
    return redirect(f"/companies/{company.id}")


async def _do_research(request: Request, db: Session, company: Company, follow_board: bool) -> Response:
    if not rate_limiter.hit(f"research:{client_ip(request)}", 12, 600):
        flash(request, "Too many research runs in a short time — wait a few minutes.", "warning")
        return redirect(f"/companies/{company.id}")
    try:
        report = research_company(db, company, follow_board=follow_board, actor=request.state.user.username)
    except ResearchError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/companies/{company.id}")
    if company.research_status == "failed":
        flash(request, f"Could not read {company.domain}: {company.research_error or 'no response'}", "error")
    else:
        jobs = f"{report.jobs_found} opening(s) found ({report.jobs_new} new)" if report.jobs_found else "no published openings found"
        flash(
            request,
            f"Research finished: {len(report.pages_read)} official page(s) read, {jobs}.",
            "success" if not report.errors else "warning",
        )
        for e in report.errors[:2]:
            flash(request, e, "warning")
    return redirect(f"/companies/{company.id}")


@router.post("/companies/{cid}/research")
async def company_research(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    company = _company(db, cid)
    form = await request.form()
    return await _do_research(request, db, company, form_bool(form, "follow_board") or bool(company.source_id))


@router.get("/companies/{cid}")
def company_detail(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    company = _company(db, cid)
    profile = get_profile(db)
    resumes = all_resumes(db)
    jobs = company_jobs(db, company)
    matches = rank([match_job(profile, resumes, j.title, j) for j in jobs])
    jobs_by_id = {j.id: j for j in jobs}
    apps = db.scalars(select(Application).where(Application.company_id == company.id).order_by(Application.updated_at.desc())).all()
    app_ids = [a.id for a in apps] or [0]
    contacts = db.scalars(select(Contact).where(Contact.company_id == company.id).order_by(Contact.email)).all()
    drafts = db.scalars(select(EmailDraft).where(EmailDraft.application_id.in_(app_ids)).order_by(EmailDraft.updated_at.desc())).all()
    inbound = db.scalars(
        select(InboundMessage).where(InboundMessage.application_id.in_(app_ids)).order_by(InboundMessage.received_at.desc())
    ).all()
    followups = db.scalars(select(FollowUp).where(FollowUp.application_id.in_(app_ids))).all()
    campaigns = db.scalars(
        select(OutreachCampaign).where(OutreachCampaign.company_id == company.id).order_by(OutreachCampaign.created_at.desc())
    ).all()
    events = list(
        db.scalars(
            select(ApplicationEvent).where(ApplicationEvent.application_id.in_(app_ids)).order_by(ApplicationEvent.at.desc()).limit(60)
        ).all()
    )
    audits = db.scalars(
        select(AuditLog)
        .where(AuditLog.entity_type == "company", AuditLog.entity_id == str(company.id))
        .order_by(AuditLog.at.desc())
        .limit(20)
    ).all()
    timeline = sorted(
        [
            (
                e.at,
                e.kind.replace("_", " ").capitalize(),
                f"{e.application.job_title}: {e.detail}" if e.application else e.detail,
                e.application_id,
            )
            for e in events
        ]
        + [(a.at, a.action.replace("company.", "Company ").replace("_", " ").capitalize(), "", None) for a in audits],
        key=lambda x: x[0],
        reverse=True,
    )[:60]
    resumes_used = {d.resume.label for d in drafts if d.status == "sent" and d.attach_resume and d.resume}
    return render(
        request,
        db,
        "companies/detail.html",
        {
            "c": company,
            "matches": matches,
            "jobs_by_id": jobs_by_id,
            "apps": apps,
            "contacts": contacts,
            "drafts": drafts,
            "inbound": inbound,
            "followups": followups,
            "campaigns": campaigns,
            "timeline": timeline,
            "resumes_used": sorted(resumes_used),
            "statuses": COMPANY_STATUSES,
            "ats_labels": ATS_LABELS,
            "referral_links": referral_links(company.name, "", get_profile(db)),
            "supported_ats": SUPPORTED_ATS,
            "nav": "companies",
        },
    )


@router.post("/companies/{cid}/status")
async def company_status(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    company = _company(db, cid)
    form = await request.form()
    status = str(form.get("status", ""))
    if status not in COMPANY_STATUSES:
        raise HTTPException(400, "Invalid status")
    old = company.status
    company.status = status
    audit(db, "company.status_changed", "company", company.id, actor=request.state.user.username, old=old, new=status)
    db.commit()
    flash(request, f"Status set to {status}.", "success")
    return redirect(f"/companies/{company.id}")


@router.post("/companies/{cid}/update")
async def company_update(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    company = _company(db, cid)
    form = await request.form()
    name = nz.collapse_ws(str(form.get("name", "")))[:200]
    if name:
        company.name, company.norm_name = name, nz.norm_company(name)
    raw_domain = str(form.get("domain", "")).strip()
    if raw_domain:
        try:
            domain = normalize_domain(raw_domain)
        except ResearchError as exc:
            flash(request, str(exc), "error")
            return redirect(f"/companies/{company.id}")
        clash = db.scalar(select(Company.id).where(Company.domain == domain, Company.id != company.id))
        if clash:
            flash(request, "Another company already uses that domain.", "error")
            return redirect(f"/companies/{company.id}")
        company.domain = domain
    careers = str(form.get("careers_url", "")).strip()
    if careers and not nz.is_http_url(careers):
        flash(request, "The careers page must be an http(s) URL.", "error")
        return redirect(f"/companies/{company.id}")
    company.careers_url = careers[:1500]
    ats = str(form.get("ats_type", ""))
    ident = str(form.get("ats_identifier", "")).strip()[:200]
    if ats and ats not in SUPPORTED_ATS:
        raise HTTPException(400, "Unsupported job board")
    company.ats_type, company.ats_identifier = (ats, ident) if ats and ident else ("", "")
    company.notes = str(form.get("notes", "")).strip()[:5000]
    company.additional_info = str(form.get("additional_info", "")).strip()[:5000]
    audit(db, "company.edited", "company", company.id, actor=request.state.user.username)
    db.commit()
    flash(request, "Company details saved.", "success")
    return redirect(f"/companies/{company.id}")
