"""Follow-up Manager: filters, eligibility, batch draft creation (each draft approved individually)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import csrf_protect, flash, form_int, redirect, render, require_user, safe_back
from app.models import Application, Contact, EmailTemplate, Resume
from app.services.common import get_profile, local_date_of, local_today
from app.services.followups import FollowUpError, create_followup_drafts, eligibility, validate_interval

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])

PRESETS = [1, 2, 3, 5, 7]


FOLLOWUP_TABS = ("manager", "pending", "overdue", "scheduled", "sent")


def _followup_rows(db: Session, tab: str, company: str, position: str) -> list[dict[str, Any]]:
    """Follow-up emails (manual and campaign) for the Pending / Overdue / Scheduled / Sent views."""
    from app.db import utcnow
    from app.models import EmailDraft
    from app.services.campaigns import next_step

    stmt = select(EmailDraft).join(Application, Application.id == EmailDraft.application_id).where(EmailDraft.kind == "followup")
    if company:
        stmt = stmt.where(Application.company.ilike(f"%{company[:100]}%"))
    if position:
        stmt = stmt.where(Application.job_title.ilike(f"%{position[:100]}%"))
    if tab == "sent":
        stmt = stmt.where(EmailDraft.status == "sent")
    else:
        stmt = stmt.where(EmailDraft.status.in_(("draft", "failed", "unknown", "gmail_draft")))
    now, today = utcnow(), local_today()
    rows: list[dict[str, Any]] = []
    for d in db.scalars(stmt.order_by(EmailDraft.updated_at.desc()).limit(400)).all():
        app, t = d.application, d.campaign_target
        due = None
        if t is not None:
            nxt, when, _state = next_step(t)
            due = when if nxt is not None and nxt.id == d.id else None
            automated = t.campaign.status == "active" and t.campaign.automation_enabled and t.status in ("pending", "active")
        else:
            automated = False
        manual_due = app.next_followup_on
        overdue = bool(
            (due and due < now and t is not None and t.status in ("pending", "active")) or (t is None and manual_due and manual_due < today)
        )
        row = {"d": d, "app": app, "t": t, "due": due, "manual_due": manual_due, "automated": automated, "overdue": overdue}
        if tab == "pending" and not automated or tab == "scheduled" and automated or tab == "overdue" and overdue or tab == "sent":
            rows.append(row)
    if tab == "overdue":
        # manual reminders without a draft yet
        for app in db.scalars(
            select(Application).where(
                Application.next_followup_on.is_not(None),
                Application.next_followup_on < today,
                Application.replied_at.is_(None),
                Application.followup_status.in_(("none", "due")),
                Application.sent_at.is_not(None),
            )
        ).all():
            if company and company.lower() not in app.company.lower():
                continue
            if position and position.lower() not in app.job_title.lower():
                continue
            if not any(r["app"].id == app.id for r in rows):
                rows.append(
                    {"d": None, "app": app, "t": None, "due": None, "manual_due": app.next_followup_on, "automated": False, "overdue": True}
                )
    return rows


@router.post("/followups/app/{app_id}/schedule")
async def followup_reschedule(app_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    app = db.get(Application, app_id)
    if app is None:
        from fastapi import HTTPException

        raise HTTPException(404, "Application not found")
    form = await request.form()
    v = str(form.get("next_followup_on", "")).strip()
    try:
        new_date = date.fromisoformat(v) if v else None
    except ValueError:
        flash(request, "Enter a valid date.", "error")
        return redirect(safe_back(form.get("back"), "/followups"))
    if new_date is not None and new_date < local_today():
        flash(request, "That date has already passed. Pick today or a later date.", "error")
        return redirect(safe_back(form.get("back"), "/followups"))
    app.next_followup_on = new_date
    from app.services.common import add_event

    add_event(db, app, "followup_rescheduled", f"Follow-up reminder set to {v or 'none'}")
    db.commit()
    flash(request, "Follow-up date saved.", "success")
    return redirect(safe_back(form.get("back"), "/followups"))


@router.get("/followups")
def followups(request: Request, db: Session = Depends(get_db)) -> Response:
    q = request.query_params
    tab = q.get("tab", "manager")
    if tab in FOLLOWUP_TABS and tab != "manager":
        frows = _followup_rows(db, tab, q.get("company", ""), q.get("position", ""))
        fcounts = {t: len(_followup_rows(db, t, "", "")) for t in FOLLOWUP_TABS if t != "manager"}
        return render(
            request,
            db,
            "followups/list.html",
            {"rows": frows, "tab": tab, "tab_counts": fcounts, "q": dict(q), "today": local_today(), "nav": "followups"},
        )
    profile = get_profile(db)
    try:
        interval = validate_interval(int(q.get("interval") or profile.followup_default_days))
    except (ValueError, FollowUpError):
        interval = profile.followup_default_days
    stmt = select(Application).where(Application.sent_at.is_not(None))
    if q.get("company"):
        stmt = stmt.where(Application.company.ilike(f"%{q['company'][:100]}%"))
    if q.get("title"):
        stmt = stmt.where(Application.job_title.ilike(f"%{q['title'][:100]}%"))
    if q.get("recipient"):
        stmt = stmt.join(Contact, Contact.id == Application.contact_id).where(
            or_(Contact.email.ilike(f"%{q['recipient'][:100]}%"), Contact.name.ilike(f"%{q['recipient'][:100]}%"))
        )
    if q.get("resume", "").isdigit():
        stmt = stmt.where(Application.resume_id == int(q["resume"]))
    if q.get("status"):
        stmt = stmt.where(Application.email_status == q["status"])
    if q.get("fstatus"):
        stmt = stmt.where(Application.followup_status == q["fstatus"])
    apps = db.scalars(stmt.order_by(Application.sent_at.desc()).limit(500)).all()

    today = local_today()
    sent_ago = q.get("sent_ago", "")
    d_from, d_to = q.get("from", ""), q.get("to", "")
    rows = []
    for a in apps:
        sent_day = local_date_of(a.sent_at) if a.sent_at else None
        if sent_ago.isdigit() and sent_day and (today - sent_day).days != int(sent_ago):
            continue
        try:
            if d_from and sent_day and sent_day < date.fromisoformat(d_from):
                continue
            if d_to and sent_day and sent_day > date.fromisoformat(d_to):
                continue
        except ValueError:
            pass
        rows.append((a, eligibility(db, a, interval, today)))
    if q.get("only_eligible") == "1":
        rows = [r for r in rows if r[1].eligible]
    templates = db.scalars(select(EmailTemplate).where(EmailTemplate.kind == "followup")).all()
    resumes = db.scalars(select(Resume).order_by(Resume.label)).all()
    tab_counts = {t: len(_followup_rows(db, t, "", "")) for t in FOLLOWUP_TABS if t != "manager"}
    return render(
        request,
        db,
        "followups/index.html",
        {
            "tab": "manager",
            "tab_counts": tab_counts,
            "rows": rows,
            "interval": interval,
            "presets": PRESETS,
            "q": dict(q),
            "templates": templates,
            "resumes": resumes,
            "max_date": today.isoformat(),
            "min_date": (today - timedelta(days=90)).isoformat(),
            "nav": "followups",
        },
    )


@router.post("/followups/drafts")
async def followup_drafts(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    ids = [int(str(x)) for x in form.getlist("app_ids") if str(x).isdigit()]
    if not ids:
        flash(request, "Select at least one application.", "warning")
        return redirect("/followups")
    try:
        interval = validate_interval(form_int(form, "interval", 0) or 0)
    except FollowUpError as exc:
        flash(request, str(exc), "error")
        return redirect("/followups")
    tid = form_int(form, "template_id")
    template = db.get(EmailTemplate, tid) if tid else None
    created, skipped = create_followup_drafts(db, ids, interval, template)
    for s in skipped[:10]:
        flash(request, "Skipped: " + s, "warning")
    if created:
        flash(
            request, f"Created {len(created)} follow-up draft(s). Review and approve each one individually in the Sending Queue.", "success"
        )
        return redirect("/queue" if len(created) > 1 else f"/drafts/{created[0].id}")
    return redirect(f"/followups?interval={interval}")
