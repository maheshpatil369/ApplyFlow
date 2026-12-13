"""Gmail sync: replies, bounces and Gmail-draft-sent detection, with a resumable history cursor.

Reliability rules:
* Every inbound message is recorded once (unique Gmail message id), so re-running a sync is harmless.
* A message that disappeared between listing and fetching (HTTP 404) is skipped instead of aborting the run;
  otherwise one deleted message would block the history cursor forever.
* Any other Gmail error stops the run, keeps the work already done and records the error. The cursor only
  advances after a complete pass, so nothing is skipped.
* Timestamps come from Gmail's ``internalDate`` (UTC epoch ms), falling back to a correctly converted ``Date`` header.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Application, Contact, EmailDraft, InboundMessage
from app.services.classify import body_text_of, classify, headers_of, referenced_message_ids
from app.services.common import add_event, audit, get_gmail_state
from app.services.gmail import GmailClient, GmailError, GmailNotConnected, HistoryExpired
from app.sources.base import parse_iso

log = logging.getLogger("applyflow.sync")

TRACK_WINDOW_DAYS = 90
MAX_SENDER_SEARCHES = 40
NDR_SENDERS = ("mailer-daemon", "postmaster")


@dataclass
class SyncReport:
    mode: str = "incremental"
    scanned: int = 0
    replies: int = 0
    bounces: int = 0
    soft_bounces: int = 0
    auto_replies: int = 0
    opt_outs: int = 0
    newly_sent: int = 0
    skipped_missing: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class _Ctx:
    own: str
    tracked: dict[str, Application]
    by_sender: dict[str, list[Application]]


def _tracked_apps(db: Session) -> dict[str, Application]:
    cutoff = utcnow() - timedelta(days=TRACK_WINDOW_DAYS)
    apps = db.scalars(
        select(Application).where(Application.gmail_thread_id != "", (Application.sent_at >= cutoff) | (Application.sent_at.is_(None)))
    ).all()
    return {a.gmail_thread_id: a for a in apps}


def _apps_by_contact(db: Session) -> dict[str, list[Application]]:
    """Recently emailed contacts -> their sent applications (newest first), to catch replies sent as a new thread."""
    cutoff = utcnow() - timedelta(days=TRACK_WINDOW_DAYS)
    rows = db.scalars(
        select(Application).where(Application.sent_at.is_not(None), Application.sent_at >= cutoff).order_by(Application.sent_at.desc())
    ).all()
    out: dict[str, list[Application]] = {}
    for a in rows:
        if a.contact is not None and a.contact.email:
            out.setdefault(a.contact.email.lower(), []).append(a)
    return out


def received_at(message: dict[str, Any], headers: dict[str, str]) -> datetime:
    """UTC-naive receive time: Gmail internalDate first, then the Date header converted to UTC."""
    internal = message.get("internalDate")
    if internal:
        try:
            parsed = parse_iso(int(internal))
            if parsed is not None:
                return parsed
        except (TypeError, ValueError):
            pass
    try:
        dt = parsedate_to_datetime(headers.get("date", ""))
    except (TypeError, ValueError, IndexError):
        return utcnow()
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def apply_classification(
    db: Session,
    app: Application | None,
    msg_id: str,
    thread_id: str,
    headers: dict[str, str],
    body: str,
    own: str,
    report: SyncReport,
    message: dict[str, Any] | None = None,
    reason_note: str = "",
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
    received = received_at(message or {}, headers)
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
            classification_reason=(cls.reason + (f" ({reason_note})" if reason_note else ""))[:300],
        )
    )
    db.flush()
    apply_label_effects(db, app, cls.label, cls.failed_recipient, received)
    if cls.label == "reply":
        report.replies += 1
    elif cls.label == "hard_bounce":
        report.bounces += 1
    elif cls.label == "soft_bounce":
        report.soft_bounces += 1
    elif cls.label == "auto_reply":
        report.auto_replies += 1
    elif cls.label == "opt_out":
        report.opt_outs += 1


def apply_label_effects(db: Session, app: Application, label: str, failed_recipient: str = "", at: datetime | None = None) -> None:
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
    if label == "auto_reply":
        add_event(db, app, "auto_reply", "Automatic reply received (out-of-office or acknowledgement); follow-ups continue as scheduled")
    from app.services.campaigns import on_inbound_label

    on_inbound_label(db, app, label)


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


def _detect_sent_from_gmail(db: Session, app: Application, m: dict[str, Any], headers: dict[str, str], report: SyncReport) -> None:
    """A Gmail draft created by "draft only" mode was sent by the owner from Gmail.

    Gmail may assign a new Message-ID when a draft is sent from its web UI, so the match uses the Message-ID,
    the Gmail message id, or — for the initial email of a thread ApplyFlow created — any message you sent in it.
    The real Message-ID is adopted so follow-ups thread correctly.
    """
    pending = db.scalars(
        select(EmailDraft).where(EmailDraft.application_id == app.id, EmailDraft.status == "gmail_draft").order_by(EmailDraft.sequence)
    ).all()
    if not pending:
        return
    header_mid = headers.get("message-id", "")
    match = next((d for d in pending if d.rfc822_message_id and d.rfc822_message_id == header_mid), None)
    match = match or next((d for d in pending if d.gmail_message_id and d.gmail_message_id == str(m.get("id", ""))), None)
    if match is None and not app.sent_at:
        match = next((d for d in pending if d.kind == "initial"), None)
    if match is None:
        return
    from app.services.drafts import mark_sent

    sent_at = received_at(m, headers)
    if header_mid:
        match.rfc822_message_id = header_mid
    mark_sent(
        db,
        match,
        str(m.get("id", "")),
        str(m.get("threadId", "")) or app.gmail_thread_id,
        note="Sent from Gmail (detected by sync)",
        at=sent_at,
    )
    report.newly_sent += 1


def _is_ndr(headers: dict[str, str]) -> bool:
    return any(t in headers.get("from", "").lower() for t in NDR_SENDERS)


def _process_thread(db: Session, client: GmailClient, app: Application, ctx: _Ctx, report: SyncReport) -> None:
    thread = client.get_thread(app.gmail_thread_id)
    for m in thread.get("messages", []):
        report.scanned += 1
        headers = headers_of(m)
        labels = set(m.get("labelIds", []))
        if "DRAFT" in labels:
            continue
        if "SENT" in labels:
            _detect_sent_from_gmail(db, app, m, headers, report)
            continue
        body = str(m.get("snippet", ""))
        if _is_ndr(headers):
            body = body_text_of(client.get_message(m["id"], fmt="full"))
        apply_classification(db, app, m["id"], app.gmail_thread_id, headers, body, ctx.own, report, message=m)


def _handle_message(db: Session, client: GmailClient, mid: str, ctx: _Ctx, report: SyncReport) -> None:
    meta = client.get_message(mid, fmt="metadata")
    report.scanned += 1
    labels = set(meta.get("labelIds", []))
    tid = str(meta.get("threadId", ""))
    if "SENT" in labels or "DRAFT" in labels:
        if tid in ctx.tracked:
            _process_thread(db, client, ctx.tracked[tid], ctx, report)
        return
    headers = headers_of(meta)
    app = ctx.tracked.get(tid)
    note = ""
    if app is None and not _is_ndr(headers):
        sender = parseaddr(headers.get("from", ""))[1].lower()
        candidates = ctx.by_sender.get(sender, [])
        if not candidates:
            return
        app = candidates[0]
        note = "new thread from the address you emailed; matched to your most recent email to them"
    body = body_text_of(client.get_message(mid, fmt="full")) if _is_ndr(headers) else str(meta.get("snippet", ""))
    apply_classification(db, app, mid, tid, headers, body, ctx.own, report, message=meta, reason_note=note)


def _skip_missing(exc: GmailError, report: SyncReport) -> bool:
    if exc.status == 404:
        report.skipped_missing += 1
        return True
    return False


def _incremental(db: Session, client: GmailClient, ctx: _Ctx, report: SyncReport) -> None:
    state = get_gmail_state(db)
    added, latest = client.list_history(state.history_id)
    for mid in added:
        try:
            _handle_message(db, client, mid, ctx, report)
        except HistoryExpired:
            raise
        except GmailNotConnected:
            raise
        except GmailError as exc:
            if not _skip_missing(exc, report):
                raise
    state.history_id = latest


def _full(db: Session, client: GmailClient, ctx: _Ctx, report: SyncReport) -> None:
    report.mode = "full"
    for app in list(ctx.tracked.values()):
        try:
            _process_thread(db, client, app, ctx, report)
        except GmailNotConnected:
            raise
        except GmailError as exc:
            if not _skip_missing(exc, report):
                report.errors.append(f"Thread {app.gmail_thread_id}: {exc}")
    for mid in client.list_message_ids("from:(mailer-daemon OR postmaster) newer_than:30d", max_results=100):
        if db.scalar(select(InboundMessage.id).where(InboundMessage.gmail_message_id == mid)):
            continue
        try:
            full = client.get_message(mid, fmt="full")
        except GmailError as exc:
            if _skip_missing(exc, report):
                continue
            raise
        report.scanned += 1
        headers = headers_of(full)
        tid = str(full.get("threadId", ""))
        apply_classification(db, ctx.tracked.get(tid), mid, tid, headers, body_text_of(full), ctx.own, report, message=full)
    # Replies that started a new thread instead of answering ours.
    for sender in list(ctx.by_sender)[:MAX_SENDER_SEARCHES]:
        for mid in client.list_message_ids(f"from:{sender} newer_than:{TRACK_WINDOW_DAYS}d -in:sent", max_results=20):
            if db.scalar(select(InboundMessage.id).where(InboundMessage.gmail_message_id == mid)):
                continue
            try:
                _handle_message(db, client, mid, ctx, report)
            except GmailNotConnected:
                raise
            except GmailError as exc:
                if not _skip_missing(exc, report):
                    raise
    state = get_gmail_state(db)
    state.history_id = str(client.get_profile().get("historyId", ""))
    state.last_full_sync_at = utcnow()


def sync(db: Session, client: GmailClient, force_full: bool = False) -> SyncReport:
    state = get_gmail_state(db)
    report = SyncReport()
    if not client.can_read():
        report.errors.append(
            "Read-only Gmail scope not granted; reply/bounce sync is unavailable (enable GMAIL_SYNC_ENABLED and reconnect)."
        )
        return report
    ctx = _Ctx(own=state.email_address, tracked=_tracked_apps(db), by_sender=_apps_by_contact(db))
    try:
        if force_full or not state.history_id:
            _full(db, client, ctx, report)
        else:
            try:
                _incremental(db, client, ctx, report)
            except HistoryExpired:
                _full(db, client, ctx, report)
    except GmailError as exc:
        report.errors.append(str(exc))
    state = get_gmail_state(db)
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
