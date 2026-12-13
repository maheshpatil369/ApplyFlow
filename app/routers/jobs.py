"""Job discovery list, job detail, review actions, manual add, and "run discovery now"."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, get_db, utcnow
from app.deps import client_ip, csrf_protect, flash, form_int, is_htmx, redirect, render, require_user, safe_back
from app.models import JOB_STATUSES, Application, Contact, JobPosting, JobSource
from app.services.common import add_event, audit, get_profile, local_today, set_stage
from app.services.discovery import leads_today, run_all, upsert_job
from app.services.drafts import DraftError, application_for_job, contact_from_job, create_draft, default_template
from app.services.normalize import is_http_url
from app.services.resumes import all_resumes, recommend_resume
from app.services.scoring import Preferences
from app.sources.adapters import jobpostings_from_html
from app.sources.base import PoliteHttp, RawJob, SourceError, parse_iso

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])

PAGE_SIZE = 25
SORTS = {
    "score": (JobPosting.relevance_score.desc(), JobPosting.first_seen_at.desc()),
    "newest": (JobPosting.first_seen_at.desc(),),
    "posted": (JobPosting.posted_at.desc().nulls_last(), JobPosting.first_seen_at.desc()),
    "company": (JobPosting.company.asc(), JobPosting.title.asc()),
}


def _filters(request: Request) -> dict[str, str]:
    q = request.query_params
    return {k: q.get(k, "") for k in ("q", "status", "source", "mode", "fresher", "min_score", "sort", "today")}


@router.get("/jobs")
def job_list(request: Request, page: int = 1, db: Session = Depends(get_db)) -> Response:
    f = _filters(request)
    stmt = select(JobPosting)
    status = f["status"] or "active"
    if status == "active":
        stmt = stmt.where(JobPosting.status.in_(("New", "Reviewed", "Saved")))
    elif status in JOB_STATUSES:
        stmt = stmt.where(JobPosting.status == status)
    if f["q"]:
        like = f"%{f['q'][:100]}%"
        stmt = stmt.where(or_(JobPosting.title.ilike(like), JobPosting.company.ilike(like), JobPosting.location.ilike(like)))
    if f["source"].isdigit():
        stmt = stmt.where(JobPosting.source_id == int(f["source"]))
    if f["mode"] in ("remote", "hybrid", "onsite"):
        stmt = stmt.where(JobPosting.work_mode == f["mode"])
    if f["fresher"] == "yes":
        stmt = stmt.where(JobPosting.fresher_eligible.is_(True))
    if f["min_score"].isdigit():
        stmt = stmt.where(JobPosting.relevance_score >= int(f["min_score"]))
    if f["today"] == "1":
        from app.services.common import local_day_bounds_utc

        start, end = local_day_bounds_utc(local_today())
        stmt = stmt.where(JobPosting.first_seen_at >= start, JobPosting.first_seen_at < end)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    page = max(page, 1)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    order = SORTS.get(f["sort"] or "score", SORTS["score"])
    jobs = db.scalars(stmt.order_by(*order).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()
    sources = db.scalars(select(JobSource).order_by(JobSource.name)).all()
    profile = get_profile(db)
    ctx = {
        "jobs": jobs,
        "f": f,
        "status": status,
        "statuses": JOB_STATUSES,
        "page": page,
        "pages": pages,
        "total": total,
        "sources": sources,
        "today_count": leads_today(db),
        "target": (profile.daily_lead_target_min, profile.daily_lead_target_max),
        "nav": "jobs",
    }
    template = "jobs/_table.html" if is_htmx(request) and request.headers.get("hx-target") == "job-table" else "jobs/list.html"
    return render(request, db, template, ctx)


def _job_or_404(db: Session, job_id: int) -> JobPosting:
    job = db.get(JobPosting, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


@router.get("/jobs/new")
def job_new_form(request: Request, db: Session = Depends(get_db)) -> Response:
    return render(request, db, "jobs/new.html", {"nav": "jobs"})


@router.post("/jobs/new")
async def job_new(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    url = str(form.get("job_url", "")).strip()
    if not is_http_url(url):
        flash(request, "Enter the official job URL (http/https).", "error")
        return redirect("/jobs/new")
    title = str(form.get("title", "")).strip()
    company = str(form.get("company", "")).strip()
    raw: RawJob | None = None
    if form.get("fetch_structured"):
        # One polite fetch of the page the user pasted; robots.txt enforced; JSON-LD only.
        try:
            with PoliteHttp(min_interval=2, timeout=20) as http:
                resp = http.get(url, check_robots=True)
            found = jobpostings_from_html(resp.text, url, company)
            raw = found[0] if found else None
            if raw is None:
                flash(request, "No structured job data on that page; fill the fields manually.", "warning")
        except SourceError as exc:
            flash(request, f"Could not read the page: {exc}. Fill the fields manually.", "warning")
    if raw is None:
        if not title or not company:
            flash(request, "Title and company are required.", "error")
            return redirect("/jobs/new")
        raw = RawJob(external_id=url, title=title, company=company, job_url=url)
    raw.title = title or raw.title
    raw.company = company or raw.company
    raw.location = str(form.get("location", "")).strip() or raw.location
    raw.description = str(form.get("description", "")).strip() or raw.description
    raw.posted_at = parse_iso(str(form.get("posted_at", ""))) or raw.posted_at
    raw.closes_at = parse_iso(str(form.get("closes_at", ""))) or raw.closes_at
    raw.listing_url = url
    prefs = Preferences.from_profile(get_profile(db))
    result = upsert_job(db, raw, prefs, None, utcnow(), origin="manual", keep_filtered=True)
    job = result.job
    assert job is not None
    email = str(form.get("recruitment_email", "")).strip().lower()
    email_source = str(form.get("recruitment_email_source", "")).strip()
    if email:
        from app.services.email_utils import is_valid_email_syntax

        if not is_valid_email_syntax(email):
            flash(request, "Recruitment email is not valid; it was not saved.", "warning")
        elif not is_http_url(email_source):
            flash(request, "A recruitment email needs the public page where it was published; it was not saved.", "warning")
        else:
            job.recruitment_email = email
            job.recruitment_email_source_url = email_source
            job.recruitment_email_found_at = utcnow()
    db.commit()
    flash(request, "Job already existed — updated." if result.outcome == "updated" else "Job added.", "success")
    return redirect(f"/jobs/{job.id}")


@router.get("/jobs/{job_id}")
def job_detail(job_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    job = _job_or_404(db, job_id)
    if job.status == "New":
        job.status = "Reviewed"
        db.commit()
    app = db.scalar(select(Application).where(Application.job_id == job.id))
    rec = recommend_resume(all_resumes(db), job.title, job.skills or [], job.description)
    duplicate_of = db.get(JobPosting, job.duplicate_of_id) if job.duplicate_of_id else None
    return render(
        request,
        db,
        "jobs/detail.html",
        {
            "job": job,
            "app": app,
            "rec": rec,
            "duplicate_of": duplicate_of,
            "today": local_today(),
            "job_contacts": _job_contacts(db, job),
            "nav": "jobs",
        },
    )


def _job_contacts(db: Session, job: JobPosting) -> list[Contact]:
    from app.models import ContactJob

    return list(db.scalars(select(Contact).join(ContactJob, ContactJob.contact_id == Contact.id).where(ContactJob.job_id == job.id)).all())


@router.post("/jobs/{job_id}/status")
async def job_status(job_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    job = _job_or_404(db, job_id)
    form = await request.form()
    status = str(form.get("status", ""))
    if status not in ("New", "Reviewed", "Saved", "Not Relevant", "Expired"):
        raise HTTPException(400, "Invalid status")
    job.status = status
    db.commit()
    if is_htmx(request) and form.get("row"):
        return render(request, db, "jobs/_row.html", {"job": job})
    flash(request, f"Marked as {status}.", "success")
    return redirect(safe_back(form.get("back"), f"/jobs/{job.id}"))


@router.get("/jobs/{job_id}/open")
def job_open(job_id: int, db: Session = Depends(get_db)) -> Response:
    job = _job_or_404(db, job_id)
    target = job.apply_url or job.job_url
    if not is_http_url(target):
        raise HTTPException(400, "This job has no valid official URL")
    app = db.scalar(select(Application).where(Application.job_id == job.id))
    if app is not None:
        add_event(db, app, "opened_official_link", target)
    if job.status == "New":
        job.status = "Reviewed"
    db.commit()
    return RedirectResponse(target, status_code=303)


@router.post("/jobs/{job_id}/applied")
async def job_applied(job_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    job = _job_or_404(db, job_id)
    form = await request.form()
    app = application_for_job(db, job)
    try:
        applied_on = date.fromisoformat(str(form.get("applied_on") or local_today().isoformat()))
    except ValueError:
        applied_on = local_today()
    app.portal_applied_at = applied_on
    app.portal_reference = str(form.get("portal_reference", "")).strip()[:200]
    notes = str(form.get("notes", "")).strip()
    if notes:
        app.notes = notes[:5000]
    nf = str(form.get("next_followup_on", "")).strip()
    if nf:
        try:
            app.next_followup_on = date.fromisoformat(nf)
        except ValueError:
            pass
    job.status = "Applied"
    app.application_method = app.application_method or "Company website"
    add_event(db, app, "portal_applied", f"Applied on official site{' (ref ' + app.portal_reference + ')' if app.portal_reference else ''}")
    set_stage(db, app, "Applied", "applied on the official site", only_forward=True)
    audit(db, "job.applied", "job", job.id, actor=request.state.user.username, ip=client_ip(request))
    db.commit()
    flash(request, "Marked as applied. Your application is tracked in Job Applications.", "success")
    return redirect(f"/jobs/{job.id}")


@router.post("/jobs/{job_id}/draft")
async def job_create_draft(job_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    job = _job_or_404(db, job_id)
    form = await request.form()
    try:
        contact = contact_from_job(db, job)
        app = application_for_job(db, job)
        kind = str(form.get("kind") or ("internship" if "intern" in job.title.lower() else "application"))
        tid = form_int(form, "template_id")
        from app.models import EmailTemplate

        template = db.get(EmailTemplate, tid) if tid else default_template(db, kind)
        if template is None:
            raise DraftError("No template available.")
        from app.models import EmailDraft

        existing = db.scalar(
            select(EmailDraft).where(
                EmailDraft.application_id == app.id,
                EmailDraft.kind == "initial",
                EmailDraft.status.in_(("draft", "failed", "unknown", "sending", "gmail_draft", "sent")),
            )
        )
        if existing is not None:
            db.commit()
            flash(request, "An application email already exists for this job — opening it.", "info")
            return redirect(f"/drafts/{existing.id}")
        draft = create_draft(db, app, contact, template)
        db.commit()
    except DraftError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/jobs/{job.id}")
    flash(request, "Draft created. Review every detail before approving.", "success")
    return redirect(f"/drafts/{draft.id}")


def _run_discovery_background() -> None:
    with SessionLocal() as db:
        run_all(db, trigger="manual", discovery_hour=get_settings().discovery_hour)


@router.post("/jobs/discover")
def discover_now(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)) -> Response:
    active = db.scalar(
        select(func.count(JobSource.id)).where(JobSource.enabled.is_(True), JobSource.paused.is_(False), JobSource.adapter_type != "manual")
    )
    if not active:
        flash(request, "No active sources. Add a compliant source first.", "warning")
        return redirect("/sources")
    background.add_task(_run_discovery_background)
    audit(db, "discovery.manual_run", actor=request.state.user.username, ip=client_ip(request))
    db.commit()
    flash(
        request,
        f"Discovery started for {active} source(s). Results appear here as each source finishes — check Sources for status.",
        "info",
    )
    return redirect("/sources")
