"""Job Applications: list, detail with full timeline, manual records, and Sending Queue."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import csrf_protect, flash, form_int, redirect, render, require_user, safe_back
from app.models import APPLICATION_STAGES, EMAIL_STATUSES, Application, Contact, EmailDraft, EmailSendEvent, EmailTemplate, InboundMessage
from app.services import normalize as nz
from app.services.common import add_event, get_profile, local_today, set_stage
from app.services.drafts import DraftError, check_draft, create_draft, default_template, live_sent_today
from app.services.followups import FollowUpError, set_followup_status

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/applications")
def app_list(request: Request, q: str = "", status: str = "", stage: str = "", db: Session = Depends(get_db)) -> Response:
    stmt = select(Application)
    if q:
        like = f"%{q[:100]}%"
        stmt = stmt.where(or_(Application.company.ilike(like), Application.job_title.ilike(like)))
    if status in EMAIL_STATUSES:
        stmt = stmt.where(Application.email_status == status)
    if stage in APPLICATION_STAGES:
        stmt = stmt.where(Application.stage == stage)
    apps = db.scalars(stmt.order_by(Application.updated_at.desc()).limit(300)).all()
    return render(
        request,
        db,
        "applications/list.html",
        {
            "apps": apps,
            "q": q,
            "status": status,
            "stage": stage,
            "stages": APPLICATION_STAGES,
            "statuses": EMAIL_STATUSES,
            "nav": "applications",
        },
    )


@router.get("/applications/board")
def app_board(request: Request, q: str = "", db: Session = Depends(get_db)) -> Response:
    """Kanban board: one column per stage."""
    stmt = select(Application)
    if q:
        like = f"%{q[:100]}%"
        stmt = stmt.where(or_(Application.company.ilike(like), Application.job_title.ilike(like)))
    columns: dict[str, list[Application]] = {s: [] for s in APPLICATION_STAGES}
    for a in db.scalars(stmt.order_by(Application.updated_at.desc()).limit(1000)).all():
        columns.setdefault(a.stage, []).append(a)
    return render(request, db, "applications/board.html", {"columns": columns, "stages": APPLICATION_STAGES, "q": q, "nav": "applications"})


@router.get("/applications/calendar")
def app_calendar(request: Request, db: Session = Depends(get_db)) -> Response:
    """Agenda of dated events: interviews, follow-ups due and applications submitted (past 14 / next 45 days)."""
    from datetime import timedelta

    from app.models import Interview
    from app.services.common import local_date_of

    today = local_today()
    start, end = today - timedelta(days=14), today + timedelta(days=45)
    days: dict[date, list[dict[str, object]]] = {}
    for iv in db.scalars(select(Interview).where(Interview.scheduled_at.is_not(None), Interview.status != "cancelled")).all():
        if iv.scheduled_at is None:
            continue
        d = local_date_of(iv.scheduled_at)
        if start <= d <= end:
            days.setdefault(d, []).append(
                {
                    "kind": "Interview",
                    "at": iv.scheduled_at,
                    "title": f"{iv.round_name}: {iv.application.job_title}",
                    "company": iv.application.company,
                    "href": f"/interviews/{iv.application_id}",
                }
            )
    for a in db.scalars(select(Application).where(Application.next_followup_on.between(start, end))).all():
        if a.next_followup_on is None:
            continue
        days.setdefault(a.next_followup_on, []).append(
            {"kind": "Follow-up", "at": None, "title": a.job_title, "company": a.company, "href": f"/applications/{a.id}"}
        )
    for a in db.scalars(select(Application).where(Application.portal_applied_at.between(start, end))).all():
        if a.portal_applied_at is None:
            continue
        days.setdefault(a.portal_applied_at, []).append(
            {"kind": "Applied", "at": None, "title": a.job_title, "company": a.company, "href": f"/applications/{a.id}"}
        )
    from app.services.reminders import agenda as reminder_agenda

    for it in reminder_agenda(db, days_ahead=45):
        if it.kind in ("interview", "followup") and it.reminder is None:
            continue  # already listed above
        if start <= it.day <= end:
            label = "Deadline" if it.kind == "deadline" else "Reminder"
            days.setdefault(it.day, []).append({"kind": label, "at": it.at, "title": it.title, "company": "", "href": it.href})
    agenda = sorted(days.items())
    return render(request, db, "applications/calendar.html", {"agenda": agenda, "today": today, "nav": "applications"})


@router.get("/applications/timeline")
def app_timeline(request: Request, company: str = "", db: Session = Depends(get_db)) -> Response:
    """Every recorded event across applications, newest first; filter by company for its full history."""
    from app.models import ApplicationEvent

    company = company.strip()[:200]
    stmt = select(ApplicationEvent).join(Application, Application.id == ApplicationEvent.application_id)
    if company:
        stmt = stmt.where(func.lower(Application.company) == company.lower())
    events = db.scalars(stmt.order_by(ApplicationEvent.at.desc()).limit(300)).all()
    by_company = db.execute(
        select(Application.company, func.count(Application.id), func.max(Application.updated_at))
        .group_by(Application.company)
        .order_by(func.max(Application.updated_at).desc())
        .limit(100)
    ).all()
    return render(
        request,
        db,
        "applications/timeline.html",
        {"events": events, "company": company, "by_company": by_company, "view": "timeline", "nav": "applications"},
    )


@router.post("/applications/{app_id}/stage")
async def app_stage(app_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    app = _app(db, app_id)
    form = await request.form()
    stage = str(form.get("stage", ""))
    if stage not in APPLICATION_STAGES:
        raise HTTPException(400, "Unknown stage")
    if set_stage(db, app, stage, "changed by you"):
        if stage == "Applied" and app.portal_applied_at is None and app.sent_at is None:
            app.portal_applied_at = local_today()
        db.commit()
        flash(request, f"Moved to {stage}.", "success")
    return redirect(safe_back(form.get("back"), f"/applications/{app.id}"), request)


@router.get("/applications/new")
def app_new_form(request: Request, contact_id: int | None = None, company_id: int | None = None, db: Session = Depends(get_db)) -> Response:
    from app.models import Company, Resume

    contacts = db.scalars(
        select(Contact)
        .where(Contact.do_not_contact.is_(False), Contact.hard_bounced.is_(False), Contact.invalid.is_(False))
        .order_by(Contact.company)
    ).all()
    templates = db.scalars(select(EmailTemplate).where(EmailTemplate.kind != "followup").order_by(EmailTemplate.name)).all()
    resumes = db.scalars(select(Resume).order_by(Resume.label)).all()
    company = db.get(Company, company_id) if company_id else None
    return render(
        request,
        db,
        "applications/new.html",
        {
            "contacts": contacts,
            "contact_id": contact_id,
            "templates": templates,
            "resumes": resumes,
            "company": company,
            "stages": APPLICATION_STAGES,
            "nav": "applications",
        },
    )


def _apply_detail_fields(request: Request, db: Session, app: Application, form: Any) -> bool:
    """Job URL, description, deadline, resume. Returns False (with a flash) on invalid input."""
    url = str(form.get("job_url", "")).strip()
    if url and not nz.is_http_url(url):
        flash(request, "The job link must start with http:// or https://.", "error")
        return False
    app.job_url = url[:1500]
    app.job_description = str(form.get("job_description", "")).strip()[:20000]
    v = str(form.get("deadline", "")).strip()
    try:
        app.deadline = date.fromisoformat(v) if v else None
    except ValueError:
        flash(request, "Invalid deadline date.", "error")
        return False
    return True


@router.post("/applications/new")
async def app_new(request: Request, db: Session = Depends(get_db)) -> Response:
    from app.models import Company, Resume
    from app.services.company_import import find_duplicate_application
    from app.services.directory import get_or_add_company

    form = await request.form()
    company = nz.collapse_ws(str(form.get("company", "")))[:200]
    title = nz.collapse_ws(str(form.get("job_title", "")))[:300]
    if not company or not title:
        flash(request, "Company and job title are required.", "error")
        return redirect("/applications/new")
    cid_company = form_int(form, "company_id")
    co = db.get(Company, cid_company) if cid_company else None
    if co is not None and nz.norm_company(co.name) != nz.norm_company(company):
        co = None  # the name was edited after picking: treat as a different company
    dup = find_duplicate_application(db, company, title, co.id if co else None)
    if dup is not None:
        flash(
            request,
            f"You already track “{dup.job_title}” at {dup.company} (stage: {dup.stage}). Opened the existing record instead.",
            "warning",
        )
        return redirect(f"/applications/{dup.id}")
    if co is None:
        co = get_or_add_company(db, company)  # every application belongs to a directory company
    app = Application(company=co.name[:200], job_title=title, notes=str(form.get("notes", ""))[:5000], company_id=co.id)
    if not _apply_detail_fields(request, db, app, form):
        return redirect(f"/applications/new?company_id={co.id}")
    stage = str(form.get("stage", "Interested"))
    app.stage = stage if stage in APPLICATION_STAGES else "Interested"
    rid = form_int(form, "resume_id")
    app.resume_id = rid if rid and db.get(Resume, rid) is not None else None
    db.add(app)
    db.flush()
    add_event(db, app, "created", f"Application record created manually ({app.stage})")
    cid = form_int(form, "contact_id")
    contact = db.get(Contact, cid) if cid else None
    if contact is None:
        db.commit()
        flash(request, "Application recorded.", "success")
        return redirect(f"/applications/{app.id}")
    tid = form_int(form, "template_id")
    template = db.get(EmailTemplate, tid) if tid else default_template(db, "application")
    try:
        if template is None:
            raise DraftError("No template available.")
        draft = create_draft(db, app, contact, template)
    except DraftError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect("/applications/new")
    db.commit()
    return redirect(f"/drafts/{draft.id}")


def _app(db: Session, app_id: int) -> Application:
    app = db.get(Application, app_id)
    if app is None:
        raise HTTPException(404, "Application not found")
    return app


@router.get("/applications/{app_id}")
def app_detail(app_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    app = _app(db, app_id)
    drafts = db.scalars(select(EmailDraft).where(EmailDraft.application_id == app.id).order_by(EmailDraft.created_at)).all()
    sends = db.scalars(select(EmailSendEvent).where(EmailSendEvent.application_id == app.id).order_by(EmailSendEvent.created_at)).all()
    inbound = db.scalars(select(InboundMessage).where(InboundMessage.application_id == app.id).order_by(InboundMessage.received_at)).all()
    from app.models import Interview, Resume

    interviews = db.scalars(select(Interview).where(Interview.application_id == app.id).order_by(Interview.scheduled_at)).all()
    resumes = db.scalars(select(Resume).order_by(Resume.label)).all()
    contacts = db.scalars(select(Contact).where(Contact.do_not_contact.is_(False)).order_by(Contact.company, Contact.name).limit(300)).all()
    return render(
        request,
        db,
        "applications/detail.html",
        {
            "app": app,
            "drafts": drafts,
            "sends": sends,
            "inbound": inbound,
            "interviews": interviews,
            "stages": APPLICATION_STAGES,
            "resumes": resumes,
            "contacts": contacts,
            "methods": ("Company website", "Email", "Referral", "Job portal", "Campus / college", "Recruiter", "Other"),
            "today": local_today(),
            "nav": "applications",
        },
    )


@router.post("/applications/{app_id}")
async def app_update(app_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    app = _app(db, app_id)
    form = await request.form()
    for field in ("portal_applied_at", "next_followup_on"):
        v = str(form.get(field, "")).strip()
        try:
            setattr(app, field, date.fromisoformat(v) if v else None)
        except ValueError:
            flash(request, f"Invalid date for {field.replace('_', ' ')}.", "error")
    app.portal_reference = str(form.get("portal_reference", "")).strip()[:200]
    app.notes = str(form.get("notes", "")).strip()[:5000]
    if "job_url" in form and not _apply_detail_fields(request, db, app, form):
        db.rollback()
        return redirect(f"/applications/{app.id}")
    if "application_method" in form:
        app.application_method = str(form.get("application_method", "")).strip()[:40]
    rid = form_int(form, "resume_id")
    if "resume_id" in form:
        from app.models import Resume

        app.resume_id = rid if rid and db.get(Resume, rid) is not None else None
    cid = form_int(form, "contact_id")
    if "contact_id" in form and app.sent_at is None:  # the recipient of a sent email stays as recorded
        app.contact_id = cid if cid and db.get(Contact, cid) is not None else None
    add_event(db, app, "updated", "Application details edited")
    db.commit()
    flash(request, "Saved.", "success")
    return redirect(f"/applications/{app.id}")


@router.post("/applications/{app_id}/followup-status")
async def app_followup_status(app_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    app = _app(db, app_id)
    form = await request.form()
    try:
        set_followup_status(db, app, str(form.get("status", "")))
    except FollowUpError as exc:
        flash(request, str(exc), "error")
        return redirect(f"/applications/{app.id}")
    db.commit()
    flash(request, "Follow-up status updated.", "success")
    return redirect(safe_back(form.get("back"), f"/applications/{app.id}"))


@router.get("/queue")
def sending_queue(request: Request, db: Session = Depends(get_db)) -> Response:
    profile = get_profile(db)
    pending = ("draft", "failed", "unknown", "sending")
    drafts = db.scalars(
        select(EmailDraft)
        .where(EmailDraft.status.in_(pending), EmailDraft.campaign_target_id.is_(None))
        .order_by(EmailDraft.updated_at.desc())
    ).all()
    rows = [(d, check_draft(db, d, profile)) for d in drafts]
    campaign_pending = db.scalar(
        select(func.count(EmailDraft.id)).where(EmailDraft.status.in_(pending), EmailDraft.campaign_target_id.is_not(None))
    )
    gmail_drafts = db.scalars(
        select(EmailDraft).where(EmailDraft.status == "gmail_draft").order_by(EmailDraft.updated_at.desc()).limit(50)
    ).all()
    return render(
        request,
        db,
        "applications/queue.html",
        {
            "rows": rows,
            "gmail_drafts": gmail_drafts,
            "sent_today": live_sent_today(db),
            "campaign_pending": campaign_pending or 0,
            "nav": "queue",
        },
    )
