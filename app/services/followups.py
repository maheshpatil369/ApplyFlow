"""Follow-up manager: eligibility, due reminders (never auto-send), and follow-up draft creation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Application, EmailDraft, EmailTemplate, FollowUp
from app.services.common import add_event, get_profile, local_date_of, local_today
from app.services.drafts import DraftError, create_draft, default_template

MIN_INTERVAL, MAX_INTERVAL = 1, 7


class FollowUpError(ValueError):
    pass


def validate_interval(days: int) -> int:
    if not isinstance(days, int) or not MIN_INTERVAL <= days <= MAX_INTERVAL:
        raise FollowUpError(f"Follow-up interval must be between {MIN_INTERVAL} and {MAX_INTERVAL} days.")
    return days


@dataclass
class Eligibility:
    eligible: bool
    reason: str
    days_since_sent: int | None


def eligibility(db: Session, app: Application, interval: int, today: date | None = None) -> Eligibility:
    today = today or local_today()
    if not app.sent_at:
        return Eligibility(False, "Original email not sent", None)
    days = (today - local_date_of(app.sent_at)).days
    contact = app.contact
    profile = get_profile(db)
    if app.replied_at:
        return Eligibility(False, "Reply received", days)
    if app.bounced_at or (contact is not None and contact.hard_bounced):
        return Eligibility(False, "Hard bounce", days)
    if contact is None or contact.invalid:
        return Eligibility(False, "Invalid address", days)
    if contact.do_not_contact:
        return Eligibility(False, "Do-not-contact", days)
    if app.followup_status in ("no_followup", "closed"):
        return Eligibility(False, f"Marked '{app.followup_status.replace('_', ' ')}'", days)
    existing = db.scalar(select(FollowUp).where(FollowUp.application_id == app.id, FollowUp.interval_days == interval))
    if existing is not None and existing.status == "sent":
        return Eligibility(False, f"{interval}-day follow-up already sent", days)
    sent_count = db.scalar(select(func.count(FollowUp.id)).where(FollowUp.application_id == app.id, FollowUp.status == "sent")) or 0
    if sent_count >= profile.max_followups_per_application:
        return Eligibility(False, "Follow-up limit reached", days)
    pending = db.scalar(
        select(EmailDraft.id).where(
            EmailDraft.application_id == app.id, EmailDraft.kind == "followup", EmailDraft.status.in_(("draft", "sending", "unknown"))
        )
    )
    if pending:
        return Eligibility(False, "A follow-up draft is already waiting for review", days)
    if days < interval:
        return Eligibility(False, f"Not due yet ({days}/{interval} days)", days)
    return Eligibility(True, f"Due — sent {days} day(s) ago", days)


def mark_due(db: Session, interval: int | None = None) -> int:
    """Reminder job: flag eligible applications as 'Follow-up Due'. Never sends anything."""
    profile = get_profile(db)
    interval = validate_interval(interval or profile.followup_default_days)
    n = 0
    apps = db.scalars(select(Application).where(Application.sent_at.is_not(None), Application.email_status.in_(("Sent",)))).all()
    for app in apps:
        if eligibility(db, app, interval).eligible:
            app.email_status = "Follow-up Due"
            app.followup_status = "due"
            add_event(db, app, "followup_due", f"Follow-up reminder ({interval}-day interval)")
            n += 1
    db.commit()
    return n


def create_followup_drafts(
    db: Session, app_ids: list[int], interval: int, template: EmailTemplate | None = None
) -> tuple[list[EmailDraft], list[str]]:
    interval = validate_interval(interval)
    template = template or default_template(db, "followup")
    if template is None:
        raise FollowUpError("No follow-up template available.")
    created: list[EmailDraft] = []
    skipped: list[str] = []
    for app_id in app_ids:
        app = db.get(Application, app_id)
        if app is None:
            continue
        el = eligibility(db, app, interval)
        if not el.eligible:
            skipped.append(f"{app.company} — {app.job_title}: {el.reason}")
            continue
        fu = db.scalar(select(FollowUp).where(FollowUp.application_id == app.id, FollowUp.interval_days == interval))
        if fu is None:
            fu = FollowUp(
                application_id=app.id,
                interval_days=interval,
                due_on=local_date_of(app.sent_at) + timedelta(days=interval) if app.sent_at else local_today(),
            )
            db.add(fu)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                skipped.append(f"{app.company} — {app.job_title}: follow-up already exists")
                continue
        if app.contact is None:
            skipped.append(f"{app.company} — {app.job_title}: no contact")
            continue
        try:
            draft = create_draft(db, app, app.contact, template, kind="followup")
        except DraftError as exc:
            skipped.append(f"{app.company} — {app.job_title}: {exc}")
            continue
        fu.draft_id = draft.id
        fu.status = "drafted"
        app.followup_status = "drafted"
        add_event(db, app, "followup_drafted", f"{interval}-day follow-up draft #{draft.id} created for review")
        created.append(draft)
    db.commit()
    return created, skipped


def set_followup_status(db: Session, app: Application, status: str) -> None:
    allowed = {"no_followup": "None", "sent": "Follow-up Sent", "replied": "Reply Received", "closed": "Closed"}
    if status not in allowed:
        raise FollowUpError("Unknown follow-up status")
    app.followup_status = status
    if status == "closed":
        from app.db import utcnow

        app.closed_at = utcnow()
        app.email_status = "Closed"
    elif status == "replied":
        from app.db import utcnow

        app.replied_at = app.replied_at or utcnow()
        app.email_status = "Reply Received"
    elif status == "sent":
        app.email_status = "Follow-up Sent"
    add_event(db, app, "followup_status", f"Follow-up status set to '{status.replace('_', ' ')}' manually")
