"""HR outreach: turn "company + HR email(s) + position(s)" into a reviewed campaign with one email thread per pair.

* Each position gets its own match analysis, its own resume and its own personalised email (subject, skills, project
  and internship highlights come from the resume selected for that position) — never one generic email.
* Each (position, recipient) pair gets an Application (timeline) and a CampaignTarget (schedule) with an initial draft
  and the follow-up drafts the campaign allows. Everything is a draft until you approve it.
* Recipient addresses you type in are recorded with your provenance note ("Provided by you: …"). Addresses that are
  suppressed (do-not-contact, bounced, invalid) are refused, and possible duplicate outreach is reported first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import (
    Application,
    CampaignPosition,
    CampaignTarget,
    Company,
    Contact,
    EmailDraft,
    EmailTemplate,
    JobPosting,
    OutreachCampaign,
    Resume,
)
from app.services import email_utils as eu
from app.services import normalize as nz
from app.services.common import add_event, audit, get_profile, is_past, local_now_label, local_to_utc
from app.services.company_research import company_jobs, find_or_create_company, normalize_domain
from app.services.drafts import DraftError, auto_approve_resumes, create_draft, ensure_default_templates, render_draft_content
from app.services.matching import find_job_for_title, match_job
from app.services.resumes import all_resumes, resume_skills
from app.services.skills import count_skills, extract_skills

MAX_POSITIONS = 10
MAX_RECIPIENTS = 10
INTERN_LINE = re.compile(r"\bintern(?:ship)?\b", re.I)
HEADING_ONLY = re.compile(r"^\s*(internships?|experience|work experience|projects?)\s*:?\s*$", re.I)


class OutreachError(ValueError):
    pass


# ---------------------------------------------------------------- input parsing


@dataclass
class ParsedEmails:
    valid: list[str] = field(default_factory=list)
    invalid: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)


def parse_emails(text: str) -> ParsedEmails:
    out = ParsedEmails()
    for raw in re.split(r"[\s,;]+", text or ""):
        raw = raw.strip().strip("<>\"'")
        if not raw:
            continue
        email = eu.normalize_email(raw)
        if not eu.is_valid_email_syntax(email):
            out.invalid.append(raw[:254])
        elif email in out.valid:
            out.duplicates.append(email)
        else:
            out.valid.append(email)
    return out


def parse_positions(values: list[str]) -> tuple[list[str], list[str]]:
    """Clean, de-duplicated (case-insensitive) position titles + the duplicates that were removed."""
    kept: list[str] = []
    dupes: list[str] = []
    for v in values:
        for part in str(v).split("\n"):
            title = nz.collapse_ws(part)[:300]
            if not title:
                continue
            if title.lower() in (k.lower() for k in kept):
                dupes.append(title)
            else:
                kept.append(title)
    return kept, dupes


@dataclass
class ScheduleInput:
    schedule_kind: str = "interval"  # once | interval
    interval_days: int = 2
    start_date: str = ""
    start_time: str = ""
    max_attempts: int = 3
    max_per_day: int = 3

    def validate(self, previous_start: datetime | None = None) -> list[str]:
        """Field checks. A start time must be from now onward; ``previous_start`` (when editing) may stay as it was."""
        errors = []
        if self.schedule_kind not in ("once", "interval"):
            errors.append("Choose a valid schedule.")
        if not 1 <= self.interval_days <= 7:
            errors.append("The interval must be between 1 and 7 days.")
        if not 1 <= self.max_attempts <= 10:
            errors.append("Maximum attempts must be between 1 and 10.")
        if not 1 <= self.max_per_day <= 50:
            errors.append("Maximum emails per day must be between 1 and 50.")
        try:
            start = self.start_at()
        except ValueError:
            errors.append("Start date/time is not valid.")
        else:
            if start is not None and is_past(start) and not (previous_start and abs((start - previous_start).total_seconds()) < 60):
                errors.append(f"The start time has already passed — it is {local_now_label()} now. Pick a time from now onward.")
        return errors

    def attempts(self) -> int:
        return 1 if self.schedule_kind == "once" else self.max_attempts

    def start_at(self) -> datetime | None:
        if not self.start_date:
            return None
        return local_to_utc(self.start_date, self.start_time or "09:00")


@dataclass
class OutreachInput:
    company_name: str
    domain: str
    emails_text: str
    positions: list[str]
    job_ids: list[int] = field(default_factory=list)
    recipient_name: str = ""
    provenance_note: str = ""
    provenance_url: str = ""
    provenance_confirmed: bool = False
    additional_info: str = ""
    custom_note: str = ""
    template_id: int | None = None
    schedule: ScheduleInput = field(default_factory=ScheduleInput)
    allow_duplicates: bool = False


@dataclass
class Preflight:
    company_name: str = ""
    domain: str = ""
    emails: ParsedEmails = field(default_factory=ParsedEmails)
    positions: list[str] = field(default_factory=list)
    duplicate_positions: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    duplicate_campaigns: list[str] = field(default_factory=list)
    history: list[tuple[Contact, list[EmailDraft]]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def preflight(db: Session, data: OutreachInput) -> Preflight:
    pf = Preflight(company_name=nz.collapse_ws(data.company_name)[:200])
    if data.domain.strip():
        try:
            pf.domain = normalize_domain(data.domain)
        except ValueError as exc:
            pf.errors.append(str(exc))
    if not pf.company_name and not pf.domain:
        pf.errors.append("Enter the company name or its website/domain.")
    pf.emails = parse_emails(data.emails_text)
    if pf.emails.invalid:
        pf.errors.append("Not valid email addresses: " + ", ".join(pf.emails.invalid[:5]))
    if pf.emails.duplicates:
        pf.warnings.append("Duplicate addresses removed: " + ", ".join(dict.fromkeys(pf.emails.duplicates)))
    if not pf.emails.valid:
        pf.errors.append("Enter at least one HR/recruiter email address.")
    if len(pf.emails.valid) > MAX_RECIPIENTS:
        pf.errors.append(f"At most {MAX_RECIPIENTS} recipients per campaign.")
    pf.positions, pf.duplicate_positions = parse_positions(data.positions)
    job_titles = [j.title for j in db.scalars(select(JobPosting).where(JobPosting.id.in_(data.job_ids or [0]))).all()]
    for t in job_titles:
        if t.lower() not in (p.lower() for p in pf.positions):
            pf.positions.append(t)
    if pf.duplicate_positions:
        pf.warnings.append("Duplicate positions removed: " + ", ".join(pf.duplicate_positions))
    if not pf.positions:
        pf.errors.append("Add at least one hiring position.")
    if len(pf.positions) > MAX_POSITIONS:
        pf.errors.append(f"At most {MAX_POSITIONS} positions per campaign.")
    pf.errors.extend(data.schedule.validate())
    if not data.provenance_confirmed:
        pf.errors.append("Confirm where you got the recipient address(es) — ApplyFlow only emails addresses with a recorded source.")
    elif not (data.provenance_note.strip() or nz.is_http_url(data.provenance_url.strip())):
        pf.errors.append("Briefly note where the address came from (e.g. 'Job post on company site', 'Recruiter's LinkedIn message').")
    if data.provenance_url.strip() and not nz.is_http_url(data.provenance_url.strip()):
        pf.errors.append("The source URL must start with http:// or https://")
    for email in pf.emails.valid:
        c = db.scalar(select(Contact).where(Contact.email == email))
        if c is None:
            continue
        if c.do_not_contact:
            pf.errors.append(f"{email} is marked do-not-contact ({c.dnc_reason or 'no reason given'}).")
        if c.hard_bounced:
            pf.errors.append(f"A previous email to {email} hard-bounced.")
        if c.invalid:
            pf.errors.append(f"{email} is marked invalid.")
        drafts = list(
            db.scalars(
                select(EmailDraft)
                .where(EmailDraft.contact_id == c.id, EmailDraft.status.not_in(("cancelled",)))
                .order_by(EmailDraft.created_at.desc())
            ).all()
        )
        if drafts:
            pf.history.append((c, drafts))
        for tgt in db.scalars(select(CampaignTarget).where(CampaignTarget.contact_id == c.id, CampaignTarget.status != "cancelled")).all():
            if tgt.position.title.lower() in (p.lower() for p in pf.positions):
                pf.duplicate_campaigns.append(f"{email} — {tgt.position.title} (campaign #{tgt.campaign_id}, {tgt.status})")
    if pf.duplicate_campaigns and not data.allow_duplicates:
        pf.errors.append(
            "You already have outreach for: " + "; ".join(pf.duplicate_campaigns[:6]) + ". Tick 'Create anyway' if this is intentional."
        )
    return pf


# ---------------------------------------------------------------- resume-derived highlights (verbatim, never invented)


def project_highlight(resume: Resume | None, skills: list[str]) -> str:
    if resume is None:
        return ""
    lines = [p.value.strip(" •-–*") for p in resume.parsed if p.category == "project"]
    lines = [ln for ln in lines if 8 <= len(ln) <= 140 and len(ln.split()) >= 2 and not HEADING_ONLY.match(ln)]
    if not lines:
        return ""
    wanted = {s.lower() for s in skills}

    def score(line: str) -> int:
        return sum(1 for s in extract_skills(line) if s.lower() in wanted)

    best = max(lines, key=lambda ln: (score(ln), -lines.index(ln)))
    return best if score(best) > 0 or not wanted else lines[0]


def internship_highlight(resume: Resume | None) -> str:
    if resume is None:
        return ""
    for raw in (resume.extracted_text or "").splitlines():
        line = nz.collapse_ws(raw.strip(" •-–*\t"))
        if (
            INTERN_LINE.search(line)
            and 10 <= len(line) <= 140
            and not HEADING_ONLY.match(line)
            and not line.lower().startswith(("seeking", "looking for", "objective"))
        ):
            return line
    return ""


def resume_top_skills(resume: Resume | None) -> list[str]:
    if resume is None:
        return []
    counts = count_skills(resume.extracted_text or "") or {s: 1 for s in resume_skills(resume)}
    return [s for s, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))][:4]


def opening_source_sentence(job: JobPosting | None, company: Company | None) -> str:
    if job is None:
        return ""
    if company is not None and job.company_id == company.id:
        return "I found this opening on your careers page."
    if job.source_name:
        return f"I came across this opening on {job.source_name}."
    return ""


def outreach_values(db: Session, position: CampaignPosition, campaign: OutreachCampaign) -> dict[str, str]:
    resume = db.get(Resume, position.resume_id) if position.resume_id else None
    job = position.job
    skills = list(job.skills or []) if job is not None and job.skills else extract_skills(position.title)
    project = project_highlight(resume, skills or resume_top_skills(resume))
    internship = internship_highlight(resume)
    return {
        "project_highlight": project,
        "internship_highlight": internship,
        "highlights_heading": "Relevant experience from my resume:" if (project or internship) else "",
        "opening_source_sentence": opening_source_sentence(job, campaign.company),
        "custom_note": campaign.custom_note,
    }


def _key_skills_override(db: Session, position: CampaignPosition, app: Application) -> dict[str, str]:
    return key_skills_for(db, position.resume_id, app)


def key_skills_for(db: Session, resume_id: int | None, app: Application) -> dict[str, str]:
    """``{key_skills}``: skills shared by the opening and you; else the top skills of the selected resume."""
    from app.services.skills import human_join
    from app.services.templating_engine import relevant_skills

    resume = db.get(Resume, resume_id) if resume_id else None
    profile = get_profile(db)
    job_skills = list(app.job.skills or []) if app.job is not None else extract_skills(app.job_title)
    rel = relevant_skills(job_skills, list(profile.skills or []) + (resume_skills(resume) if resume else []))
    return {"key_skills": human_join(rel) if rel else human_join(resume_top_skills(resume))}


# ---------------------------------------------------------------- templates


def outreach_templates(db: Session, initial_template_id: int | None = None) -> tuple[EmailTemplate, EmailTemplate, EmailTemplate]:
    ensure_default_templates(db)
    initial = db.get(EmailTemplate, initial_template_id) if initial_template_id else None
    if initial is None or initial.kind in ("followup", "outreach_followup"):
        initial = db.scalar(select(EmailTemplate).where(EmailTemplate.name == "HR outreach — position"))
    follow = db.scalar(select(EmailTemplate).where(EmailTemplate.name == "HR outreach — follow-up"))
    final = db.scalar(select(EmailTemplate).where(EmailTemplate.name == "HR outreach — final follow-up")) or follow
    if initial is None or follow is None or final is None:
        raise OutreachError("Outreach templates are missing; open Email Studio once to restore the defaults.")
    return initial, follow, final


# ---------------------------------------------------------------- building a campaign


def build_campaign(db: Session, data: OutreachInput, actor: str = "owner") -> tuple[OutreachCampaign | None, Preflight]:
    pf = preflight(db, data)
    if not pf.ok:
        return None, pf
    company = find_or_create_company(db, pf.company_name, pf.domain or None)
    if data.additional_info.strip():
        info = data.additional_info.strip()[:5000]
        if info not in company.additional_info:
            company.additional_info = (company.additional_info + "\n\n" + info).strip()
    if company.status == "Researching" and company.research_status in ("not_started",):
        company.status = "Suitable"
    contacts = [_contact_for(db, email, company, data, actor) for email in pf.emails.valid]
    sched = data.schedule
    campaign = OutreachCampaign(
        name=f"{company.name} — {len(pf.positions)} position{'s' if len(pf.positions) != 1 else ''}",
        company_id=company.id,
        status="draft",
        schedule_kind=sched.schedule_kind,
        interval_days=sched.interval_days,
        start_at=sched.start_at(),
        max_attempts=sched.attempts(),
        max_per_day=sched.max_per_day,
        custom_note=data.custom_note.strip()[:2000],
    )
    db.add(campaign)
    db.flush()
    profile = get_profile(db)
    resumes = all_resumes(db)
    jobs = company_jobs(db, company, include_closed=False)
    chosen_jobs = {j.id: j for j in db.scalars(select(JobPosting).where(JobPosting.id.in_(data.job_ids or [0]))).all()}
    for order, title in enumerate(pf.positions):
        job = next((j for j in chosen_jobs.values() if j.title.lower() == title.lower()), None) or find_job_for_title(jobs, title)
        m = match_job(profile, resumes, title, job)
        rec = m.resume
        position = CampaignPosition(
            campaign_id=campaign.id,
            title=title,
            sort_order=order,
            job_id=job.id if job is not None else None,
            resume_id=rec.get("recommended_id"),
            resume_choice_required=bool(rec.get("requires_choice")) and not (auto_approve_resumes(profile) and rec.get("recommended_id")),
            resume_recommendation=rec,
            match=m.as_dict(),
        )
        db.add(position)
        db.flush()
        for contact in contacts:
            _create_target(db, campaign, position, contact, company, data.template_id)
    audit(db, "outreach.campaign_created", "campaign", campaign.id, actor=actor, positions=len(pf.positions), recipients=len(contacts))
    db.commit()
    return campaign, pf


def _contact_for(db: Session, email: str, company: Company, data: OutreachInput, actor: str) -> Contact:
    note = data.provenance_note.strip()[:250]
    url = data.provenance_url.strip()[:1500] if nz.is_http_url(data.provenance_url.strip()) else ""
    contact = db.scalar(select(Contact).where(Contact.email == email))
    if contact is None:
        contact = Contact(
            email=email,
            name=data.recipient_name.strip()[:200] if len(data.emails_text.split()) <= 1 else "",
            company=company.name,
            company_id=company.id,
            source_type="owner_provided",
            source_url=url,
            verified=True,
            verified_note=f"Provided by you: {note or url}"[:300],
        )
        db.add(contact)
        db.flush()
        audit(db, "contact.added_for_outreach", "contact", contact.id, actor=actor)
    else:
        if contact.company_id is None:
            contact.company_id = company.id
        if not contact.company:
            contact.company = company.name
        if not contact.verified:
            contact.verified = True
            contact.verified_note = f"Provided by you: {note or url}"[:300]
            if url and not contact.source_url:
                contact.source_url = url
            audit(db, "contact.verified", "contact", contact.id, actor=actor, source="outreach form")
    return contact


def _create_target(
    db: Session, campaign: OutreachCampaign, position: CampaignPosition, contact: Contact, company: Company, template_id: int | None
) -> CampaignTarget:
    app = Application(
        company=company.name,
        job_title=position.title,
        job_id=position.job_id,
        contact_id=contact.id,
        company_id=company.id,
        resume_id=position.resume_id,
    )
    db.add(app)
    db.flush()
    add_event(db, app, "created", f"HR outreach campaign #{campaign.id}: {position.title} → {contact.email}")
    target = CampaignTarget(campaign_id=campaign.id, position_id=position.id, contact_id=contact.id, application_id=app.id)
    db.add(target)
    db.flush()
    generate_target_drafts(db, target, template_id)
    return target


def generate_target_drafts(db: Session, target: CampaignTarget, template_id: int | None = None) -> list[EmailDraft]:
    """Create the initial draft and the follow-up drafts the campaign allows (missing sequences only)."""
    campaign, position, app = target.campaign, target.position, target.application
    if app is None:
        raise OutreachError("This target has no application record.")
    initial_t, follow_t, final_t = outreach_templates(db, template_id)
    existing = {d.sequence: d for d in target.drafts if d.status != "cancelled"}
    created: list[EmailDraft] = []
    extra = outreach_values(db, position, campaign) | _key_skills_override(db, position, app)
    initial = existing.get(1)
    if initial is None:
        initial = create_draft(
            db,
            app,
            target.contact,
            initial_t,
            "initial",
            resume_id=position.resume_id,
            resume_choice_required=position.resume_choice_required,
            extra_values=extra,
            campaign_target_id=target.id,
            sequence=1,
        )
        created.append(initial)
    for seq in range(2, campaign.max_attempts + 1):
        if seq in existing:
            continue
        template = final_t if seq == campaign.max_attempts and campaign.max_attempts > 2 else follow_t
        created.append(
            create_draft(
                db,
                app,
                target.contact,
                template,
                "followup",
                extra_values=extra,
                original_subject=initial.subject,
                campaign_target_id=target.id,
                sequence=seq,
            )
        )
    for d in target.drafts:
        if d.sequence > campaign.max_attempts and d.status in ("draft", "failed"):
            d.status = "cancelled"
    db.flush()
    return created


def regenerate_draft(db: Session, draft: EmailDraft) -> EmailDraft:
    """Re-render an unsent campaign draft from current data (selected resume, profile, template). Keeps history."""
    from app.models import EmailDraftRevision

    if draft.status not in ("draft", "failed"):
        raise DraftError(f"A '{draft.status}' email cannot be regenerated.")
    target = draft.campaign_target
    if target is None or draft.template is None:
        raise DraftError("Only campaign drafts created from a template can be regenerated.")
    position = target.position
    extra = outreach_values(db, position, target.campaign) | _key_skills_override(db, position, draft.application)
    initial = next((d for d in target.drafts if d.sequence == 1), None)
    rendered = render_draft_content(
        db,
        draft.application,
        draft.contact,
        draft.template,
        draft.kind,
        resume_id=position.resume_id,
        resume_choice_required=position.resume_choice_required,
        extra_values=extra,
        original_subject=initial.subject if initial is not None and draft.kind == "followup" else None,
    )
    draft.subject = rendered.subject
    draft.body_text = rendered.body
    draft.render_warnings = rendered.warnings
    if draft.kind == "initial":
        draft.resume_id = rendered.resume_id
        draft.attach_resume = rendered.resume_id is not None
        draft.resume_choice_required = rendered.requires_choice
        draft.resume_recommendation = rendered.recommendation
    db.add(
        EmailDraftRevision(
            draft_id=draft.id, subject=draft.subject, body_text=draft.body_text, resume_id=draft.resume_id, reason="regenerated"
        )
    )
    if draft.approved_content_hash:
        from app.services.campaigns import on_draft_changed
        from app.services.drafts import content_hash

        if draft.approved_content_hash != content_hash(draft):
            draft.approved_content_hash = ""
            on_draft_changed(db, draft)
    return draft


def set_position_resume(db: Session, position: CampaignPosition, resume_id: int | None) -> None:
    """Manual resume choice for a position: applied to every unsent initial email for it, then those are re-rendered."""
    if resume_id is not None and db.get(Resume, resume_id) is None:
        raise DraftError("That resume no longer exists.")
    position.resume_id = resume_id
    position.resume_choice_required = False
    targets = db.scalars(select(CampaignTarget).where(CampaignTarget.position_id == position.id)).all()
    for t in targets:
        if t.application is not None:
            t.application.resume_id = resume_id
        for d in t.drafts:
            if d.status in ("draft", "failed") and d.template is not None:
                regenerate_draft(db, d)
                if d.kind == "initial":
                    d.resume_choice_required = False
                    d.attach_resume = resume_id is not None
                    d.resume_id = resume_id


def contact_history(db: Session, email: str) -> tuple[Contact | None, list[EmailDraft], list[CampaignTarget]]:
    email = eu.normalize_email(email)
    contact = db.scalar(select(Contact).where(Contact.email == email)) if eu.is_valid_email_syntax(email) else None
    if contact is None:
        return None, [], []
    drafts = list(
        db.scalars(select(EmailDraft).where(EmailDraft.contact_id == contact.id).order_by(EmailDraft.created_at.desc()).limit(20)).all()
    )
    targets = list(
        db.scalars(select(CampaignTarget).where(CampaignTarget.contact_id == contact.id).order_by(CampaignTarget.id.desc()).limit(20)).all()
    )
    return contact, drafts, targets


def recently_contacted(db: Session, limit: int = 12) -> list[tuple[Contact, datetime | None, int]]:
    """Contacts you have emailed (or drafted to) most recently, with last sent time and email count."""
    rows = db.scalars(
        select(EmailDraft).where(EmailDraft.status.in_(("sent", "gmail_draft", "draft"))).order_by(EmailDraft.updated_at.desc()).limit(300)
    ).all()
    seen: dict[int, tuple[Contact, datetime | None, int]] = {}
    for d in rows:
        c, last, n = seen.get(d.contact_id, (d.contact, None, 0))
        sent = d.sent_at if d.status == "sent" else None
        seen[d.contact_id] = (c, max(filter(None, [last, sent]), default=None), n + (1 if d.status == "sent" else 0))
    return list(seen.values())[:limit]


def default_start(now: datetime | None = None) -> tuple[str, str]:
    """Follows the current time: the first 5-minute mark that is at least 5 minutes from now (never in the past)."""
    from datetime import UTC
    from datetime import datetime as _dt

    from app.services.common import tz

    base = now or utcnow()
    seconds = int(base.replace(tzinfo=UTC).timestamp())
    slot = ((seconds + 300 + 299) // 300) * 300  # time zone offsets are multiples of 5 minutes, so UTC marks are local marks too
    local = _dt.fromtimestamp(slot, tz())
    return local.date().isoformat(), f"{local.hour:02d}:{local.minute:02d}"
