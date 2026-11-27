"""Follow-up Manager: filters, eligibility, batch draft creation (each draft approved individually)."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import csrf_protect, flash, form_int, redirect, render, require_user
from app.models import Application, Contact, EmailTemplate, Resume
from app.services.common import get_profile, local_date_of, local_today
from app.services.followups import FollowUpError, create_followup_drafts, eligibility, validate_interval

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])

PRESETS = [1, 2, 3, 5, 7]


@router.get("/followups")
def followups(request: Request, db: Session = Depends(get_db)) -> Response:
    q = request.query_params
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
    return render(
        request,
        db,
        "followups/index.html",
        {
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
