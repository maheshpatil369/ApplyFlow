"""Interview Prep: schedule rounds, checklists, generated practice questions and your own answers."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.deps import csrf_protect, flash, redirect, render, require_user
from app.models import INTERVIEW_STATUSES, QUESTION_CATEGORIES, Application, Interview, InterviewQuestion
from app.services.common import PRE_APPLY_STAGES, add_event, local_to_utc, set_stage
from app.services.interview_prep import DEFAULT_CHECKLIST, generate_for

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])

CATEGORY_LABELS = {
    "technical": "Technical",
    "project": "Your projects",
    "hr": "HR / behavioural",
    "fresher": "Common fresher questions",
    "company": "Company",
}


def _app(db: Session, app_id: int) -> Application:
    app = db.get(Application, app_id)
    if app is None:
        raise HTTPException(404, "Application not found")
    return app


def _parse_local(value: str) -> datetime | None:
    """``2026-12-20T14:30`` from a datetime-local input (local time) -> naive UTC."""
    value = (value or "").strip()
    if not value:
        return None
    day, _, hhmm = value.partition("T")
    return local_to_utc(day, hhmm[:5] or "09:00")


@router.get("/interviews")
def interview_index(request: Request, db: Session = Depends(get_db)) -> Response:
    now = utcnow()
    upcoming = db.scalars(
        select(Interview).where(Interview.status == "scheduled", Interview.scheduled_at >= now).order_by(Interview.scheduled_at)
    ).all()
    undated = db.scalars(select(Interview).where(Interview.status == "scheduled", Interview.scheduled_at.is_(None))).all()
    past = db.scalars(select(Interview).where(Interview.scheduled_at < now).order_by(Interview.scheduled_at.desc()).limit(20)).all()
    active = db.scalars(
        select(Application)
        .where(Application.stage.in_(("Applied", "Assessment", "Interview", "Offer")))
        .order_by(Application.updated_at.desc())
        .limit(100)
    ).all()
    return render(
        request, db, "interviews/index.html", {"upcoming": [*upcoming, *undated], "past": past, "active": active, "nav": "interviews"}
    )


@router.get("/interviews/{app_id}")
def interview_prep(app_id: int, request: Request, category: str = "", db: Session = Depends(get_db)) -> Response:
    app = _app(db, app_id)
    interviews = db.scalars(select(Interview).where(Interview.application_id == app.id).order_by(Interview.scheduled_at)).all()
    stmt = select(InterviewQuestion).where(InterviewQuestion.application_id == app.id)
    if category in QUESTION_CATEGORIES:
        stmt = stmt.where(InterviewQuestion.category == category)
    questions = db.scalars(stmt.order_by(InterviewQuestion.category, InterviewQuestion.id)).all()
    answered = sum(1 for q in questions if q.answer.strip())
    return render(
        request,
        db,
        "interviews/prep.html",
        {
            "app": app,
            "interviews": interviews,
            "questions": questions,
            "answered": answered,
            "category": category,
            "categories": CATEGORY_LABELS,
            "checklist_items": DEFAULT_CHECKLIST,
            "statuses": INTERVIEW_STATUSES,
            "nav": "interviews",
        },
    )


@router.post("/interviews/{app_id}/schedule")
async def schedule(app_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    app = _app(db, app_id)
    form = await request.form()
    try:
        when = _parse_local(str(form.get("scheduled_at", "")))
    except ValueError:
        flash(request, "Invalid date/time.", "error")
        return redirect(f"/interviews/{app.id}")
    iv = Interview(
        application_id=app.id,
        round_name=str(form.get("round_name", "")).strip()[:120] or "Interview",
        scheduled_at=when,
        mode=str(form.get("mode", "")).strip()[:40],
        notes=str(form.get("notes", "")).strip()[:5000],
        checklist={item: False for item in DEFAULT_CHECKLIST},
    )
    db.add(iv)
    add_event(db, app, "interview_scheduled", f"{iv.round_name}" + (f" on {when:%Y-%m-%d %H:%M} UTC" if when else ""))
    if app.stage in (*PRE_APPLY_STAGES, "Applied", "Assessment"):
        set_stage(db, app, "Interview", "interview scheduled")
    db.commit()
    flash(request, f"{iv.round_name} added." + (" It appears on the calendar and dashboard." if when else ""), "success")
    return redirect(f"/interviews/{app.id}")


@router.post("/interviews/round/{iid}")
async def update_round(iid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    iv = db.get(Interview, iid)
    if iv is None:
        raise HTTPException(404, "Interview not found")
    form = await request.form()
    action = str(form.get("action", "checklist"))
    if action == "checklist":
        done = set(form.getlist("done"))
        iv.checklist = {item: item in done for item in (iv.checklist or {k: False for k in DEFAULT_CHECKLIST})}
    elif action == "save":
        status = str(form.get("status", iv.status))
        iv.status = status if status in INTERVIEW_STATUSES else iv.status
        iv.notes = str(form.get("notes", "")).strip()[:5000]
        try:
            iv.scheduled_at = _parse_local(str(form.get("scheduled_at", ""))) if form.get("scheduled_at") else iv.scheduled_at
        except ValueError:
            flash(request, "Invalid date/time.", "error")
    elif action == "delete":
        app_id = iv.application_id
        db.delete(iv)
        db.commit()
        flash(request, "Interview round removed.", "success")
        return redirect(f"/interviews/{app_id}")
    db.commit()
    flash(request, "Saved.", "success")
    return redirect(f"/interviews/{iv.application_id}#round-{iv.id}")


@router.post("/interviews/{app_id}/questions")
async def questions(app_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    app = _app(db, app_id)
    form = await request.form()
    if str(form.get("action", "")) == "generate":
        added = generate_for(db, app)
        db.commit()
        flash(
            request,
            f"Added {added} practice question{'s' if added != 1 else ''}."
            if added
            else "No new questions: all generated questions are already in your list.",
            "success",
        )
        return redirect(f"/interviews/{app.id}#questions")
    text = str(form.get("question", "")).strip()[:2000]
    category = str(form.get("category", "technical"))
    if not text:
        flash(request, "Type a question.", "error")
        return redirect(f"/interviews/{app.id}#questions")
    db.add(
        InterviewQuestion(
            application_id=app.id, category=category if category in QUESTION_CATEGORIES else "technical", question=text, origin="manual"
        )
    )
    db.commit()
    flash(request, "Question added.", "success")
    return redirect(f"/interviews/{app.id}#questions")


@router.post("/interviews/question/{qid}")
async def question_update(qid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    q = db.get(InterviewQuestion, qid)
    if q is None:
        raise HTTPException(404, "Question not found")
    form = await request.form()
    app_id = q.application_id
    if str(form.get("action", "")) == "delete":
        db.delete(q)
        db.commit()
        flash(request, "Question removed.", "success")
        return redirect(f"/interviews/{app_id}#questions")
    q.answer = str(form.get("answer", "")).strip()[:10000]
    db.commit()
    flash(request, "Answer saved.", "success")
    return redirect(f"/interviews/{app_id}#q-{q.id}")
