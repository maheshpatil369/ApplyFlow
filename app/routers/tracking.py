"""Tracking & History: send events, inbound classification, manual correction, Gmail sync."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import csrf_protect, flash, redirect, render, require_user
from app.models import INBOUND_CLASSES, AuditLog, EmailDraft, EmailSendEvent, InboundMessage, OutreachCampaign, Resume
from app.services.common import get_gmail_state
from app.services.gmail import GmailClient, GmailError
from app.services.sync import correct_classification, sync
from app.services.tracking import STATUS_HELP, STATUSES, counts, email_rows, email_status, email_timeline

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/tracking")
def tracking(request: Request, db: Session = Depends(get_db)) -> Response:
    q = request.query_params
    f = {k: q.get(k, "")[:120] for k in ("company", "email", "position", "status", "from", "to", "resume", "campaign")}
    rows = email_rows(db, f)
    all_counts = counts(email_rows(db, {k: v for k, v in f.items() if k != "status"}))
    events = db.scalars(select(EmailSendEvent).order_by(EmailSendEvent.created_at.desc()).limit(200)).all()
    inbound = db.scalars(select(InboundMessage).order_by(InboundMessage.created_at.desc()).limit(200)).all()
    audits = db.scalars(select(AuditLog).where(AuditLog.action.like("send.%")).order_by(AuditLog.at.desc()).limit(50)).all()
    return render(
        request,
        db,
        "tracking/index.html",
        {
            "rows": rows,
            "f": f,
            "counts": all_counts,
            "statuses": STATUSES,
            "status_help": STATUS_HELP,
            "resumes": db.scalars(select(Resume).order_by(Resume.label)).all(),
            "campaigns": db.scalars(select(OutreachCampaign).order_by(OutreachCampaign.created_at.desc()).limit(100)).all(),
            "events": events,
            "inbound": inbound,
            "audits": audits,
            "classes": INBOUND_CLASSES,
            "state": get_gmail_state(db),
            "tab": q.get("tab", "emails"),
            "nav": "tracking",
        },
    )


@router.get("/tracking/emails/{did}")
def email_detail(did: int, request: Request, db: Session = Depends(get_db)) -> Response:
    d = db.get(EmailDraft, did)
    if d is None:
        raise HTTPException(404, "Email not found")
    inbound: dict[int, list[InboundMessage]] = {
        d.application_id: list(db.scalars(select(InboundMessage).where(InboundMessage.application_id == d.application_id)).all())
    }
    thread = db.scalars(
        select(EmailDraft).where(EmailDraft.application_id == d.application_id).order_by(EmailDraft.sequence, EmailDraft.created_at)
    ).all()
    return render(
        request,
        db,
        "tracking/email.html",
        {
            "d": d,
            "status": email_status(d, inbound),
            "status_help": STATUS_HELP,
            "timeline": email_timeline(db, d),
            "thread": [(x, email_status(x, inbound)) for x in thread],
            "inbound": inbound[d.application_id],
            "nav": "tracking",
        },
    )


@router.post("/tracking/sync")
async def tracking_sync(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    try:
        with GmailClient(db) as client:
            report = sync(db, client, force_full=bool(form.get("full")))
    except GmailError as exc:
        db.rollback()
        flash(request, f"Sync failed: {exc}", "error")
        return redirect("/tracking")
    if report.errors:
        for e in report.errors[:3]:
            flash(request, e, "warning")
    flash(
        request,
        f"{report.mode.title()} sync: scanned {report.scanned} messages — {report.replies} replies, {report.bounces} bounces, "
        f"{report.auto_replies} auto-replies, {report.soft_bounces} soft bounces, {report.opt_outs} opt-outs, "
        f"{report.newly_sent} Gmail drafts detected as sent.",
        "success",
    )
    return redirect("/tracking")


@router.post("/inbound/{iid}/classify")
async def inbound_classify(iid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    msg = db.get(InboundMessage, iid)
    if msg is None:
        raise HTTPException(404, "Message not found")
    form = await request.form()
    label = str(form.get("label", ""))
    if label not in INBOUND_CLASSES:
        raise HTTPException(400, "Invalid classification")
    correct_classification(db, msg, label)
    db.commit()
    flash(request, "Classification corrected.", "success")
    return redirect("/tracking")
