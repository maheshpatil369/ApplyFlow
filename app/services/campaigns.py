"""Outreach campaigns: approval, opt-in automation, the scheduled sender and automatic stopping.

Safety model (all enforced in code, not just in the UI):

1. **Approval is bound to content.** Approving a campaign stores, on every email in it, the SHA-256 of the exact
   recipient/subject/body/attachment you reviewed (``EmailDraft.approved_content_hash``). Editing or regenerating an
   email clears that approval and pauses the campaign until you approve again.
2. **Automation is opt-in three times over:** the global switch in Settings (``automation_opt_in``), activation of
   this campaign (after a summary of exactly what will be sent), and Live sending mode. The global emergency stop
   (``automation_emergency_stop``) halts every automated send immediately.
3. **Every automated send goes through the normal send path** (:func:`app.services.drafts.send_draft`) with
   ``automation=True``: suppression lists, provenance, attachment verification, daily caps, Gmail state and the atomic
   "claim" that prevents double sends all apply. A database lease ensures only one process runs the scheduler tick.
4. **Stopping:** a reply, opt-out, hard bounce, do-not-contact/invalid flag, reaching the maximum attempts, a revoked
   Gmail authorization or repeated Gmail rejections stop that conversation (or pause campaigns) automatically.
   A daily limit or Gmail rate limit defers sending to the next day; a soft bounce does not stop anything.

Schedule: the first email of each thread is due at the campaign start time; each follow-up is due ``interval_days``
after the previous email in that thread was accepted by Gmail. State is derived from the stored drafts every tick,
so a restart never loses or repeats a step.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (
    Application,
    CampaignTarget,
    EmailDraft,
    EmailSendEvent,
    OutreachCampaign,
    SchedulerLease,
)
from app.services.common import add_event, audit, get_gmail_state, get_profile, local_day_bounds_utc, local_today, to_local

log = logging.getLogger("applyflow.campaigns")

TERMINAL = ("completed", "stopped", "cancelled")
PENDING_DRAFT = ("draft", "failed", "unknown")
FAILED_RETRY = timedelta(hours=1)
UNKNOWN_RETRY = timedelta(minutes=30)
LEASE_TTL = timedelta(minutes=10)
OWNER_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


class CampaignError(ValueError):
    pass


# ---------------------------------------------------------------- derived state


def live_drafts(target: CampaignTarget) -> list[EmailDraft]:
    return sorted((d for d in target.drafts if d.status != "cancelled"), key=lambda d: d.sequence)


def next_step(target: CampaignTarget) -> tuple[EmailDraft | None, datetime | None, str]:
    """(next draft, due time UTC, state) where state is due | waiting | done."""
    drafts = live_drafts(target)
    if any(d.status in ("sending", "gmail_draft") for d in drafts):
        return None, None, "waiting"
    pending = [d for d in drafts if d.status in PENDING_DRAFT]
    if not pending:
        return None, None, "done"
    nxt = pending[0]
    sent = [d.sent_at for d in drafts if d.status == "sent" and d.sent_at]
    campaign = target.campaign
    if nxt.sequence == 1 or not sent:
        due = campaign.start_at or campaign.activated_at or campaign.approved_at or utcnow()
    else:
        due = max(sent) + timedelta(days=campaign.interval_days)
    if target.retry_after and target.retry_after > due:
        due = target.retry_after
    return nxt, due, "due"


def stop_reason_for(target: CampaignTarget) -> str:
    contact = target.contact
    app: Application | None = target.application
    if contact.do_not_contact:
        return "Recipient is marked do-not-contact / opted out"
    if contact.hard_bounced:
        return "A hard bounce was reported for this address"
    if contact.invalid:
        return "The address is marked invalid"
    if app is not None:
        if app.replied_at:
            return "The recipient replied"
        if app.bounced_at:
            return "The email bounced"
        if app.followup_status in ("no_followup", "closed"):
            return "Follow-ups were turned off for this application"
    drafts = live_drafts(target)
    initial = next((d for d in target.drafts if d.sequence == 1), None)
    if initial is not None and initial.status == "cancelled":
        return "The first email was cancelled"
    if not drafts:
        return "No emails left in this sequence"
    return ""


def _set_next(target: CampaignTarget) -> None:
    nxt, due, state = next_step(target)
    target.next_send_at = due if nxt is not None else None
    if state == "done" and target.status not in TERMINAL:
        target.status = "completed"
        target.stop_reason = target.stop_reason or "All emails in the sequence were sent"


def stop_target(db: Session, target: CampaignTarget, reason: str, status: str = "stopped") -> None:
    if target.status in TERMINAL:
        return
    target.status = status
    target.stop_reason = reason[:300]
    target.next_send_at = None
    for d in target.drafts:
        if d.status in ("draft", "failed"):
            d.status = "cancelled"
    if target.application is not None:
        add_event(db, target.application, "campaign_stopped", f"Automated outreach stopped: {reason}")
    _maybe_finish(db, target.campaign)


def _maybe_finish(db: Session, campaign: OutreachCampaign) -> None:
    if campaign.status in ("cancelled",):
        return
    if campaign.targets and all(t.status in TERMINAL for t in campaign.targets):
        campaign.status = "completed"
        campaign.automation_enabled = False
        audit(db, "campaign.completed", "campaign", campaign.id)


# ---------------------------------------------------------------- approval


def approval_hash(campaign: OutreachCampaign) -> str:
    from app.services.drafts import content_hash

    items = []
    for t in campaign.targets:
        for d in live_drafts(t):
            if d.status in PENDING_DRAFT:
                items.append([d.id, content_hash(d)])
    payload = json.dumps(
        {
            "drafts": sorted(items),
            "schedule": [campaign.schedule_kind, campaign.interval_days, campaign.max_attempts, campaign.max_per_day],
            "start": campaign.start_at.isoformat() if campaign.start_at else "",
        }
    )
    return hashlib.sha256(payload.encode()).hexdigest()


@dataclass
class ApprovalIssues:
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def approval_issues(db: Session, campaign: OutreachCampaign) -> ApprovalIssues:
    from app.services.drafts import attachment_file_ok, auto_approve_resumes
    from app.services.email_utils import lint_email

    issues = ApprovalIssues()
    approve_all = auto_approve_resumes(get_profile(db))
    if campaign.status in TERMINAL:
        issues.blockers.append(f"This campaign is {campaign.status}.")
    pending = [d for t in campaign.targets if t.status not in TERMINAL for d in live_drafts(t) if d.status in PENDING_DRAFT]
    if not pending:
        issues.blockers.append("There are no unsent emails to approve.")
    for d in pending:
        label = f"{d.application.job_title} → {d.to_email} (email {d.sequence})"
        if d.resume_choice_required and not (approve_all and d.resume_id):
            issues.blockers.append(f"{label}: choose the resume to attach (match confidence is low or ambiguous).")
        if d.attach_resume and d.resume is None:
            issues.blockers.append(f"{label}: no resume selected.")
        elif d.attach_resume and d.resume is not None and not attachment_file_ok(d.resume):
            missing = f"{label}: the PDF for '{d.resume.label}' is missing — Resumes → Replace PDF."
            # "Approve all" lets you approve now; the email still won't be sent until the PDF is back.
            (issues.warnings if approve_all else issues.blockers).append(missing)
        lint = lint_email(d.subject, d.body_text, d.kind)
        issues.blockers.extend(f"{label}: {e}" for e in lint.errors)
        c = d.contact
        if c.do_not_contact or c.hard_bounced or c.invalid:
            issues.blockers.append(f"{label}: recipient is suppressed (do-not-contact, bounced or invalid).")
        if not c.verified:
            issues.blockers.append(f"{label}: recipient has no recorded source.")
    profile = get_profile(db)
    if not profile.full_name:
        issues.blockers.append("Add your full name in Settings → Profile (it signs every email).")
    if not get_gmail_state(db).refresh_token_enc:
        issues.warnings.append("Gmail is not connected yet — nothing can be sent until you connect it.")
    return issues


def approve(db: Session, campaign: OutreachCampaign, presented_hash: str, actor: str, ip: str = "") -> None:
    from app.services.drafts import content_hash

    if presented_hash != approval_hash(campaign):
        raise CampaignError("The campaign changed after you opened the review. Review it again before approving.")
    issues = approval_issues(db, campaign)
    if issues.blockers:
        raise CampaignError("Cannot approve yet: " + " ".join(issues.blockers[:5]))
    now = utcnow()
    for t in campaign.targets:
        for d in live_drafts(t):
            if d.status in PENDING_DRAFT:
                d.approved_content_hash = content_hash(d)
        if t.application is not None and t.status not in TERMINAL:
            add_event(db, t.application, "campaign_approved", f"Email sequence approved ({len(live_drafts(t))} email(s)) by {actor}")
    campaign.approved_at = now
    campaign.approved_by = actor[:80]
    campaign.approval_hash = approval_hash(campaign)
    if campaign.status == "paused" and campaign.paused_reason.startswith("An approved email was edited"):
        campaign.paused_reason = ""
        campaign.status = "active" if campaign.automation_enabled else "draft"
    audit(db, "campaign.approved", "campaign", campaign.id, actor=actor, ip=ip, hash=campaign.approval_hash[:12])


def approval_current(campaign: OutreachCampaign) -> bool:
    from app.services.drafts import content_hash

    if not campaign.approved_at:
        return False
    for t in campaign.targets:
        if t.status in TERMINAL:
            continue
        for d in live_drafts(t):
            if d.status in PENDING_DRAFT and d.approved_content_hash != content_hash(d):
                return False
    return True


def activate(db: Session, campaign: OutreachCampaign, actor: str, ip: str = "") -> None:
    profile = get_profile(db)
    if not profile.automation_opt_in:
        raise CampaignError("Turn on campaign automation in Settings → Campaign automation first.")
    if profile.automation_emergency_stop:
        raise CampaignError("The emergency stop is on. Release it in Settings before activating campaigns.")
    if not approval_current(campaign):
        raise CampaignError("Approve the campaign's current emails before activating automation.")
    if campaign.status in TERMINAL:
        raise CampaignError(f"This campaign is {campaign.status}.")
    now = utcnow()
    campaign.automation_enabled = True
    campaign.status = "active"
    campaign.activated_at = now
    campaign.paused_reason = ""
    if not campaign.start_at or campaign.start_at < now:
        campaign.start_at = now  # the chosen start passed while you were reviewing: start now, never "in the past"
    for t in campaign.targets:
        if t.status in ("pending", "paused"):
            t.status = "active"
            t.stop_reason = ""
        _set_next(t)
        if t.application is not None and t.status == "active" and t.next_send_at:
            local = to_local(t.next_send_at)
            add_event(
                db, t.application, "campaign_scheduled", f"Next email scheduled for {local:%d %b %Y, %H:%M}" if local else "Scheduled"
            )
    audit(db, "campaign.activated", "campaign", campaign.id, actor=actor, ip=ip)


def pause(db: Session, campaign: OutreachCampaign, reason: str, actor: str = "owner") -> None:
    if campaign.status in TERMINAL:
        return
    campaign.status = "paused"
    campaign.paused_reason = reason[:300]
    audit(db, "campaign.paused", "campaign", campaign.id, actor=actor, reason=reason[:120])


def resume(db: Session, campaign: OutreachCampaign, actor: str = "owner") -> None:
    if campaign.status != "paused":
        raise CampaignError("Only a paused campaign can be resumed.")
    if campaign.automation_enabled and not approval_current(campaign):
        raise CampaignError("Some emails changed since approval. Review and approve the campaign again first.")
    if get_gmail_state(db).auth_error:
        raise CampaignError("Reconnect Gmail first (its authorization expired).")
    campaign.status = "active" if campaign.automation_enabled else "draft"
    campaign.paused_reason = ""
    for t in campaign.targets:
        if t.status == "paused":
            t.status = "active"
            t.stop_reason = ""
        _set_next(t)
    audit(db, "campaign.resumed", "campaign", campaign.id, actor=actor)


def cancel(db: Session, campaign: OutreachCampaign, actor: str = "owner") -> None:
    for t in campaign.targets:
        stop_target(db, t, "Campaign cancelled", status="cancelled")
    campaign.status = "cancelled"
    campaign.automation_enabled = False
    campaign.stop_reason = "Cancelled by you"
    audit(db, "campaign.cancelled", "campaign", campaign.id, actor=actor)


def update_schedule(
    db: Session,
    campaign: OutreachCampaign,
    *,
    schedule_kind: str,
    interval_days: int,
    start_at: datetime | None,
    max_attempts: int,
    max_per_day: int,
) -> None:
    from app.services.outreach import generate_target_drafts

    if any(d.status == "sent" for t in campaign.targets for d in t.drafts) and max_attempts < max(
        (sum(1 for d in t.drafts if d.status == "sent") for t in campaign.targets), default=0
    ):
        raise CampaignError("Maximum attempts cannot be lower than the number of emails already sent in a thread.")
    campaign.schedule_kind = schedule_kind
    campaign.interval_days = interval_days
    campaign.start_at = start_at
    campaign.max_attempts = 1 if schedule_kind == "once" else max_attempts
    campaign.max_per_day = max_per_day
    for t in campaign.targets:
        if t.status not in TERMINAL:
            generate_target_drafts(db, t)
            _set_next(t)
    if campaign.automation_enabled and campaign.status == "active":
        pause(db, campaign, "The schedule changed — review the summary, approve any new emails and resume.")


# ---------------------------------------------------------------- hooks called by drafts / sync / gmail


def on_draft_sent(db: Session, draft: EmailDraft) -> None:
    target = draft.campaign_target
    if target is None:
        return
    db.flush()
    target.emails_sent = sum(1 for d in target.drafts if d.status == "sent")
    target.last_sent_at = draft.sent_at
    target.retry_after = None
    if target.status == "pending":
        target.status = "active"
    _set_next(target)
    company = target.campaign.company
    if company is not None and company.status in ("Researching", "Suitable"):
        company.status = "Contacted"
    if target.application is not None and target.next_send_at and target.status == "active":
        local = to_local(target.next_send_at)
        if local:
            add_event(db, target.application, "followup_scheduled", f"Follow-up {draft.sequence} scheduled for {local:%d %b %Y, %H:%M}")
    if target.status == "completed":
        _maybe_finish(db, target.campaign)


def on_draft_changed(db: Session, draft: EmailDraft) -> None:
    target = draft.campaign_target
    if target is None:
        return
    campaign = target.campaign
    if campaign.automation_enabled and campaign.status == "active":
        pause(db, campaign, "An approved email was edited — review and approve the campaign again.")


def on_inbound_label(db: Session, app: Application, label: str) -> None:
    if label not in ("reply", "opt_out", "hard_bounce"):
        return
    targets = db.scalars(select(CampaignTarget).where(CampaignTarget.application_id == app.id)).all()
    reason = {"reply": "The recipient replied", "opt_out": "The recipient asked not to be contacted", "hard_bounce": "Hard bounce"}[label]
    for t in targets:
        stop_target(db, t, reason)
        if label == "reply" and t.campaign.pause_recipient_on_reply:
            siblings = db.scalars(
                select(CampaignTarget).where(
                    CampaignTarget.campaign_id == t.campaign_id,
                    CampaignTarget.contact_id == t.contact_id,
                    CampaignTarget.id != t.id,
                    CampaignTarget.status.in_(("pending", "active")),
                )
            ).all()
            for s in siblings:
                s.status = "paused"
                s.stop_reason = f"Recipient replied about '{t.position.title}' — review before continuing"[:300]
                if s.application is not None:
                    add_event(db, s.application, "campaign_paused", s.stop_reason)
        company = t.campaign.company
        if (
            label == "reply"
            and company is not None
            and company.status in ("Researching", "Suitable", "Contacted", "Applied", "No response")
        ):
            company.status = "Replied"
    if label in ("opt_out", "hard_bounce") and app.contact_id:
        others = db.scalars(
            select(CampaignTarget).where(CampaignTarget.contact_id == app.contact_id, CampaignTarget.status.not_in(TERMINAL))
        ).all()
        for t in others:
            stop_target(db, t, reason)


def pause_all_for_gmail_auth(db: Session, message: str) -> None:
    for c in db.scalars(
        select(OutreachCampaign).where(OutreachCampaign.status == "active", OutreachCampaign.automation_enabled.is_(True))
    ).all():
        pause(db, c, f"Paused automatically: {message}", actor="system")


# ---------------------------------------------------------------- scheduler tick


def acquire_lease(db: Session, name: str, owner: str = OWNER_ID, ttl: timedelta = LEASE_TTL) -> bool:
    now = utcnow()
    res = db.execute(
        update(SchedulerLease)
        .where(SchedulerLease.name == name, or_(SchedulerLease.expires_at < now, SchedulerLease.owner == owner))
        .values(owner=owner, expires_at=now + ttl)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount == 1:  # type: ignore[attr-defined]
        db.commit()
        return True
    db.rollback()
    if db.get(SchedulerLease, name) is not None:
        return False
    try:
        db.add(SchedulerLease(name=name, owner=owner, expires_at=now + ttl))
        db.commit()
        return True
    except IntegrityError:
        db.rollback()
        return False


def release_lease(db: Session, name: str, owner: str = OWNER_ID) -> None:
    db.execute(
        update(SchedulerLease)
        .where(SchedulerLease.name == name, SchedulerLease.owner == owner)
        .values(expires_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    db.commit()


def campaign_sent_today(db: Session, campaign_id: int) -> int:
    start, end = local_day_bounds_utc(local_today())
    target_ids = select(CampaignTarget.id).where(CampaignTarget.campaign_id == campaign_id)
    return int(
        db.scalar(
            select(func.count(EmailSendEvent.id))
            .join(EmailDraft, EmailDraft.id == EmailSendEvent.draft_id)
            .where(
                EmailDraft.campaign_target_id.in_(target_ids),
                EmailSendEvent.mode == "live",
                EmailSendEvent.status.in_(("accepted", "unknown")),
                EmailSendEvent.created_at >= start,
                EmailSendEvent.created_at < end,
            )
        )
        or 0
    )


def _next_local_morning(now: datetime) -> datetime:
    """09:00 local time tomorrow (in UTC)."""
    _start, end = local_day_bounds_utc(local_today())
    return end + timedelta(hours=9) if end > now else now + timedelta(hours=12)


def send_blocker(db: Session) -> str:
    """Why automated sending cannot happen right now (account-wide), or '' when it can."""
    profile = get_profile(db)
    state = get_gmail_state(db)
    if profile.automation_emergency_stop:
        return "Emergency stop is on — nothing is sent automatically."
    if not profile.automation_opt_in:
        return "Campaign automation is turned off in Settings."
    if profile.send_mode != "live":
        mode = profile.send_mode.replace("_", " ")
        return f"Waiting: Live mode is OFF (sending mode is '{mode}'). Turn Live ON with the switch in the header."
    if not state.refresh_token_enc:
        return "Waiting: Gmail is not connected."
    if state.auth_error:
        return "Waiting: Gmail authorization expired — reconnect Gmail, then resume the campaign."
    return ""


@dataclass
class ReadinessItem:
    state: str  # ok | todo | problem
    label: str
    detail: str = ""
    href: str = ""


@dataclass
class Readiness:
    items: list[ReadinessItem]
    next_send_at: datetime | None
    all_ok: bool


def readiness(db: Session, campaign: OutreachCampaign) -> Readiness:
    """Everything that must be true for this campaign to send by itself at its scheduled time — shown on the campaign page."""
    from app.config import get_settings

    settings, profile, state = get_settings(), get_profile(db), get_gmail_state(db)
    live = campaign.automation_enabled  # once activated, a missing prerequisite is a problem, before that just a to-do
    bad = "problem" if live else "todo"
    now = utcnow()
    items = [
        ReadinessItem(
            "ok" if profile.automation_opt_in else bad,
            "Campaign automation is enabled",
            "" if profile.automation_opt_in else "Turn it on in Settings.",
            "/settings#automation",
        ),
        ReadinessItem(
            "ok" if not profile.automation_emergency_stop else "problem",
            "Emergency stop is off",
            "" if not profile.automation_emergency_stop else "Release it in Settings.",
            "/settings#automation",
        ),
        ReadinessItem(
            "ok" if profile.send_mode == "live" else bad,
            "Live mode is ON",
            "" if profile.send_mode == "live" else "Switch Live ON with the toggle in the top bar.",
            "",
        ),
        ReadinessItem(
            "ok" if state.refresh_token_enc and not state.auth_error else bad,
            "Gmail is connected",
            ""
            if state.refresh_token_enc and not state.auth_error
            else ("Gmail authorization expired — reconnect." if state.auth_error else "Connect Gmail in Settings."),
            "/settings#gmail",
        ),
        ReadinessItem(
            "ok" if approval_current(campaign) else "todo",
            "Emails are approved",
            "" if approval_current(campaign) else "Approve the current emails.",
            "#approve",
        ),
        ReadinessItem(
            "ok" if campaign.status == "active" and campaign.automation_enabled else "todo",
            "Campaign is activated",
            "" if campaign.automation_enabled else "Activate the automated schedule.",
            f"/campaigns/{campaign.id}/activate",
        ),
    ]
    if not settings.scheduler_enabled:
        items.append(
            ReadinessItem(
                "problem", "Server scheduler is running", "The scheduler is disabled on this server (SCHEDULER_ENABLED=false).", ""
            )
        )
    elif campaign.automation_enabled and campaign.status == "active":
        grace = timedelta(minutes=max(3, 3 * settings.campaign_tick_minutes))
        fresh = (campaign.last_run_at is not None and now - campaign.last_run_at <= grace) or (
            campaign.activated_at is not None and now - campaign.activated_at <= grace
        )
        items.append(
            ReadinessItem(
                "ok" if fresh else "problem",
                "Server scheduler is running",
                f"Checks every {settings.campaign_tick_minutes} minute(s), even when this website is closed."
                if fresh
                else "No check recorded recently — is the server running?",
                "",
            )
        )
    upcoming = [t.next_send_at for t in campaign.targets if t.status in ("pending", "active") and t.next_send_at]
    return Readiness(items, min(upcoming) if upcoming else None, all(i.state == "ok" for i in items))


def any_active(db: Session) -> bool:
    """Cheap read-only check used every minute: is there any activated, automated campaign at all?"""
    return (
        db.scalar(
            select(OutreachCampaign.id).where(OutreachCampaign.status == "active", OutreachCampaign.automation_enabled.is_(True)).limit(1)
        )
        is not None
    )


def anything_due(db: Session, now: datetime | None = None) -> bool:
    now = now or utcnow()
    return (
        db.scalar(
            select(CampaignTarget.id)
            .join(OutreachCampaign, OutreachCampaign.id == CampaignTarget.campaign_id)
            .where(
                OutreachCampaign.status == "active",
                OutreachCampaign.automation_enabled.is_(True),
                CampaignTarget.status.in_(("pending", "active")),
                or_(CampaignTarget.next_send_at.is_(None), CampaignTarget.next_send_at <= now),
            )
            .limit(1)
        )
        is not None
    )


@dataclass
class TickReport:
    ran: bool = True
    note: str = ""
    sent: int = 0
    stopped: int = 0
    deferred: int = 0
    errors: list[str] = field(default_factory=list)


GmailFactory = Callable[[Session], object]


def process_due(db: Session, gmail_factory: GmailFactory | None = None, now: datetime | None = None) -> TickReport:
    """One scheduler tick: send what is due for active, approved, opted-in campaigns. Safe to run concurrently."""
    from app.services import drafts as ds

    report = TickReport()
    if not acquire_lease(db, "campaigns"):
        return TickReport(ran=False, note="Another process is running the campaign scheduler")
    try:
        now = now or utcnow()
        campaigns = db.scalars(
            select(OutreachCampaign).where(OutreachCampaign.status == "active", OutreachCampaign.automation_enabled.is_(True))
        ).all()
        if not campaigns:
            report.note = "No active campaigns"
            return report
        blocked = send_blocker(db)
        factory = gmail_factory or ds.default_gmail_factory
        for campaign in campaigns:
            campaign.last_run_at = now
            if blocked:
                campaign.last_run_note = blocked
                continue
            if not approval_current(campaign):
                pause(db, campaign, "An approved email was edited — review and approve the campaign again.", actor="system")
                campaign.last_run_note = "Paused: approval no longer matches the emails"
                continue
            sent_here = campaign_sent_today(db, campaign.id)
            due: list[tuple[datetime, int, CampaignTarget, EmailDraft]] = []
            for t in campaign.targets:
                if t.status not in ("pending", "active"):
                    continue
                reason = stop_reason_for(t)
                if reason:
                    stop_target(db, t, reason)
                    report.stopped += 1
                    continue
                nxt, when, state = next_step(t)
                t.next_send_at = when
                if state == "done":
                    _set_next(t)
                    continue
                if nxt is not None and when is not None and when <= now:
                    due.append((when, nxt.sequence, t, nxt))
            due.sort(key=lambda x: (x[0], x[1], x[2].id))
            notes: list[str] = []
            for _when, _seq, t, draft in due:
                if sent_here >= campaign.max_per_day:
                    notes.append(f"Campaign limit of {campaign.max_per_day} emails per day reached; the rest continue tomorrow.")
                    report.deferred += 1
                    continue
                db.commit()
                try:
                    ds.send_draft(db, draft.id, draft.approved_content_hash, factory, actor="automation", automation=True)  # type: ignore[arg-type]
                except ds.DraftError as exc:
                    db.rollback()
                    db.refresh(draft)
                    msg = str(exc)
                    if "Daily sending cap reached" in msg or "rate limit" in msg.lower() or "429" in msg:
                        t.retry_after = _next_local_morning(now)
                        notes.append("Daily sending limit reached; sending resumes tomorrow.")
                        report.deferred += 1
                        _set_next(t)
                        break
                    if draft.status == "unknown":
                        t.retry_after = now + UNKNOWN_RETRY
                        notes.append(f"Result of one send is uncertain; Gmail Sent will be checked before retrying. ({msg[:120]})")
                    elif draft.status == "failed" and draft.attempts >= ds.MAX_SEND_ATTEMPTS:
                        stop_target(db, t, f"Gmail rejected this email {draft.attempts} times: {draft.last_error[:150]}")
                        report.stopped += 1
                    elif draft.status == "failed":
                        t.retry_after = now + FAILED_RETRY
                        notes.append(f"Gmail did not accept an email; retrying in an hour. ({msg[:120]})")
                    else:
                        t.status = "paused"
                        t.stop_reason = f"Needs your attention: {msg[:250]}"
                        if t.application is not None:
                            add_event(db, t.application, "campaign_paused", t.stop_reason)
                    report.errors.append(msg[:300])
                    _set_next(t)
                    db.commit()
                    continue
                sent_here += 1
                report.sent += 1
            campaign.last_run_note = (" ".join(dict.fromkeys(notes)) or (f"Sent {report.sent} email(s)" if report.sent else "Nothing due"))[
                :500
            ]
            _maybe_finish(db, campaign)
        db.commit()
        return report
    finally:
        try:
            release_lease(db, "campaigns")
        except Exception:  # pragma: no cover - lease expires on its own
            db.rollback()
