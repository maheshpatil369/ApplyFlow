"""Gmail sync: replies, bounces and Gmail-draft-sent detection, with a resumable history cursor."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Application, Contact, EmailDraft, InboundMessage
from app.services.classify import body_text_of, classify, headers_of, referenced_message_ids
from app.services.common import add_event, audit, get_gmail_state
from app.services.gmail import GmailClient, GmailError, HistoryExpired
from app.sources.base import parse_iso

log = logging.getLogger("applyflow.sync")

TRACK_WINDOW_DAYS = 90


@dataclass
class SyncReport:
    mode: str = "incremental"
    scanned: int = 0
    replies: int = 0
    bounces: int = 0
    auto_replies: int = 0
    opt_outs: int = 0
    newly_sent: int = 0
    errors: list[str] = field(default_factory=list)


def _tracked_apps(db: Session) -> dict[str, Application]:
    cutoff = utcnow() - timedelta(days=TRACK_WINDOW_DAYS)
    apps = db.scalars(
        select(Application).where(Application.gmail_thread_id != "", (Application.sent_at >= cutoff) | (Application.sent_at.is_(None)))
    ).all()
    return {a.gmail_thread_id: a for a in apps}


def apply_classification(
    db: Session, app: Application | None, msg_id: str, thread_id: str, headers: dict[str, str], body: str, own: str, report: SyncReport
) -> None:
    if db.scalar(select(InboundMessage.id).where(InboundMessage.gmail_message_id == msg_id)):
        return
    cls = classify(headers, body, own)
    if cls.label == "unrelated":
        return
    if app is None and cls.label in ("hard_bounce", "soft_bounce"):
        app = _app_for_bounce(db, body, cls.failed_recipient)
    if app is None:
        return
    received = parse_iso(headers.get("date")) if headers.get("date", "").startswith("20") else None
    if received is None:
        from email.utils import parsedate_to_datetime

        try:
            received = parsedate_to_datetime(headers.get("date", "")).replace(tzinfo=None)
        except (TypeError, ValueError):
            received = utcnow()
    db.add(
        InboundMessage(
            gmail_message_id=msg_id,
            gmail_thread_id=thread_id,
            application_id=app.id,
            from_address=headers.get("from", "")[:300],
            subject=headers.get("subject", "")[:400],
            snippet=body[:500],
            received_at=received,
            classification=cls.label,
            classification_reason=cls.reason,
        )
    )
    apply_label_effects(db, app, cls.label, cls.failed_recipient, received)
    if cls.label == "reply":
        report.replies += 1
    elif cls.label == "hard_bounce":
        report.bounces += 1
    elif cls.label == "auto_reply":
        report.auto_replies += 1
    elif cls.label == "opt_out":
        report.opt_outs += 1


def apply_label_effects(db: Session, app: Application, label: str, failed_recipient: str = "", at=None) -> None:  # type: ignore[no-untyped-def]
    at = at or utcnow()
    contact = app.contact
    if label in ("reply", "opt_out"):
        app.replied_at = app.replied_at or at
        app.email_status = "Reply Received"
        app.followup_status = "replied"
        add_event(
            db, app, "reply_received", "Reply detected in the Gmail thread" if label == "reply" else "Reply asking not to be contacted"
        )
        from app.models import FollowUp

        for fu in db.scalars(select(FollowUp).where(FollowUp.application_id == app.id, FollowUp.status.in_(("due", "drafted")))):
            fu.status = "skipped"
    if label == "opt_out" and contact is not None:
        contact.do_not_contact = True
        contact.dnc_reason = "Asked not to be contacted (detected in reply)"
        audit(db, "contact.dnc_auto", "contact", contact.id)
    if label == "hard_bounce":
        app.bounced_at = app.bounced_at or at
        app.email_status = "Bounce Detected"
        add_event(db, app, "bounce_detected", f"Hard bounce reported{' for ' + failed_recipient if failed_recipient else ''}")
        target = contact
        if failed_recipient:
            target = db.scalar(select(Contact).where(Contact.email == failed_recipient)) or contact
        if target is not None:
            target.hard_bounced = True
    if label == "soft_bounce":
        add_event(db, app, "soft_bounce", "Temporary delivery issue reported by a mail server (not marked as bounced)")


def _app_for_bounce(db: Session, body: str, failed: str) -> Application | None:
    for mid in referenced_message_ids(body):
        d = db.scalar(select(EmailDraft).where(EmailDraft.rfc822_message_id == mid))
        if d is not None:
            return d.application
    if failed:
        d = db.scalar(
            select(EmailDraft).where(EmailDraft.to_email == failed, EmailDraft.status == "sent").order_by(EmailDraft.sent_at.desc())
        )
        if d is not None:
            return d.application
    return None


def _process_thread(db: Session, client: GmailClient, app: Application, own: str, report: SyncReport) -> None:
    thread = client.get_thread(app.gmail_thread_id)
    for m in thread.get("messages", []):
        report.scanned += 1
        headers = headers_of(m)
        labels = set(m.get("labelIds", []))
        if "SENT" in labels:
            if app.email_status == "Draft" and headers.get("message-id") == app.original_message_id and not app.sent_at:
                sent_at = parse_iso(int(m.get("internalDate", 0))) if m.get("internalDate") else utcnow()
                app.sent_at = sent_at
                app.email_status = "Sent"
                d = db.scalar(select(EmailDraft).where(EmailDraft.rfc822_message_id == app.original_message_id))
                if d is not None:
                    d.status, d.sent_at, d.gmail_message_id = "sent", sent_at, str(m.get("id", ""))
                add_event(db, app, "email_sent", "Gmail draft was sent from Gmail (detected by sync)")
                report.newly_sent += 1
            continue
        if "DRAFT" in labels:
            continue
        body = str(m.get("snippet", ""))
        if any(t in headers.get("from", "").lower() for t in ("mailer-daemon", "postmaster")):
            body = body_text_of(client.get_message(m["id"], fmt="full"))
        apply_classification(db, app, m["id"], app.gmail_thread_id, headers, body, own, report)


def sync(db: Session, client: GmailClient, force_full: bool = False) -> SyncReport:
    state = get_gmail_state(db)
    report = SyncReport()
    if not client.can_read():
        report.errors.append(
            "Read-only Gmail scope not granted; reply/bounce sync is unavailable (enable GMAIL_SYNC_ENABLED and reconnect)."
        )
        return report
    own = state.email_address
    tracked = _tracked_apps(db)
    try:
        if force_full or not state.history_id:
            raise HistoryExpired("full sync requested")
        added, latest = client.list_history(state.history_id)
        for mid in added:
            meta = client.get_message(mid, fmt="metadata")
            report.scanned += 1
            labels = set(meta.get("labelIds", []))
            if "SENT" in labels or "DRAFT" in labels:
                tid = str(meta.get("threadId", ""))
                if tid in tracked:
                    _process_thread(db, client, tracked[tid], own, report)
                continue
            headers = headers_of(meta)
            tid = str(meta.get("threadId", ""))
            app = tracked.get(tid)
            is_ndr = any(t in headers.get("from", "").lower() for t in ("mailer-daemon", "postmaster"))
            if app is None and not is_ndr:
                continue
            body = body_text_of(client.get_message(mid, fmt="full")) if is_ndr else str(meta.get("snippet", ""))
            apply_classification(db, app, mid, tid, headers, body, own, report)
        state.history_id = latest
    except HistoryExpired:
        report.mode = "full"
        for app in tracked.values():
            try:
                _process_thread(db, client, app, own, report)
            except GmailError as exc:
                report.errors.append(f"Thread {app.gmail_thread_id}: {exc}")
        for mid in client.list_message_ids("from:(mailer-daemon OR postmaster) newer_than:30d", max_results=100):
            if db.scalar(select(InboundMessage.id).where(InboundMessage.gmail_message_id == mid)):
                continue
            full = client.get_message(mid, fmt="full")
            report.scanned += 1
            headers = headers_of(full)
            tid = str(full.get("threadId", ""))
            apply_classification(db, tracked.get(tid), mid, tid, headers, body_text_of(full), own, report)
        state.history_id = str(client.get_profile().get("historyId", ""))
        state.last_full_sync_at = utcnow()
    except GmailError as exc:
        report.errors.append(str(exc))
    state.last_sync_at = utcnow()
    state.last_sync_error = "; ".join(report.errors)[:2000]
    db.commit()
    return report


def correct_classification(db: Session, inbound: InboundMessage, new_label: str) -> None:
    """Manual override. Applies the effects of the new label (does not undo earlier effects automatically)."""
    inbound.classification = new_label
    inbound.manually_corrected = True
    app = db.get(Application, inbound.application_id) if inbound.application_id else None
    if app is not None and new_label in ("reply", "opt_out", "hard_bounce"):
        apply_label_effects(db, app, new_label)
    audit(db, "inbound.corrected", "inbound", inbound.id, label=new_label)
