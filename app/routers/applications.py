"""Job Applications: list, detail with full timeline, manual records, and Sending Queue."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import csrf_protect, flash, form_int, redirect, render, require_user, safe_back
from app.models import EMAIL_STATUSES, Application, Contact, EmailDraft, EmailSendEvent, EmailTemplate, InboundMessage
from app.services.common import add_event, get_profile
from app.services.drafts import DraftError, check_draft, create_draft, default_template, live_sent_today
from app.services.followups import FollowUpError, set_followup_status

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/applications")
def app_list(request: Request, q: str = "", status: str = "", db: Session = Depends(get_db)) -> Response:
    stmt = select(Application)
    if q:
        like = f"%{q[:100]}%"
        stmt = stmt.where(or_(Application.company.ilike(like), Application.job_title.ilike(like)))
    if status in EMAIL_STATUSES:
        stmt = stmt.where(Application.email_status == status)
    apps = db.scalars(stmt.order_by(Application.updated_at.desc()).limit(300)).all()
    return render(
        request, db, "applications/list.html", {"apps": apps, "q": q, "status": status, "statuses": EMAIL_STATUSES, "nav": "applications"}
    )


@router.get("/applications/new")
def app_new_form(request: Request, contact_id: int | None = None, db: Session = Depends(get_db)) -> Response:
    contacts = db.scalars(
        select(Contact)
        .where(Contact.do_not_contact.is_(False), Contact.hard_bounced.is_(False), Contact.invalid.is_(False))
        .order_by(Contact.company)
    ).all()
    templates = db.scalars(select(EmailTemplate).where(EmailTemplate.kind != "followup").order_by(EmailTemplate.name)).all()
    return render(
        request,
        db,
        "applications/new.html",
        {"contacts": contacts, "contact_id": contact_id, "templates": templates, "nav": "applications"},
    )


@router.post("/applications/new")
async def app_new(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    company = str(form.get("company", "")).strip()
    title = str(form.get("job_title", "")).strip()
    if not company or not title:
        flash(request, "Company and job title are required.", "error")
        return redirect("/applications/new")
    app = Application(company=company[:200], job_title=title[:300], notes=str(form.get("notes", ""))[:5000])
    db.add(app)
    db.flush()
    add_event(db, app, "created", "Application record created manually")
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
    return render(
        request, db, "applications/detail.html", {"app": app, "drafts": drafts, "sends": sends, "inbound": inbound, "nav": "applications"}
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
