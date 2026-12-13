"""Reminders: your own dated to-dos plus deadlines, interviews and follow-ups in one agenda."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import csrf_protect, flash, form_int, redirect, render, require_user, safe_back
from app.models import REMINDER_KINDS, Application, Company, Reminder
from app.services.common import local_to_utc, local_today
from app.services.reminders import agenda, complete

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/reminders")
def reminders_page(
    request: Request,
    application_id: int | None = None,
    company_id: int | None = None,
    show: str = "upcoming",
    db: Session = Depends(get_db),
) -> Response:
    app = db.get(Application, application_id) if application_id else None
    company = db.get(Company, company_id) if company_id else (db.get(Company, app.company_id) if app and app.company_id else None)
    items = agenda(db, days_ahead=365 if show == "all" else 60)
    done = db.scalars(select(Reminder).where(Reminder.done_at.is_not(None)).order_by(Reminder.done_at.desc()).limit(20)).all()
    return render(
        request,
        db,
        "reminders.html",
        {
            "items": items,
            "done": done,
            "kinds": REMINDER_KINDS,
            "app": app,
            "company": company,
            "show": show,
            "today": local_today(),
            "nav": "reminders",
        },
    )


@router.post("/reminders")
async def reminder_create(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    title = " ".join(str(form.get("title", "")).split())[:300]
    kind = str(form.get("kind", "other"))
    day = str(form.get("due_on", "")).strip()
    hhmm = str(form.get("due_time", "")).strip() or "09:00"
    back = safe_back(form.get("back"), "/reminders")
    if not title or kind not in REMINDER_KINDS:
        flash(request, "Give the reminder a title and type.", "error")
        return redirect(back)
    try:
        due = local_to_utc(date.fromisoformat(day), hhmm)
    except ValueError:
        flash(request, "Choose a valid date and time.", "error")
        return redirect(back)
    aid, cid = form_int(form, "application_id"), form_int(form, "company_id")
    app = db.get(Application, aid) if aid else None
    company = db.get(Company, cid) if cid else None
    r = Reminder(
        title=title,
        kind=kind,
        due_at=due,
        notes=str(form.get("notes", "")).strip()[:2000],
        application_id=app.id if app else None,
        company_id=company.id if company else (app.company_id if app else None),
    )
    db.add(r)
    db.commit()
    flash(request, "Reminder added.", "success")
    return redirect(back)


def _reminder(db: Session, rid: int) -> Reminder:
    r = db.get(Reminder, rid)
    if r is None:
        raise HTTPException(404, "Reminder not found")
    return r


@router.post("/reminders/{rid}/done")
async def reminder_done(rid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    complete(_reminder(db, rid))
    db.commit()
    flash(request, "Marked done.", "success")
    return redirect(safe_back(form.get("back"), "/reminders"))


@router.post("/reminders/{rid}/reopen")
async def reminder_reopen(rid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    _reminder(db, rid).done_at = None
    db.commit()
    return redirect(safe_back(form.get("back"), "/reminders"))


@router.post("/reminders/{rid}/delete")
async def reminder_delete(rid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    db.delete(_reminder(db, rid))
    db.commit()
    flash(request, "Reminder deleted.", "success")
    return redirect(safe_back(form.get("back"), "/reminders"))
