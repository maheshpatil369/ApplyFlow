"""Tracking & History: send events, inbound classification, manual correction, Gmail sync."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import csrf_protect, flash, redirect, render, require_user
from app.models import INBOUND_CLASSES, AuditLog, EmailSendEvent, InboundMessage
from app.services.common import get_gmail_state
from app.services.gmail import GmailClient, GmailError
from app.services.sync import correct_classification, sync

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/tracking")
def tracking(request: Request, db: Session = Depends(get_db)) -> Response:
    events = db.scalars(select(EmailSendEvent).order_by(EmailSendEvent.created_at.desc()).limit(200)).all()
    inbound = db.scalars(select(InboundMessage).order_by(InboundMessage.created_at.desc()).limit(200)).all()
    audits = db.scalars(select(AuditLog).where(AuditLog.action.like("send.%")).order_by(AuditLog.at.desc()).limit(50)).all()
    return render(
        request,
        db,
        "tracking/index.html",
        {
            "events": events,
            "inbound": inbound,
            "audits": audits,
            "classes": INBOUND_CLASSES,
            "state": get_gmail_state(db),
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
        flash(request, f"Sync failed: {exc}", "error")
        return redirect("/tracking")
    if report.errors:
        for e in report.errors[:3]:
            flash(request, e, "warning")
    flash(
        request,
        f"{report.mode.title()} sync: scanned {report.scanned} messages — {report.replies} replies, {report.bounces} bounces, "
        f"{report.auto_replies} auto-replies, {report.opt_outs} opt-outs, {report.newly_sent} Gmail drafts detected as sent.",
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
