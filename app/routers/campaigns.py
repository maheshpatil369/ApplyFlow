"""Campaign Automation: review & approve, send now, test, activate (opt-in), pause/resume/cancel, per-thread control."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.deps import client_ip, csrf_protect, flash, form_bool, form_int, redirect, render, require_user, safe_back
from app.models import CAMPAIGN_STATUSES, CampaignPosition, CampaignTarget, EmailDraft, OutreachCampaign
from app.security import rate_limiter
from app.services import campaigns as cs
from app.services import drafts as ds
from app.services.common import get_profile, is_past, local_now_label, local_to_utc, to_local
from app.services.outreach import ScheduleInput, regenerate_draft, set_position_resume
from app.services.resumes import all_resumes

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


def _campaign(db: Session, cid: int) -> OutreachCampaign:
    c = db.get(OutreachCampaign, cid)
    if c is None:
        raise HTTPException(404, "Campaign not found")
    return c


def _target(db: Session, tid: int) -> CampaignTarget:
    t = db.get(CampaignTarget, tid)
    if t is None:
        raise HTTPException(404, "Campaign thread not found")
    return t


def _summary(c: OutreachCampaign) -> dict[str, int]:
    drafts = [d for t in c.targets for d in t.drafts]
    return {
        "threads": len(c.targets),
        "sent": sum(1 for d in drafts if d.status == "sent"),
        "pending": sum(1 for d in drafts if d.status in cs.PENDING_DRAFT),
        "replied": sum(1 for t in c.targets if t.application is not None and t.application.replied_at),
        "stopped": sum(1 for t in c.targets if t.status == "stopped"),
        "active": sum(1 for t in c.targets if t.status in ("pending", "active")),
    }


@router.get("/campaigns")
def campaign_list(request: Request, status: str = "", db: Session = Depends(get_db)) -> Response:
    stmt = select(OutreachCampaign)
    if status in CAMPAIGN_STATUSES:
        stmt = stmt.where(OutreachCampaign.status == status)
    campaigns = db.scalars(stmt.order_by(OutreachCampaign.updated_at.desc()).limit(200)).all()
    upcoming = db.scalars(
        select(CampaignTarget)
        .join(OutreachCampaign, OutreachCampaign.id == CampaignTarget.campaign_id)
        .where(
            OutreachCampaign.status == "active", CampaignTarget.status.in_(("pending", "active")), CampaignTarget.next_send_at.is_not(None)
        )
        .order_by(CampaignTarget.next_send_at)
        .limit(15)
    ).all()
    return render(
        request,
        db,
        "campaigns/list.html",
        {
            "campaigns": campaigns,
            "summaries": {c.id: _summary(c) for c in campaigns},
            "status": status,
            "statuses": CAMPAIGN_STATUSES,
            "upcoming": upcoming,
            "nav": "campaigns",
        },
    )


@router.get("/campaigns/{cid}")
def campaign_detail(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    profile = get_profile(db)
    checks = {d.id: ds.check_draft(db, d, profile) for t in c.targets for d in t.drafts if d.status in cs.PENDING_DRAFT and d.sequence == 1}
    start_local = to_local(c.start_at) if c.start_at else None
    return render(
        request,
        db,
        "campaigns/detail.html",
        {
            "c": c,
            "s": _summary(c),
            "issues": cs.approval_issues(db, c),
            "approval_hash": cs.approval_hash(c),
            "approved": cs.approval_current(c),
            "checks": checks,
            "resumes": [r for r in all_resumes(db) if r.is_active],
            "start_date": start_local.date().isoformat() if start_local else "",
            "start_time": start_local.strftime("%H:%M") if start_local else "09:30",
            "next_steps": {t.id: cs.next_step(t) for t in c.targets},
            "ready": cs.readiness(db, c),
            "now": utcnow(),
            "nav": "campaigns",
        },
    )


@router.post("/campaigns/{cid}/positions/{pid}/resume")
async def position_resume(cid: int, pid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    pos = db.get(CampaignPosition, pid)
    if pos is None or pos.campaign_id != c.id:
        raise HTTPException(404, "Position not found")
    form = await request.form()
    choice = str(form.get("resume_id", ""))
    try:
        set_position_resume(db, pos, int(choice) if choice.isdigit() else None)
    except ds.DraftError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/campaigns/{c.id}")
    db.commit()
    flash(request, f"Resume for '{pos.title}' updated and its emails regenerated. Review them before approving.", "success")
    return redirect(f"/campaigns/{c.id}#position-{pos.id}")


@router.post("/campaigns/{cid}/drafts/{did}/regenerate")
def draft_regenerate(cid: int, did: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    d = db.get(EmailDraft, did)
    if d is None or d.campaign_target is None or d.campaign_target.campaign_id != c.id:
        raise HTTPException(404, "Email not found")
    try:
        regenerate_draft(db, d)
    except ds.DraftError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/campaigns/{c.id}")
    db.commit()
    flash(request, "Email regenerated from your current profile, resume and template.", "success")
    return redirect(f"/campaigns/{c.id}#draft-{d.id}")


@router.post("/campaigns/{cid}/schedule")
async def campaign_schedule(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    form = await request.form()
    sched = ScheduleInput(
        schedule_kind=str(form.get("schedule_kind", "interval")),
        interval_days=form_int(form, "interval_days", 2) or 2,
        start_date=str(form.get("start_date", "")).strip(),
        start_time=str(form.get("start_time", "")).strip(),
        max_attempts=form_int(form, "max_attempts", 3) or 3,
        max_per_day=form_int(form, "max_per_day", 3) or 3,
    )
    errors = sched.validate(previous_start=c.start_at)
    if errors:
        for e in errors:
            flash(request, e, "error")
        return redirect(f"/campaigns/{c.id}#schedule")
    c.pause_recipient_on_reply = form_bool(form, "pause_recipient_on_reply")
    try:
        cs.update_schedule(
            db,
            c,
            schedule_kind=sched.schedule_kind,
            interval_days=sched.interval_days,
            start_at=sched.start_at(),
            max_attempts=sched.attempts(),
            max_per_day=sched.max_per_day,
        )
    except cs.CampaignError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/campaigns/{c.id}#schedule")
    db.commit()
    flash(request, "Schedule saved. New or changed emails need your approval.", "success")
    return redirect(f"/campaigns/{c.id}#schedule")


@router.post("/campaigns/{cid}/approve")
async def campaign_approve(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    form = await request.form()
    if not form_bool(form, "confirm_reviewed"):
        flash(request, "Tick the confirmation to approve these exact emails.", "error")
        return redirect(f"/campaigns/{c.id}#approve")
    try:
        cs.approve(db, c, str(form.get("approval_hash", "")), request.state.user.username, client_ip(request))
    except cs.CampaignError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/campaigns/{c.id}#approve")
    db.commit()
    action = str(form.get("then", ""))
    if action == "send_now":
        return _send_initials(request, db, c)
    if action == "activate":
        return redirect(f"/campaigns/{c.id}/activate")
    flash(request, "Campaign approved. Send the first emails now, or activate automation.", "success")
    return redirect(f"/campaigns/{c.id}")


def _send_initials(request: Request, db: Session, c: OutreachCampaign) -> Response:
    if not rate_limiter.hit(f"send-now:{client_ip(request)}", 20, 600):
        flash(request, "Too many send requests in a short time; wait a few minutes.", "warning")
        return redirect(f"/campaigns/{c.id}")
    sent, problems = 0, []
    budget = c.max_per_day - cs.campaign_sent_today(db, c.id)
    for t in c.targets:
        if t.status in cs.TERMINAL:
            continue
        initial = next((d for d in t.drafts if d.sequence == 1 and d.status in cs.PENDING_DRAFT), None)
        if initial is None:
            continue
        if budget <= 0 and get_profile(db).send_mode == "live":
            problems.append(f"{t.position.title} → {t.contact.email}: campaign daily limit reached; it will go tomorrow.")
            continue
        try:
            out = ds.send_draft(
                db, initial.id, ds.content_hash(initial), ds.default_gmail_factory, actor=request.state.user.username, ip=client_ip(request)
            )
        except ds.DraftError as exc:
            db.rollback()
            problems.append(f"{t.position.title} → {t.contact.email}: {exc}")
            continue
        sent += 1
        budget -= 1 if out.status == "sent" else 0
    mode = get_profile(db).send_mode
    verb = {"live": "Sent (accepted by Gmail)", "test_self": "Sent test copies to yourself for", "draft_only": "Created Gmail drafts for"}[
        mode
    ]
    if sent:
        flash(request, f"{verb} {sent} email(s).", "success")
    for p in problems[:6]:
        flash(request, p, "warning")
    db.commit()
    return redirect(f"/campaigns/{c.id}")


@router.post("/campaigns/{cid}/send-now")
def campaign_send_now(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    if not cs.approval_current(c):
        flash(request, "Approve the current emails first.", "error")
        return redirect(f"/campaigns/{c.id}#approve")
    return _send_initials(request, db, c)


@router.post("/campaigns/{cid}/test")
def campaign_test(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    if not rate_limiter.hit(f"test:{client_ip(request)}", 10, 600):
        flash(request, "Too many test sends; wait a few minutes.", "warning")
        return redirect(f"/campaigns/{c.id}")
    n, problems = 0, []
    seen_positions: set[int] = set()
    for t in c.targets:
        if t.position_id in seen_positions:
            continue
        initial = next((d for d in t.drafts if d.sequence == 1 and d.status != "cancelled"), None)
        if initial is None:
            continue
        try:
            ds.send_test_copy(db, initial.id, ds.default_gmail_factory, actor=request.state.user.username, ip=client_ip(request))
            n += 1
            seen_positions.add(t.position_id)
        except ds.DraftError as exc:
            problems.append(str(exc))
            break
    if n:
        flash(
            request,
            f"Sent {n} test cop{'y' if n == 1 else 'ies'} (one per position) to your own Gmail address. Recruiters were not emailed.",
            "success",
        )
    for p in problems[:3]:
        flash(request, p, "error")
    return redirect(f"/campaigns/{c.id}")


@router.get("/campaigns/{cid}/activate")
def campaign_activate_form(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    targets = [(t, cs.next_step(t)) for t in c.targets if t.status not in cs.TERMINAL]
    return render(
        request,
        db,
        "campaigns/activate.html",
        {
            "c": c,
            "targets": targets,
            "approved": cs.approval_current(c),
            "start_local": to_local(c.start_at) if c.start_at else None,
            "start_passed": bool(c.start_at and is_past(c.start_at)),
            "nav": "campaigns",
        },
    )


@router.post("/campaigns/{cid}/activate")
async def campaign_activate(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    form = await request.form()
    if not form_bool(form, "confirm_activation"):
        flash(request, "Tick the confirmation to activate automated sending.", "error")
        return redirect(f"/campaigns/{c.id}/activate")
    try:
        cs.activate(db, c, request.state.user.username, client_ip(request))
    except cs.CampaignError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/campaigns/{c.id}/activate")
    db.commit()
    mode = get_profile(db).send_mode
    note = "" if mode == "live" else " Note: sending mode is not Live, so the scheduler will wait until you switch to Live."
    flash(request, "Automation activated. Emails go out on schedule; you can pause or cancel at any time." + note, "success")
    return redirect(f"/campaigns/{c.id}")


@router.post("/campaigns/{cid}/{action}")
def campaign_action(cid: int, action: str, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _campaign(db, cid)
    user = request.state.user.username
    try:
        if action == "pause":
            cs.pause(db, c, "Paused by you", actor=user)
            msg = "Campaign paused. Nothing will be sent until you resume it."
        elif action == "resume":
            cs.resume(db, c, actor=user)
            msg = "Campaign resumed."
        elif action == "cancel":
            cs.cancel(db, c, actor=user)
            msg = "Campaign cancelled. Unsent emails were cancelled; history is kept."
        elif action == "delete":
            if any(d.status in ("sent", "sending", "unknown", "gmail_draft") for t in c.targets for d in t.drafts):
                raise cs.CampaignError("This campaign has email history; cancel it instead of deleting.")
            for t in list(c.targets):
                for d in list(t.drafts):
                    db.delete(d)
                if t.application is not None:
                    db.delete(t.application)
            db.delete(c)
            db.commit()
            flash(request, "Draft campaign deleted.", "success")
            return redirect("/campaigns")
        else:
            raise HTTPException(404, "Unknown action")
    except cs.CampaignError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/campaigns/{c.id}")
    db.commit()
    flash(request, msg, "success")
    return redirect(f"/campaigns/{c.id}")


@router.post("/campaign-threads/{tid}/{action}")
async def target_action(tid: int, action: str, request: Request, db: Session = Depends(get_db)) -> Response:
    t = _target(db, tid)
    form = await request.form()
    back = safe_back(form.get("back"), f"/campaigns/{t.campaign_id}")
    if action == "pause" and t.status in ("pending", "active"):
        t.status = "paused"
        t.stop_reason = "Paused by you"
    elif action == "resume" and t.status == "paused":
        t.status = "active"
        t.stop_reason = ""
        t.retry_after = None
        cs._set_next(t)
    elif action == "stop":
        cs.stop_target(db, t, "Stopped by you")
    elif action == "reschedule":
        date, time = str(form.get("date", "")).strip(), str(form.get("time", "")).strip() or "09:30"
        try:
            when: datetime = local_to_utc(date, time)
        except ValueError:
            flash(request, "Enter a valid date and time.", "error")
            return redirect(back)
        if is_past(when):
            flash(request, f"That time has already passed — it is {local_now_label()} now. Pick a time from now onward.", "error")
            return redirect(back)
        t.retry_after = when
        cs._set_next(t)
        flash(request, "Next email rescheduled.", "success")
    else:
        flash(request, f"That action isn't available while the thread is {t.status}.", "warning")
        return redirect(back)
    db.commit()
    if action != "reschedule":
        flash(request, f"Thread {action}d." if action != "stop" else "Thread stopped; its unsent emails were cancelled.", "success")
    return redirect(back)
