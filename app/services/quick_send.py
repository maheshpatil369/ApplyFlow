"""Quick Send: email + position -> one email, sent through the normal checked send path.

Everything else (company name and website, contact name, schedule, custom note, extra positions) is optional and can be
added later from the Company / Contact pages. What Quick Send does for you:

* records the address as a contact "provided by you" (the pop-up asks you to confirm it was published for hiring or
  shared with you), refusing do-not-contact / bounced / invalid addresses and duplicates;
* derives a provisional company record from the email's domain (not for Gmail/Yahoo/… addresses), named after the
  domain so it is obviously a placeholder you can rename; nothing about the company is invented or researched;
* writes the email from the "Quick Send — short intro" template using only your profile and the best-matching resume
  (project / internship lines verbatim), attaches that resume, and then follows the sending mode:
  Live -> sent, Draft -> Gmail draft, Test -> test copy to yourself;
* never leaves you stuck: if something needs your attention (no name in your profile, no resume, Gmail not connected,
  an unsure resume match in strict mode, Gmail refusing the email …) the email is kept as a draft with the reason.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Application, Company, Contact, EmailDraft, EmailDraftRevision, EmailTemplate
from app.services import drafts as ds
from app.services import email_utils as eu
from app.services import normalize as nz
from app.services.common import add_event, audit, get_profile
from app.services.company_research import find_or_create_company
from app.services.drafts import DraftError, auto_approve_resumes, create_draft, ensure_default_templates
from app.services.matching import match_job
from app.services.outreach import internship_highlight, key_skills_for, project_highlight, resume_top_skills
from app.services.resumes import all_resumes
from app.services.skills import extract_skills

QUICK_TEMPLATE = "Quick Send — short intro"
FREE_MAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.in",
    "yahoo.co.in",
    "ymail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "proton.me",
    "protonmail.com",
    "rediffmail.com",
    "zoho.com",
    "mail.com",
    "gmx.com",
}
_LOCK = threading.Lock()  # one Quick Send at a time: a double click or retry can never send the same email twice


@dataclass
class QuickSendResult:
    status: str  # sent | gmail_draft | test_sent | saved | error
    message: str
    reasons: list[str] = field(default_factory=list)
    draft: EmailDraft | None = None
    contact: Contact | None = None
    company: Company | None = None
    subject: str = ""
    attachment: str = ""

    @property
    def ok(self) -> bool:
        return self.status in ("sent", "gmail_draft", "test_sent")


def _error(message: str, draft: EmailDraft | None = None) -> QuickSendResult:
    return QuickSendResult("error", message, draft=draft)


def company_domain(email: str) -> str | None:
    """The domain to record as the company's website, or None for personal mail providers and placeholder domains."""
    domain = eu.normalize_email(email).rpartition("@")[2]
    if not domain or domain in FREE_MAIL_DOMAINS or eu.is_placeholder_domain(email):
        return None
    return domain


def _contact_problem(db: Session, contact: Contact | None, position: str) -> QuickSendResult | None:
    """Reasons that stop Quick Send before anything is created."""
    if contact is None:
        return None
    if contact.do_not_contact:
        return _error(f"{contact.email} is marked do-not-contact ({contact.dnc_reason or 'no reason given'}). It was not emailed.")
    if contact.hard_bounced:
        return _error(
            f"A previous email to {contact.email} hard-bounced, so it was not emailed. "
            "Clear the bounce on the contact page if the address was fixed."
        )
    if contact.invalid:
        return _error(f"{contact.email} is marked invalid, so it was not emailed.")
    for d in db.scalars(
        select(EmailDraft).where(EmailDraft.contact_id == contact.id, EmailDraft.kind == "initial", EmailDraft.status != "cancelled")
    ).all():
        if d.application.job_title.lower() == position.lower():
            state = "already sent" if d.status == "sent" else "already in progress"
            return _error(
                f"An email to {contact.email} for “{d.application.job_title}” is {state}. "
                "Open it from Email Tracking instead of sending it twice.",
                draft=d,
            )
    profile = get_profile(db)
    cutoff = utcnow() - timedelta(days=profile.recontact_cooldown_days)
    recent = db.scalar(
        select(EmailDraft)
        .where(EmailDraft.contact_id == contact.id, EmailDraft.status == "sent", EmailDraft.sent_at >= cutoff)
        .order_by(EmailDraft.sent_at.desc())
        .limit(1)
    )
    if recent is not None:
        return _error(
            f"You already emailed {contact.email} within the last {profile.recontact_cooldown_days} days "
            f"(“{recent.application.job_title}”). To cover several positions for the same person use HR Outreach, "
            "or follow up from Follow-ups.",
            draft=recent,
        )
    return None


def _template(db: Session) -> EmailTemplate:
    ensure_default_templates(db)
    template = db.scalar(select(EmailTemplate).where(EmailTemplate.name == QUICK_TEMPLATE))
    if template is None:  # pragma: no cover - ensure_default_templates just created it
        raise DraftError("The Quick Send template is missing; open Email Studio once to restore the defaults.")
    return template


def quick_send(
    db: Session,
    email_raw: str,
    position_raw: str,
    *,
    gmail_factory: ds.GmailFactory | None = None,
    actor: str = "owner",
    ip: str = "",
) -> QuickSendResult:
    with _LOCK:
        prepared = prepare(db, email_raw, position_raw, actor=actor, ip=ip)
        if prepared.status != "ready":
            return prepared
        return deliver(db, prepared, gmail_factory=gmail_factory, actor=actor, ip=ip)


def prepare(
    db: Session,
    email_raw: str,
    position_raw: str,
    *,
    company: Company | None = None,
    subject: str | None = None,
    body: str | None = None,
    notes: str = "Created with Quick Send — add company details, contact name and notes later.",
    source: str = "Quick Send",
    actor: str = "owner",
    ip: str = "",
) -> QuickSendResult:
    """Create contact, application and draft. Returns status "ready" (call :func:`deliver`), "saved" or "error".

    ``company`` overrides the company derived from the email domain; ``subject`` / ``body`` replace the template text
    (Smart Email writes its own). Call it under :data:`_LOCK` together with :func:`deliver`.
    """
    email = eu.normalize_email(email_raw)
    position = nz.collapse_ws(position_raw)[:300]
    if not eu.is_valid_email_syntax(email):
        return _error("Enter a valid email address, for example hr@company.com.")
    if not position:
        return _error("Enter the position or role you are applying for.")
    if subject is not None and ("\n" in subject or "\r" in subject or not subject.strip()):
        return _error("The subject must be a single, non-empty line.")
    if body is not None and not body.strip():
        return _error("The email body is empty.")

    contact = db.scalar(select(Contact).where(Contact.email == email))
    problem = _contact_problem(db, contact, position)
    if problem is not None:
        return problem

    profile = get_profile(db)
    resumes = all_resumes(db)
    rec = match_job(profile, resumes, position).resume
    resume_id = rec.get("recommended_id")
    need_choice = bool(rec.get("requires_choice")) and not (auto_approve_resumes(profile) and resume_id)
    resume = next((r for r in resumes if r.id == resume_id), None)

    if company is None:
        domain = company_domain(email)
        company = find_or_create_company(db, "", domain) if domain else None
    if contact is None:
        contact = Contact(
            email=email,
            company=company.name if company else "",
            company_id=company.id if company else None,
            source_type="quick_send",
            verified=True,
            verified_note=f"Provided by you in {source}",
            discovered_at=utcnow(),
        )
        db.add(contact)
        db.flush()
    else:
        if company is not None and contact.company_id is None:
            contact.company_id = company.id
            contact.company = contact.company or company.name
        if not contact.verified:
            contact.verified, contact.verified_note = True, f"Confirmed by you in {source}"
    audit(db, "quick_send.contact", "contact", contact.id, actor=actor, ip=ip)

    app = Application(
        company=company.name if company else "Not listed",
        job_title=position,
        contact_id=contact.id,
        company_id=company.id if company else None,
        resume_id=resume_id,
        notes=notes,
    )
    db.add(app)
    db.flush()
    add_event(db, app, "created", f"{source}: {position} → {contact.email}")

    skills = extract_skills(position)
    project = project_highlight(resume, skills or resume_top_skills(resume))
    internship = internship_highlight(resume)
    extra = {
        "project_highlight": project,
        "internship_highlight": internship,
        "highlights_heading": "Relevant experience from my resume:" if (project or internship) else "",
        **key_skills_for(db, resume_id, app),
    }
    if not contact.name.strip():
        extra["recruiter_name_or_team"] = "Hiring Team"  # never "<domain> Hiring Team"
    draft = create_draft(
        db, app, contact, _template(db), "initial", profile, resume_id=resume_id, resume_choice_required=need_choice, extra_values=extra
    )
    if subject is not None or body is not None:
        draft.subject = (subject if subject is not None else draft.subject).strip()[:300]
        draft.body_text = (body if body is not None else draft.body_text).replace("\r\n", "\n").strip()
        draft.render_warnings = []
        db.add(
            EmailDraftRevision(
                draft_id=draft.id, subject=draft.subject, body_text=draft.body_text, resume_id=draft.resume_id, reason="edit"
            )
        )
    db.commit()
    attachment = resume.attachment_filename if resume and draft.attach_resume else ""

    def result(status: str, message: str, reasons: list[str] | None = None) -> QuickSendResult:
        return QuickSendResult(
            status, message, reasons or [], draft=draft, contact=contact, company=company, subject=draft.subject, attachment=attachment
        )

    blockers = ds.check_draft(db, draft, profile).blockers
    if blockers:
        if not resumes:
            blockers = [
                "No resume uploaded yet — upload one on the Resumes page (or open the draft and choose “No attachment”)."
                if "Resume match" in b
                else b
                for b in blockers
            ]
        audit(db, "quick_send.saved", "draft", draft.id, actor=actor, ip=ip, to=email, reasons=len(blockers))
        db.commit()
        return result("saved", f"Saved as a draft for {email} — not sent yet.", blockers)
    return result("ready", f"Ready to send to {email}.")


def deliver(
    db: Session,
    prepared: QuickSendResult,
    *,
    gmail_factory: ds.GmailFactory | None = None,
    actor: str = "owner",
    ip: str = "",
    expected_hash: str | None = None,
) -> QuickSendResult:
    """Send a draft made by :func:`prepare` through the normal checked path (Live / Draft / Test mode).

    ``expected_hash`` (from :func:`app.services.drafts.content_hash` when it was queued) makes sure an email edited in
    the meantime is not sent unseen: Gmail is not called and the draft stays as it is.
    """
    draft, contact, company = prepared.draft, prepared.contact, prepared.company
    assert draft is not None and contact is not None
    db.refresh(draft)
    email, position = draft.to_email, draft.application.job_title

    def result(status: str, message: str, reasons: list[str] | None = None) -> QuickSendResult:
        return QuickSendResult(
            status,
            message,
            reasons or [],
            draft=draft,
            contact=contact,
            company=company,
            subject=draft.subject,
            attachment=prepared.attachment,
        )

    if draft.status not in ("draft", "failed"):
        return result("saved", f"The email to {email} is already '{draft.status}', so it was not sent again.")
    blockers = ds.check_draft(db, draft).blockers
    if blockers:
        return result("saved", f"Saved as a draft for {email} — not sent yet.", blockers)
    try:
        outcome = ds.send_draft(
            db, draft.id, expected_hash or ds.content_hash(draft), gmail_factory or ds.default_gmail_factory, actor=actor, ip=ip
        )
    except DraftError as exc:
        db.rollback()
        audit(db, "quick_send.failed", "draft", draft.id, actor=actor, ip=ip, to=email)
        db.commit()
        return result("saved", f"Saved as a draft for {email} — it was not sent.", [str(exc)])

    audit(db, "quick_send.done", "draft", draft.id, actor=actor, ip=ip, to=email, result=outcome.status, position=position[:80])
    if outcome.status == "sent" and company is not None and company.status in ("Researching", "Suitable"):
        company.status = "Contacted"
    db.commit()
    db.refresh(draft)
    sender = ""
    if outcome.status == "test_sent" and outcome.event is not None:
        sender = outcome.event.to_email
    messages = {
        "sent": f"Sent to {email} for {position}. Gmail accepted it (that does not guarantee inbox delivery).",
        "gmail_draft": f"Gmail draft created for {email}. Nothing was sent"
        + " — Live mode is OFF. Send it from Gmail, or turn Live ON in the top bar and send it from Email Tracking.",
        "test_sent": f"Test copy sent to your own Gmail{f' ({sender})' if sender else ''}. {email} was not emailed.",
    }
    return result(outcome.status, messages.get(outcome.status, outcome.message))
