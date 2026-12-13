"""Drafts, approval checks and the human-approved, idempotent send path.

There is no code path that sends without a request carrying an explicit approval for a
specific draft content hash. Background jobs never call ``send_draft``.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (
    Application,
    Contact,
    EmailDraft,
    EmailDraftRevision,
    EmailSendEvent,
    EmailTemplate,
    FollowUp,
    JobPosting,
    Resume,
    UserProfile,
)
from app.services import email_utils as eu
from app.services.common import add_event, audit, get_gmail_state, get_profile, local_date_of, local_day_bounds_utc, local_today
from app.services.gmail import SCOPE_COMPOSE, GmailClient, GmailError, GmailNotConnected
from app.services.resumes import all_resumes, read_resume_bytes, recommend_resume, resume_skills
from app.services.templating_engine import DEFAULT_TEMPLATES, OPT_OUT_LINE, build_values, render

MAX_SEND_ATTEMPTS = 3
STALE_SENDING = timedelta(minutes=15)

GmailFactory = Callable[[Session], GmailClient]


class DraftError(ValueError):
    pass


def ensure_default_templates(db: Session) -> None:
    existing = {t.name for t in db.scalars(select(EmailTemplate)).all()}
    for t in DEFAULT_TEMPLATES:
        if t["name"] not in existing:
            db.add(EmailTemplate(name=t["name"], kind=t["kind"], subject=t["subject"], body=t["body"], is_default=True))
    db.flush()


def default_template(db: Session, kind: str) -> EmailTemplate | None:
    ensure_default_templates(db)
    return db.scalar(select(EmailTemplate).where(EmailTemplate.kind == kind).order_by(EmailTemplate.is_default.desc(), EmailTemplate.id))


# ---------------------------------------------------------------- contacts from job postings


def contact_from_job(db: Session, job: JobPosting) -> Contact:
    """Create/find the contact for a job's *published* recruitment email, with provenance."""
    if not job.recruitment_email:
        raise DraftError("This job has no published recruitment email.")
    email = eu.normalize_email(job.recruitment_email)
    contact = db.scalar(select(Contact).where(Contact.email == email))
    if contact is None:
        contact = Contact(
            email=email,
            company=job.company,
            source_type="job_posting",
            source_url=job.recruitment_email_source_url or job.job_url,
            discovered_at=job.recruitment_email_found_at or utcnow(),
            verified=True,
            verified_note="Published in the job posting",
            invalid=not eu.is_valid_email_syntax(email),
        )
        db.add(contact)
        db.flush()
    return contact


def application_for_job(db: Session, job: JobPosting) -> Application:
    app = db.scalar(select(Application).where(Application.job_id == job.id).order_by(Application.id))
    if app is None:
        app = Application(job_id=job.id, company=job.company, job_title=job.title)
        db.add(app)
        db.flush()
        add_event(db, app, "discovered", f"First seen {job.first_seen_at:%Y-%m-%d} via {job.source_name}", at=job.first_seen_at)
    return app


# ---------------------------------------------------------------- draft creation / editing


def content_hash(draft: EmailDraft) -> str:
    payload = json.dumps(
        [draft.to_email, draft.subject, draft.body_text, draft.resume_id if draft.attach_resume else None, draft.attach_resume],
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _job_skills(app: Application) -> tuple[list[str], str]:
    if app.job is not None:
        return list(app.job.skills or []), f"{app.job.title}\n{app.job.description}"
    from app.services.skills import extract_skills

    return extract_skills(app.job_title), app.job_title


_AUTO = object()


def auto_approve_resumes(profile: UserProfile) -> bool:
    """Settings → Resume check: "approve_all" uses the best-matching resume without asking, even when unsure."""
    return getattr(profile, "resume_check_mode", "strict") == "approve_all"


def auto_resolve_resume_choices(db: Session) -> int:
    """Apply "approve all" to existing unsent drafts and campaign positions: keep the suggested resume, stop asking."""
    from app.models import CampaignPosition

    n = 0
    for d in db.scalars(
        select(EmailDraft).where(EmailDraft.resume_choice_required.is_(True), EmailDraft.status.in_(("draft", "failed")))
    ).all():
        rid = d.resume_id or (d.resume_recommendation or {}).get("recommended_id")
        if rid and db.get(Resume, rid) is not None:
            d.resume_id, d.attach_resume, d.resume_choice_required = rid, True, False
            n += 1
    for pos in db.scalars(select(CampaignPosition).where(CampaignPosition.resume_choice_required.is_(True))).all():
        rid = pos.resume_id or (pos.resume_recommendation or {}).get("recommended_id")
        if rid and db.get(Resume, rid) is not None:
            pos.resume_id, pos.resume_choice_required = rid, False
    return n


@dataclass
class RenderedDraft:
    subject: str
    body: str
    warnings: list[str]
    resume_id: int | None
    requires_choice: bool
    recommendation: dict


def render_draft_content(
    db: Session,
    app: Application,
    contact: Contact,
    template: EmailTemplate,
    kind: str = "initial",
    profile: UserProfile | None = None,
    *,
    resume_id: object = _AUTO,
    resume_choice_required: bool | None = None,
    extra_values: dict[str, str] | None = None,
    original_subject: str | None = None,
) -> RenderedDraft:
    """Render subject/body for an application from a template using only real profile, resume and job data."""
    profile = profile or get_profile(db)
    job_skills, job_text = _job_skills(app)
    resumes = all_resumes(db)
    rec = recommend_resume(resumes, app.job_title, job_skills, job_text)
    attach = kind == "initial"
    chosen_id: int | None
    if not attach:
        chosen_id = None
    elif resume_id is _AUTO:
        chosen_id = rec.recommended_id
    else:
        chosen_id = resume_id if isinstance(resume_id, int) else None
    chosen = next((r for r in resumes if r.id == chosen_id), None)
    values = build_values(
        profile=profile,
        company=app.company,
        job_title=app.job_title,
        contact_name=contact.name,
        job_skills=job_skills,
        resume_skill_list=resume_skills(chosen) if chosen else [],
        original_subject=app.original_subject if original_subject is None else original_subject,
        original_sent_date=local_date_of(app.sent_at) if app.sent_at else None,
    )
    values.update(extra_values or {})
    result = render(template.subject, template.body, values)
    body = result.body
    if profile.include_opt_out_line and attach:
        body = body + "\n\n" + OPT_OUT_LINE
    requires = rec.requires_choice if resume_choice_required is None else resume_choice_required
    if auto_approve_resumes(profile) and chosen_id is not None:
        requires = False  # Settings → Resume check = "Approve all": use the best match without asking
    return RenderedDraft(
        subject=result.subject,
        body=body,
        warnings=result.errors + result.warnings,
        resume_id=chosen_id,
        requires_choice=attach and requires,
        recommendation=rec.as_dict(),
    )


def create_draft(
    db: Session,
    app: Application,
    contact: Contact,
    template: EmailTemplate,
    kind: str = "initial",
    profile: UserProfile | None = None,
    *,
    resume_id: object = _AUTO,
    resume_choice_required: bool | None = None,
    extra_values: dict[str, str] | None = None,
    original_subject: str | None = None,
    campaign_target_id: int | None = None,
    sequence: int = 1,
) -> EmailDraft:
    if not contact.email:
        raise DraftError("This contact has no email address. Add one on the contact page, or use the Message Studio.")
    rendered = render_draft_content(
        db,
        app,
        contact,
        template,
        kind,
        profile,
        resume_id=resume_id,
        resume_choice_required=resume_choice_required,
        extra_values=extra_values,
        original_subject=original_subject,
    )
    attach = kind == "initial"
    draft = EmailDraft(
        application_id=app.id,
        contact_id=contact.id,
        template_id=template.id,
        kind=kind,
        to_email=contact.email,
        subject=rendered.subject,
        body_text=rendered.body,
        resume_id=rendered.resume_id,
        attach_resume=attach and rendered.resume_id is not None if resume_id is not _AUTO else attach,
        resume_choice_required=rendered.requires_choice,
        resume_recommendation=rendered.recommendation,
        render_warnings=rendered.warnings,
        idempotency_key=secrets.token_hex(16),
        campaign_target_id=campaign_target_id,
        sequence=sequence,
    )
    if kind == "followup":
        draft.in_reply_to = app.original_message_id
        draft.thread_id = app.gmail_thread_id
    db.add(draft)
    db.flush()
    db.add(
        EmailDraftRevision(draft_id=draft.id, subject=draft.subject, body_text=draft.body_text, resume_id=draft.resume_id, reason="created")
    )
    if app.email_status in ("None", ""):
        app.email_status = "Draft"
    if app.contact_id is None:
        app.contact_id = contact.id
    label = "Initial" if kind == "initial" else f"Follow-up {sequence - 1}" if campaign_target_id else "Follow-up"
    add_event(db, app, "email_drafted", f"{label} draft #{draft.id} to {contact.email} from '{template.name}'")
    return draft


def update_draft(db: Session, draft: EmailDraft, subject: str, body: str, resume_id: int | None, attach_resume: bool) -> EmailDraft:
    if draft.status not in ("draft", "failed"):
        raise DraftError(f"Draft is '{draft.status}' and can no longer be edited.")
    if "\n" in subject or "\r" in subject:
        raise DraftError("Subject must be a single line.")
    if attach_resume and resume_id is not None and db.get(Resume, resume_id) is None:
        raise DraftError("Selected resume no longer exists.")
    changed = (subject, body, resume_id, attach_resume) != (draft.subject, draft.body_text, draft.resume_id, draft.attach_resume)
    draft.subject = subject.strip()[:300]
    draft.body_text = body.replace("\r\n", "\n").strip()
    draft.attach_resume = attach_resume
    draft.resume_id = resume_id if attach_resume else None
    # an explicit user choice (including "no attachment") resolves the low-confidence requirement
    draft.resume_choice_required = False
    if changed:
        db.add(
            EmailDraftRevision(
                draft_id=draft.id, subject=draft.subject, body_text=draft.body_text, resume_id=draft.resume_id, reason="edit"
            )
        )
    if draft.approved_content_hash and draft.approved_content_hash != content_hash(draft):
        # Material change after campaign approval: automation must not send it until it is approved again.
        draft.approved_content_hash = ""
        from app.services.campaigns import on_draft_changed

        on_draft_changed(db, draft)
    return draft


# ---------------------------------------------------------------- checks


@dataclass
class SendCheck:
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sent_today: int = 0
    cap: int = 0
    mode: str = "draft_only"
    attachment_name: str = ""
    attachment_size: int = 0

    @property
    def ok(self) -> bool:
        return not self.blockers


def live_sent_today(db: Session) -> int:
    start, end = local_day_bounds_utc(local_today())
    return int(
        db.scalar(
            select(func.count(EmailSendEvent.id)).where(
                EmailSendEvent.mode == "live",
                EmailSendEvent.status.in_(("accepted", "unknown")),
                EmailSendEvent.created_at >= start,
                EmailSendEvent.created_at < end,
            )
        )
        or 0
    )


def check_draft(db: Session, draft: EmailDraft, profile: UserProfile | None = None) -> SendCheck:
    profile = profile or get_profile(db)
    chk = SendCheck(mode=profile.send_mode, cap=profile.daily_send_cap)
    contact = draft.contact
    app = draft.application

    if draft.status not in ("draft", "failed", "unknown"):
        chk.blockers.append(f"Draft status is '{draft.status}'.")
    if draft.attempts >= MAX_SEND_ATTEMPTS:
        chk.blockers.append("Maximum send attempts reached — check your Gmail Sent folder before doing anything else.")
    if not eu.is_valid_email_syntax(draft.to_email):
        chk.blockers.append("Recipient address is not valid.")
    if eu.normalize_email(draft.to_email) != contact.email:
        chk.blockers.append("Recipient does not match the contact record.")
    if contact.do_not_contact:
        chk.blockers.append(f"Contact is marked do-not-contact ({contact.dnc_reason or 'no reason given'}).")
    if contact.hard_bounced:
        chk.blockers.append("A previous email to this address hard-bounced.")
    if contact.invalid:
        chk.blockers.append("Contact address is marked invalid.")
    if not contact.verified:
        chk.blockers.append(
            "Recipient address is unverified (no public source recorded). Confirm its provenance on the contact page first."
        )
    if eu.is_placeholder_domain(draft.to_email) and profile.send_mode == "live":
        chk.blockers.append("Recipient uses a placeholder/example domain.")

    lint = eu.lint_email(draft.subject, draft.body_text, draft.kind)
    chk.blockers.extend(lint.errors)
    chk.warnings.extend(lint.warnings)

    if draft.resume_choice_required and not (auto_approve_resumes(profile) and draft.resume_id):
        chk.blockers.append("Resume match confidence is low or ambiguous — choose a resume (or 'no attachment') explicitly.")
    if draft.attach_resume:
        resume = draft.resume
        if resume is None:
            chk.blockers.append("No resume selected for attachment.")
        else:
            chk.attachment_name = resume.attachment_filename
            chk.attachment_size = resume.size_bytes
            if resume.size_bytes > 10 * 1024 * 1024:
                chk.blockers.append("Attachment exceeds 10 MB.")
            if not resume.is_active:
                chk.warnings.append(f"Resume '{resume.label}' is archived (inactive). Check it is still the version you want.")
            if not attachment_file_ok(resume):
                chk.blockers.append(
                    f"The PDF for '{resume.label}' is missing from storage. Open Resumes → '{resume.label}' → Replace PDF "
                    "(or pick another resume); campaigns stay linked."
                )

    campaign = draft.campaign_target.campaign if draft.campaign_target is not None else None
    if draft.kind == "initial":
        already = db.scalar(
            select(func.count(EmailDraft.id)).where(
                EmailDraft.application_id == app.id, EmailDraft.kind == "initial", EmailDraft.status == "sent", EmailDraft.id != draft.id
            )
        )
        if already:
            chk.blockers.append("An application email was already sent for this application — use the Follow-up Manager.")
        cutoff = utcnow() - timedelta(days=profile.recontact_cooldown_days)
        recent_q = select(func.count(EmailDraft.id)).where(
            EmailDraft.contact_id == contact.id,
            EmailDraft.status == "sent",
            EmailDraft.sent_at >= cutoff,
            EmailDraft.id != draft.id,
        )
        if campaign is not None:
            # Positions you approved together in one campaign are not "repeated contact" for each other.
            from app.models import CampaignTarget

            same_campaign = select(CampaignTarget.id).where(CampaignTarget.campaign_id == campaign.id)
            recent_q = recent_q.where(or_(EmailDraft.campaign_target_id.is_(None), EmailDraft.campaign_target_id.not_in(same_campaign)))
        recent = db.scalar(recent_q)
        if recent:
            chk.blockers.append(
                f"You already emailed {contact.email} in the last {profile.recontact_cooldown_days} days — avoid repeated contact."
            )
    else:
        if app.replied_at:
            chk.blockers.append("A reply was detected — no follow-up needed.")
        if app.bounced_at:
            chk.blockers.append("The original email bounced.")
        if app.followup_status in ("no_followup", "closed"):
            chk.blockers.append(f"Application follow-up status is '{app.followup_status}'.")
        if not app.sent_at:
            chk.blockers.append("The original application email has not been sent.")
        sent_fus = db.scalar(
            select(func.count(EmailDraft.id)).where(
                EmailDraft.application_id == app.id, EmailDraft.kind == "followup", EmailDraft.status == "sent"
            )
        )
        limit = (campaign.max_attempts - 1) if campaign is not None else profile.max_followups_per_application
        if (sent_fus or 0) >= limit:
            chk.blockers.append(f"Follow-up limit reached ({limit} per application).")

    chk.sent_today = live_sent_today(db)
    if profile.send_mode == "live" and chk.sent_today >= profile.daily_send_cap:
        chk.blockers.append(f"Daily sending cap reached ({chk.sent_today}/{profile.daily_send_cap}).")
    state = get_gmail_state(db)
    if not state.refresh_token_enc:
        chk.blockers.append("Gmail is not connected.")
    elif state.auth_error:
        chk.blockers.append("Gmail authorization expired or was revoked — reconnect Gmail in Settings.")
    elif profile.send_mode == "draft_only" and SCOPE_COMPOSE not in state.scopes.split():
        chk.blockers.append(
            "Draft-only mode needs the gmail.compose permission (GMAIL_DRAFTS_ENABLED=true, then reconnect Gmail) — "
            "or switch to test mode in Settings."
        )
    if profile.send_mode == "live" and not profile.full_name:
        chk.blockers.append("Add your full name in Settings before sending live.")
    return chk


# ---------------------------------------------------------------- send


@dataclass
class SendOutcome:
    status: str
    message: str
    event: EmailSendEvent | None = None


def attachment_file_ok(resume: Resume) -> bool:
    """The stored PDF can be attached: on disk or in the database copy (checksum is verified again when reading)."""
    from app.services.resumes import resume_available

    return resume_available(resume)


def _attachment(draft: EmailDraft) -> tuple[str, bytes] | None:
    if not draft.attach_resume or draft.resume is None:
        return None
    return draft.resume.attachment_filename, read_resume_bytes(draft.resume)


def _event(draft: EmailDraft, mode: str, status: str, to_email: str, subject: str, att: tuple[str, bytes] | None) -> EmailSendEvent:
    return EmailSendEvent(
        draft_id=draft.id,
        application_id=draft.application_id,
        mode=mode,
        status=status,
        to_email=to_email,
        subject=subject,
        attachment_name=att[0] if att else "",
        attachment_size=len(att[1]) if att else 0,
        attachment_sha256=hashlib.sha256(att[1]).hexdigest() if att else "",
        rfc822_message_id=draft.rfc822_message_id,
    )


def reconcile_unknown(db: Session, draft: EmailDraft, client: GmailClient) -> bool:
    """For a draft whose previous attempt had an ambiguous result, search Sent for its Message-ID."""
    if not draft.rfc822_message_id or not client.can_read():
        return False
    mid = draft.rfc822_message_id.strip("<>")
    ids = client.list_message_ids(f"rfc822msgid:{mid} in:sent", max_results=1)
    if not ids:
        return False
    msg = client.get_message(ids[0], fmt="metadata")
    mark_sent(db, draft, ids[0], str(msg.get("threadId", "")), note="Confirmed in Gmail Sent after an ambiguous attempt")
    return True


def mark_sent(db: Session, draft: EmailDraft, gmail_id: str, thread_id: str, note: str = "", at: datetime | None = None) -> None:
    now = at or utcnow()
    draft.status = "sent"
    draft.sent_at = now
    draft.gmail_message_id = gmail_id
    draft.thread_id = thread_id or draft.thread_id
    draft.last_error = ""
    app = draft.application
    profile = get_profile(db)
    if draft.kind == "initial":
        app.email_status = "Sent"
        app.sent_at = now
        app.gmail_thread_id = thread_id or app.gmail_thread_id
        app.original_message_id = draft.rfc822_message_id
        app.original_subject = draft.subject
        app.resume_id = draft.resume_id if draft.attach_resume else app.resume_id
        app.next_followup_on = local_today() + timedelta(days=profile.followup_default_days)
        app.followup_status = "none"
        from app.services.common import set_stage

        if set_stage(db, app, "Applied", "application email sent", only_forward=True) and not app.application_method:
            app.application_method = "Email"
        if app.job is not None and app.job.status not in ("Applied",):
            app.job.status = "Applied"
    else:
        app.email_status = "Follow-up Sent"
        app.followup_status = "sent"
        fu = db.scalar(select(FollowUp).where(FollowUp.draft_id == draft.id))
        if fu is not None:
            fu.status = "sent"
            fu.sent_at = now
    add_event(
        db,
        app,
        "email_sent" if draft.kind == "initial" else "followup_sent",
        f"Accepted by Gmail for {draft.to_email}. {note}".strip(),
        at=now,
    )
    if draft.campaign_target_id:
        from app.services.campaigns import on_draft_sent

        on_draft_sent(db, draft)


_mark_sent = mark_sent  # backwards-compatible name


def thread_headers(db: Session, draft: EmailDraft) -> tuple[str, str]:
    """For a follow-up: the Gmail thread and the In-Reply-To / References chain, taken from what was actually sent.

    Campaign follow-ups are written (and approved) before the first email goes out, so threading is filled in at
    send time. These are headers, not content: the approved content hash does not change.
    """
    app = draft.application
    if not draft.thread_id:
        draft.thread_id = app.gmail_thread_id
    prior = db.scalars(
        select(EmailDraft.rfc822_message_id)
        .where(
            EmailDraft.application_id == app.id, EmailDraft.status == "sent", EmailDraft.id != draft.id, EmailDraft.rfc822_message_id != ""
        )
        .order_by(EmailDraft.sent_at)
    ).all()
    chain = [m for m in dict.fromkeys([app.original_message_id, *prior]) if m]
    if not chain:
        return draft.in_reply_to, draft.in_reply_to
    draft.in_reply_to = chain[-1]
    return chain[-1], " ".join(chain[-10:])


def send_draft(
    db: Session,
    draft_id: int,
    approved_hash: str,
    gmail_factory: GmailFactory,
    actor: str = "owner",
    ip: str = "",
    *,
    automation: bool = False,
    confirmed_not_sent: bool = False,
) -> SendOutcome:
    """Send (or test-send / create Gmail draft for) one reviewed draft. Requires the hash of the
    exact content the user approved in the preview.

    ``automation=True`` is used only by the campaign scheduler: it additionally requires live mode and the content
    hash the owner approved for that campaign, and it never re-sends after an attempt with an uncertain result
    unless Gmail's Sent folder can be checked first.
    """
    draft = db.get(EmailDraft, draft_id)
    if draft is None:
        raise DraftError("Draft not found.")
    profile = get_profile(db)
    if not secrets.compare_digest(content_hash(draft), approved_hash or ""):
        raise DraftError("The draft changed after you reviewed it. Review the preview again before sending.")
    if automation:
        if profile.send_mode != "live":
            raise DraftError("Automated campaign sending only runs in Live mode.")
        if not draft.approved_content_hash or not secrets.compare_digest(draft.approved_content_hash, approved_hash):
            raise DraftError("This email has not been approved for automated sending in its current form.")
        if profile.automation_emergency_stop or not profile.automation_opt_in:
            raise DraftError("Campaign automation is switched off (emergency stop or not enabled in Settings).")
    chk = check_draft(db, draft, profile)
    if not chk.ok:
        raise DraftError("Cannot send: " + " ".join(chk.blockers))
    mode = profile.send_mode
    try:
        client = gmail_factory(db)
    except GmailNotConnected as exc:
        raise DraftError(str(exc)) from exc
    with client:
        sender = client.state.email_address
        if mode == "test_self":
            return _send_test(db, draft, client, sender, profile, actor, ip)
        if draft.status == "unknown" and not client.can_read() and (automation or not confirmed_not_sent):
            raise DraftError(
                "The previous attempt may have reached Gmail and ApplyFlow cannot check your Sent folder (no read permission). "
                "Check Gmail Sent yourself; if the email is not there, tick the confirmation and approve again."
            )

        # Claim the draft atomically: protects against double clicks and concurrent requests.
        claimed = db.execute(
            update(EmailDraft)
            .where(
                EmailDraft.id == draft.id, EmailDraft.status.in_(("draft", "failed", "unknown")), EmailDraft.attempts < MAX_SEND_ATTEMPTS
            )
            .values(status="sending", attempts=EmailDraft.attempts + 1, approved_at=utcnow())
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:  # type: ignore[attr-defined]
            db.rollback()
            raise DraftError("This draft is already being sent or was sent.")
        db.commit()
        db.refresh(draft)
        audit(db, "send.approved", "draft", draft.id, actor=actor, ip=ip, mode=mode, to=draft.to_email, hash=approved_hash[:12])
        add_event(db, draft.application, "send_approved", f"Approved {mode.replace('_', ' ')} for draft #{draft.id}")
        db.commit()

        if draft.attempts > 1:
            try:
                if reconcile_unknown(db, draft, client):
                    db.commit()
                    return SendOutcome("sent", "This email had already been accepted by Gmail; no duplicate was sent.")
            except GmailError:
                draft.status = "unknown"
                draft.last_error = "Could not verify whether the previous attempt was sent; check Gmail Sent before retrying."
                db.commit()
                raise DraftError(draft.last_error) from None

        if not draft.rfc822_message_id:
            draft.rfc822_message_id = eu.new_message_id(sender)
        in_reply_to, references = thread_headers(db, draft) if draft.kind == "followup" else ("", "")
        try:
            att = _attachment(draft)
            msg = eu.build_message(
                from_name=profile.full_name,
                from_email=sender,
                to_email=draft.to_email,
                subject=draft.subject,
                body_text=draft.body_text,
                message_id=draft.rfc822_message_id,
                attachment=att,
                in_reply_to=in_reply_to,
                references=references,
            )
        except Exception as exc:
            draft.status = "failed"
            draft.last_error = f"Could not build email: {exc}"
            db.commit()
            raise DraftError(draft.last_error) from exc
        raw = eu.to_gmail_raw(msg)
        event = _event(draft, mode, "pending", draft.to_email, draft.subject, att)
        db.add(event)
        try:
            if mode == "draft_only":
                result = client.create_draft(raw, draft.thread_id)
                message = result.get("message", {})
                draft.status = "gmail_draft"
                draft.gmail_draft_id = str(result.get("id", ""))
                draft.gmail_message_id = str(message.get("id", ""))
                draft.thread_id = str(message.get("threadId", draft.thread_id))
                app = draft.application
                if draft.kind == "initial":
                    app.gmail_thread_id = draft.thread_id
                    app.original_message_id = draft.rfc822_message_id
                    app.original_subject = draft.subject
                    app.email_status = "Draft"
                event.status = "gmail_draft"
                event.gmail_message_id = draft.gmail_message_id
                event.gmail_thread_id = draft.thread_id
                event.api_status_code = 200
                event.api_result = "Draft created in Gmail (not sent)"
                add_event(db, app, "gmail_draft_created", "Draft created in your Gmail Drafts folder; send it from Gmail when ready.")
                db.commit()
                return SendOutcome("gmail_draft", "Draft created in Gmail. Nothing was sent.", event)

            result = client.send_raw(raw, draft.thread_id)
            event.status = "accepted"
            event.gmail_message_id = str(result.get("id", ""))
            event.gmail_thread_id = str(result.get("threadId", ""))
            event.api_status_code = 200
            event.api_result = "labels: " + ",".join(result.get("labelIds", []))
            mark_sent(db, draft, event.gmail_message_id, event.gmail_thread_id)
            audit(db, "send.accepted", "draft", draft.id, actor=actor, ip=ip, gmail_id=event.gmail_message_id)
            db.commit()
            return SendOutcome("sent", "Sent — accepted by Gmail. (This does not guarantee inbox delivery.)", event)
        except GmailError as exc:
            event.status = "unknown" if exc.ambiguous else "failed"
            event.api_status_code = exc.status
            event.error = str(exc)[:1000]
            draft.status = "unknown" if exc.ambiguous else "failed"
            draft.last_error = str(exc)[:1000]
            audit(db, "send.failed", "draft", draft.id, actor=actor, ip=ip, error=str(exc)[:300], ambiguous=exc.ambiguous)
            db.commit()
            hint = " The result is uncertain; ApplyFlow will check Gmail Sent before any retry." if exc.ambiguous else ""
            raise DraftError(f"Gmail did not accept the email: {exc}.{hint}") from exc


def _send_test(db: Session, draft: EmailDraft, client: GmailClient, sender: str, profile: UserProfile, actor: str, ip: str) -> SendOutcome:
    att = _attachment(draft)
    note = f"[ApplyFlow TEST — the real recipient would be {draft.to_email}]\n\n"
    msg = eu.build_message(
        from_name=profile.full_name,
        from_email=sender,
        to_email=sender,
        subject=f"[TEST] {draft.subject}",
        body_text=note + draft.body_text,
        message_id=eu.new_message_id(sender),
        attachment=att,
    )
    event = _event(draft, "test_self", "pending", sender, f"[TEST] {draft.subject}", att)
    db.add(event)
    try:
        result = client.send_raw(eu.to_gmail_raw(msg))
    except GmailError as exc:
        event.status = "failed"
        event.error = str(exc)[:1000]
        event.api_status_code = exc.status
        db.commit()
        raise DraftError(f"Test send failed: {exc}") from exc
    event.status = "test_accepted"
    event.gmail_message_id = str(result.get("id", ""))
    event.gmail_thread_id = str(result.get("threadId", ""))
    event.api_status_code = 200
    draft.test_sent_at = utcnow()
    audit(db, "send.test", "draft", draft.id, actor=actor, ip=ip, to_self=True)
    add_event(db, draft.application, "test_sent", f"Test copy sent to your own address ({sender}).")
    db.commit()
    return SendOutcome("test_sent", f"Test email sent to your own address ({sender}). The recruiter was not emailed.", event)


def send_test_copy(db: Session, draft_id: int, gmail_factory: GmailFactory, actor: str = "owner", ip: str = "") -> SendOutcome:
    """Send a [TEST] copy of a draft to your own connected address, whatever the sending mode. The recipient is never emailed."""
    draft = db.get(EmailDraft, draft_id)
    if draft is None:
        raise DraftError("Draft not found.")
    if draft.attach_resume and (draft.resume is None or not attachment_file_ok(draft.resume)):
        label = draft.resume.label if draft.resume is not None else "the selected resume"
        raise DraftError(f"The PDF for '{label}' is missing. Open Resumes → '{label}' → Replace PDF, or choose another resume.")
    try:
        client = gmail_factory(db)
    except GmailNotConnected as exc:
        raise DraftError(str(exc)) from exc
    with client:
        return _send_test(db, draft, client, client.state.email_address, get_profile(db), actor, ip)


def default_gmail_factory(db: Session) -> GmailClient:
    return GmailClient(db)


def recover_stale_sending(db: Session, older_than: timedelta = STALE_SENDING) -> int:
    """A draft left in 'sending' (process crashed or restarted mid-send) becomes 'unknown'.

    'unknown' means "may or may not have reached Gmail": the next attempt first searches Gmail Sent for its
    Message-ID, so recovering never creates a duplicate.
    """
    cutoff = utcnow() - older_than
    stale = db.scalars(select(EmailDraft).where(EmailDraft.status == "sending", EmailDraft.updated_at < cutoff)).all()
    for d in stale:
        d.status = "unknown"
        d.last_error = "The send was interrupted (app restart?). ApplyFlow will check Gmail Sent before any new attempt."
        add_event(db, d.application, "send_interrupted", f"Draft #{d.id}: send interrupted; result unknown until Gmail Sent is checked")
    if stale:
        db.commit()
    return len(stale)
