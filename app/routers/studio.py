"""Email Studio: templates, drafts, preview, and explicit approval."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import client_ip, csrf_protect, flash, form_bool, form_int, redirect, render, require_user
from app.models import TEMPLATE_KINDS, EmailDraft, EmailTemplate
from app.services import drafts as ds
from app.services.common import add_event, get_profile
from app.services.email_utils import lint_email, text_to_html
from app.services.resumes import all_resumes
from app.services.templating_engine import KNOWN_VARIABLES, build_values
from app.services.templating_engine import render as render_template_text

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/studio")
def studio(request: Request, db: Session = Depends(get_db)) -> Response:
    ds.ensure_default_templates(db)
    db.commit()
    templates = db.scalars(select(EmailTemplate).order_by(EmailTemplate.kind, EmailTemplate.name)).all()
    drafts = db.scalars(select(EmailDraft).order_by(EmailDraft.updated_at.desc()).limit(100)).all()
    return render(request, db, "studio/index.html", {"templates": templates, "drafts": drafts, "nav": "studio"})


@router.get("/studio/templates/new")
def template_new(request: Request, db: Session = Depends(get_db)) -> Response:
    blank = EmailTemplate(name="", kind="application", subject="", body="")
    return render(request, db, "studio/template.html", {"t": blank, "kinds": TEMPLATE_KINDS, "variables": KNOWN_VARIABLES, "nav": "studio"})


@router.get("/studio/templates/{tid}")
def template_edit(tid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    t = db.get(EmailTemplate, tid)
    if t is None:
        raise HTTPException(404, "Template not found")
    return render(request, db, "studio/template.html", {"t": t, "kinds": TEMPLATE_KINDS, "variables": KNOWN_VARIABLES, "nav": "studio"})


@router.post("/studio/templates/save")
async def template_save(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    tid = form_int(form, "id")
    t = db.get(EmailTemplate, tid) if tid else EmailTemplate(is_default=False)
    if t is None:
        raise HTTPException(404, "Template not found")
    name = str(form.get("name", "")).strip()[:120]
    kind = str(form.get("kind", "application"))
    subject = str(form.get("subject", "")).strip()[:300]
    body = str(form.get("body", "")).replace("\r\n", "\n").strip()
    if not name or not subject or not body or kind not in TEMPLATE_KINDS or "\n" in subject:
        flash(request, "Name, a single-line subject, body and a valid kind are required.", "error")
        return redirect(f"/studio/templates/{tid}" if tid else "/studio/templates/new")
    clash = db.scalar(select(EmailTemplate.id).where(EmailTemplate.name == name, EmailTemplate.id != (tid or 0)))
    if clash:
        flash(request, "A template with that name already exists.", "error")
        return redirect(f"/studio/templates/{tid}" if tid else "/studio/templates/new")
    t.name, t.kind, t.subject, t.body = name, kind, subject, body
    db.add(t)
    db.commit()
    flash(request, "Template saved.", "success")
    return redirect(f"/studio/templates/{t.id}")


@router.post("/studio/templates/{tid}/delete")
def template_delete(tid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    t = db.get(EmailTemplate, tid)
    if t is not None:
        db.delete(t)
        db.commit()
    flash(request, "Template deleted.", "success")
    return redirect("/studio")


@router.post("/studio/templates/preview")
async def template_preview(request: Request, db: Session = Depends(get_db)) -> Response:
    """Render a template against your real profile and a sample job (no data is invented)."""
    form = await request.form()
    profile = get_profile(db)
    values = build_values(
        profile=profile,
        company=str(form.get("sample_company", "")).strip(),
        job_title=str(form.get("sample_title", "")).strip(),
        contact_name=str(form.get("sample_contact", "")).strip(),
        job_skills=[s.strip() for s in str(form.get("sample_skills", "")).split(",") if s.strip()],
    )
    res = render_template_text(str(form.get("subject", "")), str(form.get("body", "")), values)
    lint = lint_email(res.subject, res.body, "followup" if form.get("kind") == "followup" else "initial")
    return render(request, db, "studio/_preview.html", {"res": res, "lint": lint})


# ---------------------------------------------------------------- drafts


def _draft(db: Session, did: int) -> EmailDraft:
    d = db.get(EmailDraft, did)
    if d is None:
        raise HTTPException(404, "Draft not found")
    return d


@router.get("/drafts/{did}")
def draft_view(did: int, request: Request, db: Session = Depends(get_db)) -> Response:
    d = _draft(db, did)
    profile = get_profile(db)
    chk = ds.check_draft(db, d, profile)
    return render(
        request,
        db,
        "studio/draft.html",
        {
            "d": d,
            "chk": chk,
            "hash": ds.content_hash(d),
            "resumes": all_resumes(db),
            "html_preview": text_to_html(d.body_text),
            "word_count": lint_email(d.subject, d.body_text, d.kind).word_count,
            "rec": d.resume_recommendation or {},
            "nav": "queue",
        },
    )


@router.post("/drafts/{did}")
async def draft_save(did: int, request: Request, db: Session = Depends(get_db)) -> Response:
    d = _draft(db, did)
    form = await request.form()
    choice = str(form.get("resume_choice", ""))
    attach = choice not in ("", "none")
    resume_id = int(choice) if choice.isdigit() else None
    try:
        ds.update_draft(db, d, str(form.get("subject", "")), str(form.get("body_text", "")), resume_id, attach)
    except ds.DraftError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/drafts/{d.id}")
    db.commit()
    flash(request, "Draft saved. Review the final preview below before approving.", "success")
    return redirect(f"/drafts/{d.id}#preview")


@router.post("/drafts/{did}/send")
async def draft_send(did: int, request: Request, db: Session = Depends(get_db)) -> Response:
    d = _draft(db, did)
    form = await request.form()
    if not form_bool(form, "confirm_reviewed"):
        flash(request, "Tick the confirmation box to approve this specific email.", "error")
        return redirect(f"/drafts/{d.id}#preview")
    try:
        outcome = ds.send_draft(
            db,
            d.id,
            str(form.get("content_hash", "")),
            ds.default_gmail_factory,
            actor=request.state.user.username,
            ip=client_ip(request),
            confirmed_not_sent=form_bool(form, "confirmed_not_sent"),
        )
    except ds.DraftError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/drafts/{d.id}")
    flash(request, outcome.message, "success")
    return redirect(f"/applications/{d.application_id}")


@router.post("/drafts/{did}/cancel")
def draft_cancel(did: int, request: Request, db: Session = Depends(get_db)) -> Response:
    d = _draft(db, did)
    if d.status in ("draft", "failed"):
        d.status = "cancelled"
        add_event(db, d.application, "draft_cancelled", f"Draft #{d.id} cancelled")
        from app.models import FollowUp

        fu = db.scalar(select(FollowUp).where(FollowUp.draft_id == d.id))
        if fu is not None:
            fu.status = "due"
            fu.draft_id = None
        db.commit()
        flash(request, "Draft cancelled.", "success")
    else:
        flash(request, f"A '{d.status}' draft cannot be cancelled.", "warning")
    return redirect(f"/campaigns/{d.campaign_target.campaign_id}" if d.campaign_target is not None else "/queue")
