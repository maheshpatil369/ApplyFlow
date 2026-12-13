"""Message Studio: write LinkedIn messages, referral requests and HR emails; keep history and templates.

Nothing here sends anything. The user copies the text and sends it personally on LinkedIn or by email
(Email Studio handles Gmail, with its own approval step).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.deps import csrf_protect, flash, form_int, redirect, render, require_user
from app.models import MESSAGE_KINDS, MESSAGE_STYLES, Contact, JobPosting, OutreachMessage, Resume
from app.services.common import get_profile
from app.services.messages import CONNECTION_LIMIT, KIND_LABELS, STYLE_LABELS, gather_facts, generate

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])

# What "I sent it" means for the contact's CRM status.
SENT_STATUS = {"connection": "Connection Requested", "followup": "Message Sent"}
NO_DOWNGRADE = {"Connected", "Replied", "Referral Received", "Do Not Contact"}


def _best_resume(db: Session, job: JobPosting | None) -> Resume | None:
    """The resume that best fits the job (same transparent scoring as the Resume Library), else the newest."""
    from app.services.resumes import all_resumes, recommend_resume

    resumes = [r for r in all_resumes(db) if r.is_active]
    if not resumes:
        return None
    if job is not None:
        rec = recommend_resume(resumes, job.title, list(job.skills or []), job.description or "")
        if rec.recommended_id:
            return db.get(Resume, rec.recommended_id)
    return max(resumes, key=lambda r: r.updated_at)


@router.get("/messages")
def studio(
    request: Request,
    kind: str = "referral",
    style: str = "professional",
    contact_id: int | None = None,
    job_id: int | None = None,
    resume_id: int | None = None,
    template_id: int | None = None,
    message_id: int | None = None,
    company: str = "",
    job_title: str = "",
    recipient: str = "",
    recipient_title: str = "",
    variant: int = 0,
    db: Session = Depends(get_db),
) -> Response:
    kind = kind if kind in MESSAGE_KINDS else "referral"
    style = style if style in MESSAGE_STYLES else "professional"
    profile = get_profile(db)
    contact = db.get(Contact, contact_id) if contact_id else None
    job = db.get(JobPosting, job_id) if job_id else None
    resume = db.get(Resume, resume_id) if resume_id else _best_resume(db, job)
    facts = gather_facts(
        db,
        profile,
        job,
        contact,
        resume,
        company=company[:200],
        job_title=job_title[:300],
        recipient=recipient[:200],
        recipient_title=recipient_title[:200],
    )
    generated = generate(kind, style, facts, max(0, min(variant, 1000)))
    subject, body, source = generated.subject, generated.body, "generated"
    loaded = db.get(OutreachMessage, template_id or message_id) if (template_id or message_id) else None
    if loaded is not None:
        subject, body, kind, source = loaded.subject, loaded.body, loaded.kind, ("template" if loaded.is_template else "history")
    history = db.scalars(
        select(OutreachMessage).where(OutreachMessage.is_template.is_(False)).order_by(OutreachMessage.created_at.desc()).limit(30)
    ).all()
    templates = db.scalars(
        select(OutreachMessage).where(OutreachMessage.is_template.is_(True)).order_by(OutreachMessage.template_name)
    ).all()
    contacts = db.scalars(select(Contact).where(Contact.do_not_contact.is_(False)).order_by(Contact.updated_at.desc()).limit(200)).all()
    jobs = db.scalars(
        select(JobPosting)
        .where(JobPosting.status.not_in(("Expired", "Duplicate", "Not Relevant")))
        .order_by(JobPosting.first_seen_at.desc())
        .limit(200)
    ).all()
    resumes = db.scalars(select(Resume).where(Resume.is_active.is_(True)).order_by(Resume.label)).all()
    return render(
        request,
        db,
        "messages/studio.html",
        {
            "kind": kind,
            "style": style,
            "kinds": KIND_LABELS,
            "styles": STYLE_LABELS,
            "contact": contact,
            "job": job,
            "resume": resume,
            "facts": facts,
            "subject": subject,
            "body": body,
            "source": source,
            "limit": CONNECTION_LIMIT if kind == "connection" else None,
            "missing": generated.missing,
            "variant": variant,
            "history": history,
            "templates": templates,
            "contacts": contacts,
            "jobs": jobs,
            "resumes": resumes,
            "q": {"company": company, "job_title": job_title, "recipient": recipient, "recipient_title": recipient_title},
            "nav": "messages",
        },
    )


@router.post("/messages")
async def save_message(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    kind = str(form.get("kind", ""))
    if kind not in MESSAGE_KINDS:
        raise HTTPException(400, "Unknown message type")
    body = str(form.get("body", "")).replace("\r\n", "\n").strip()[:10000]
    if not body:
        flash(request, "The message is empty.", "error")
        return redirect("/messages")
    action = str(form.get("action", "save"))
    contact = db.get(Contact, form_int(form, "contact_id") or 0)
    job = db.get(JobPosting, form_int(form, "job_id") or 0)
    msg = OutreachMessage(
        kind=kind,
        style=str(form.get("style", "professional"))[:20],
        subject=str(form.get("subject", "")).strip()[:300],
        body=body,
        contact_id=contact.id if contact else None,
        job_id=job.id if job else None,
        company=(job.company if job else "") or (contact.company if contact else "") or str(form.get("company", "")).strip()[:200],
        recipient_name=(contact.name if contact else "") or str(form.get("recipient", "")).strip()[:200],
    )
    if action == "template":
        name = str(form.get("template_name", "")).strip()[:120]
        if not name:
            flash(request, "Give the template a name.", "error")
            return redirect(f"/messages?kind={kind}")
        msg.is_template, msg.template_name, msg.contact_id, msg.job_id = True, name, None, None
        db.add(msg)
        db.commit()
        flash(
            request,
            f"Saved template '{name}'. Placeholders are not filled in automatically; edit names and roles before sending.",
            "success",
        )
        return redirect(f"/messages?kind={kind}&template_id={msg.id}")
    if action == "sent":
        msg.sent_marked_at = utcnow()
        if contact is not None:
            contact.last_contacted_at = msg.sent_marked_at
            new_status = SENT_STATUS.get(kind, "Message Sent")
            if contact.relationship_status not in NO_DOWNGRADE:
                contact.relationship_status = new_status
    db.add(msg)
    db.commit()
    flash(request, "Saved to history and marked as sent by you." if action == "sent" else "Saved to message history.", "success")
    back = f"/messages?kind={kind}&message_id={msg.id}"
    if contact:
        back += f"&contact_id={contact.id}"
    if job:
        back += f"&job_id={job.id}"
    return redirect(back)


@router.post("/messages/{mid}/delete")
def delete_message(mid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    msg = db.get(OutreachMessage, mid)
    if msg is None:
        raise HTTPException(404, "Message not found")
    db.delete(msg)
    db.commit()
    flash(request, "Template deleted." if msg.is_template else "Message removed from history.", "success")
    return redirect("/messages")
