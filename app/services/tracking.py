"""Email tracking: one evidence-based status per email, filters, and per-email timelines.

Statuses are derived only from stored facts:
* sent = Gmail accepted it (``messages.send`` returned an id) — not proof of inbox delivery;
* delivered = only when something came back from the recipient's side in that thread (a reply or an automatic
  reply), which proves the message reached the mailbox; there is no other reliable delivery signal in the Gmail API;
* replied / hard bounced / soft bounced come from classified inbound messages; opens are never tracked.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Application, CampaignTarget, Company, EmailDraft, EmailSendEvent, InboundMessage
from app.services.common import local_day_bounds_utc

STATUSES = (
    "drafted",
    "scheduled",
    "sending",
    "gmail draft",
    "sent",
    "delivered",
    "replied",
    "hard bounced",
    "soft bounced",
    "failed",
    "unknown",
    "follow-up due",
    "cancelled",
)
STATUS_HELP = {
    "drafted": "Written but not approved for sending.",
    "scheduled": "Approved in an active campaign; waiting for its scheduled time.",
    "sending": "Being handed to Gmail right now.",
    "gmail draft": "Created in your Gmail Drafts (draft-only mode); you send it from Gmail.",
    "sent": "Accepted by Gmail. Not proof that it reached the inbox.",
    "delivered": "Something came back from the recipient's mailbox (reply or auto-reply), so it was delivered.",
    "replied": "A person replied in this conversation.",
    "hard bounced": "Permanent delivery failure; the address is suppressed.",
    "soft bounced": "Temporary delivery problem reported by a mail server; nothing was stopped.",
    "failed": "Gmail refused the email. See the error.",
    "unknown": "The last attempt timed out; Gmail Sent is checked before any retry so nothing is sent twice.",
    "follow-up due": "A follow-up is due for this application.",
    "cancelled": "You cancelled it, or its campaign/thread was stopped before it was sent.",
}


@dataclass
class EmailRow:
    draft: EmailDraft
    status: str
    company: str
    position: str
    campaign_id: int | None
    resume_label: str
    when: datetime | None


def email_status(d: EmailDraft, inbound_by_app: dict[int, list[InboundMessage]]) -> str:
    app: Application = d.application
    if d.status == "cancelled":
        return "cancelled"
    if d.status == "sending":
        return "sending"
    if d.status == "failed":
        return "failed"
    if d.status == "unknown":
        return "unknown"
    if d.status == "gmail_draft":
        return "gmail draft"
    if d.status == "draft":
        t = d.campaign_target
        if (
            t is not None
            and d.approved_content_hash
            and t.campaign.status == "active"
            and t.campaign.automation_enabled
            and t.status in ("pending", "active")
        ):
            return "scheduled"
        if d.kind == "followup" and app.followup_status == "due":
            return "follow-up due"
        return "drafted"
    # sent
    after = [m for m in inbound_by_app.get(app.id, []) if d.sent_at and m.received_at and m.received_at >= d.sent_at]
    labels = {m.classification for m in after}
    if "hard_bounce" in labels or (app.bounced_at and d.sent_at and app.bounced_at >= d.sent_at):
        return "hard bounced"
    # a reply recorded by sync or marked by you on the application (e.g. the recruiter phoned or replied elsewhere)
    if labels & {"reply", "opt_out"} or (app.replied_at and d.sent_at and app.replied_at >= d.sent_at):
        return "replied"
    if "soft_bounce" in labels:
        return "soft bounced"
    if "auto_reply" in labels:
        return "delivered"
    if d.kind == "initial" and app.followup_status == "due":
        return "follow-up due"
    return "sent"


def email_rows(db: Session, f: dict[str, str], limit: int = 500) -> list[EmailRow]:
    stmt = select(EmailDraft).join(Application, Application.id == EmailDraft.application_id)
    if f.get("company"):
        like = f"%{f['company'][:100]}%"
        stmt = stmt.outerjoin(Company, Company.id == Application.company_id).where(
            or_(Application.company.ilike(like), Company.name.ilike(like))
        )
    if f.get("email"):
        stmt = stmt.where(EmailDraft.to_email.ilike(f"%{f['email'][:100]}%"))
    if f.get("position"):
        stmt = stmt.where(Application.job_title.ilike(f"%{f['position'][:100]}%"))
    if f.get("resume", "").isdigit():
        stmt = stmt.where(EmailDraft.resume_id == int(f["resume"]))
    if f.get("campaign", "").isdigit():
        stmt = stmt.where(
            EmailDraft.campaign_target_id.in_(select(CampaignTarget.id).where(CampaignTarget.campaign_id == int(f["campaign"])))
        )
    try:
        if f.get("from"):
            stmt = stmt.where(EmailDraft.updated_at >= local_day_bounds_utc(date.fromisoformat(f["from"]))[0])
        if f.get("to"):
            stmt = stmt.where(EmailDraft.updated_at < local_day_bounds_utc(date.fromisoformat(f["to"]))[1])
    except ValueError:
        pass
    drafts = db.scalars(stmt.order_by(EmailDraft.updated_at.desc()).limit(limit)).all()
    app_ids = list({d.application_id for d in drafts}) or [0]
    inbound: dict[int, list[InboundMessage]] = {}
    for m in db.scalars(select(InboundMessage).where(InboundMessage.application_id.in_(app_ids))).all():
        inbound.setdefault(m.application_id or 0, []).append(m)
    rows = []
    for d in drafts:
        st = email_status(d, inbound)
        if f.get("status") and f["status"] != st:
            continue
        t = d.campaign_target
        rows.append(
            EmailRow(
                draft=d,
                status=st,
                company=d.application.company,
                position=d.application.job_title,
                campaign_id=t.campaign_id if t is not None else None,
                resume_label=d.resume.label if d.attach_resume and d.resume else "",
                when=d.sent_at or d.updated_at,
            )
        )
    return rows


def counts(rows: list[EmailRow]) -> dict[str, int]:
    out = dict.fromkeys(STATUSES, 0)
    for r in rows:
        out[r.status] = out.get(r.status, 0) + 1
    return out


def email_timeline(db: Session, d: EmailDraft) -> list[tuple[datetime, str, str, str]]:
    """(when, kind, title, detail) for one email's conversation: application events, send attempts, inbound messages."""
    app = d.application
    items: list[tuple[datetime, str, str, str]] = []
    for e in app.events:
        items.append((e.at, "event", e.kind.replace("_", " ").capitalize(), e.detail))
    for s in db.scalars(select(EmailSendEvent).where(EmailSendEvent.application_id == app.id)).all():
        title = {
            "accepted": "Accepted by Gmail",
            "gmail_draft": "Gmail draft created",
            "test_accepted": "Test copy sent to yourself",
            "failed": "Gmail refused the email",
            "unknown": "Send result unknown",
        }.get(s.status, s.status)
        detail = (
            f"{s.subject} → {s.to_email}"
            + (f" · attachment {s.attachment_name}" if s.attachment_name else "")
            + (f" · {s.error}" if s.error else "")
        )
        items.append((s.created_at, "send", title, detail))
    for m in db.scalars(select(InboundMessage).where(InboundMessage.application_id == app.id)).all():
        items.append(
            (m.received_at or m.created_at, "inbound", m.classification.replace("_", " ").capitalize(), f"{m.from_address}: {m.subject}")
        )
    items.sort(key=lambda x: x[0])
    return items
