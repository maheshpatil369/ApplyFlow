"""HR Outreach / Direct Email Campaign: company + HR email(s) + position(s) -> reviewed, personalised campaign."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import client_ip, csrf_protect, flash, form_bool, form_int, redirect, render, require_user
from app.models import Company, EmailTemplate, JobPosting, OutreachCampaign
from app.security import rate_limiter
from app.services.company_research import ResearchError, company_jobs, find_or_create_company, normalize_domain, research_company
from app.services.drafts import ensure_default_templates
from app.services.outreach import OutreachInput, ScheduleInput, build_campaign, contact_history, default_start, recently_contacted

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


def _form_ctx(
    db: Session, values: dict, errors: list[str] | None = None, warnings: list[str] | None = None, duplicates: list[str] | None = None
) -> dict:
    ensure_default_templates(db)
    templates = db.scalars(
        select(EmailTemplate)
        .where(EmailTemplate.kind.not_in(("followup", "outreach_followup", "quick")))
        .order_by(EmailTemplate.kind.desc(), EmailTemplate.name)
    ).all()
    company = db.get(Company, int(values["company_id"])) if str(values.get("company_id", "")).isdigit() else None
    jobs = company_jobs(db, company) if company is not None else []
    return {
        "v": values,
        "errors": errors or [],
        "warnings": warnings or [],
        "duplicates": duplicates or [],
        "templates": templates,
        "company": company,
        "company_jobs": jobs,
        "recent": recently_contacted(db),
        "drafts_waiting": db.scalars(
            select(OutreachCampaign).where(OutreachCampaign.status == "draft").order_by(OutreachCampaign.created_at.desc()).limit(8)
        ).all(),
        "nav": "outreach",
    }


@router.get("/outreach")
def outreach_form(
    request: Request, company_id: int | None = None, job_id: list[int] | None = None, db: Session = Depends(get_db)
) -> Response:
    day, time = default_start()
    values: dict = {
        "positions": [""],
        "schedule_kind": "interval",
        "interval_days": 2,
        "max_attempts": 3,
        "max_per_day": 3,
        "start_date": day,
        "start_time": time,
        "job_ids": job_id or [],
    }
    if company_id:
        company = db.get(Company, company_id)
        if company is not None:
            values.update(company_id=company.id, company_name=company.name, domain=company.domain or "")
    if job_id:
        titles = [j.title for j in db.scalars(select(JobPosting).where(JobPosting.id.in_(job_id))).all()]
        values["positions"] = titles or [""]
    return render(request, db, "outreach/form.html", _form_ctx(db, values))


@router.get("/outreach/contact-lookup")
def contact_lookup(request: Request, emails: str = "", db: Session = Depends(get_db)) -> Response:
    """HTMX: show previous communication with each address typed into the recipients box."""
    from app.services.outreach import parse_emails

    rows = []
    for e in parse_emails(emails[:3000]).valid[:10]:
        rows.append((e, *contact_history(db, e)))
    return render(request, db, "outreach/_history.html", {"rows": rows})


@router.post("/outreach")
async def outreach_create(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    positions = [str(p) for p in form.getlist("positions")]
    job_ids = [int(str(x)) for x in form.getlist("job_ids") if str(x).isdigit()]
    sched = ScheduleInput(
        schedule_kind=str(form.get("schedule_kind", "interval")),
        interval_days=form_int(form, "interval_days", 2) or 2,
        start_date=str(form.get("start_date", "")).strip(),
        start_time=str(form.get("start_time", "")).strip(),
        max_attempts=form_int(form, "max_attempts", 3) or 3,
        max_per_day=form_int(form, "max_per_day", 3) or 3,
    )
    data = OutreachInput(
        company_name=str(form.get("company_name", "")),
        domain=str(form.get("domain", "")),
        emails_text=str(form.get("emails", "")),
        positions=positions,
        job_ids=job_ids,
        recipient_name=str(form.get("recipient_name", "")),
        provenance_note=str(form.get("provenance_note", "")),
        provenance_url=str(form.get("provenance_url", "")),
        provenance_confirmed=form_bool(form, "provenance_confirmed"),
        additional_info=str(form.get("additional_info", "")),
        custom_note=str(form.get("custom_note", "")),
        template_id=form_int(form, "template_id"),
        schedule=sched,
        allow_duplicates=form_bool(form, "allow_duplicates"),
    )
    values: dict[str, Any] = {k: form.get(k, "") for k in form}
    values.update(positions=positions or [""], job_ids=job_ids, provenance_confirmed=data.provenance_confirmed)

    # Optional: research the company first, so positions can be linked to its published openings.
    if form_bool(form, "research_first") and data.domain.strip():
        if not rate_limiter.hit(f"research:{client_ip(request)}", 12, 600):
            flash(request, "Research skipped: too many research runs in a short time.", "warning")
        else:
            try:
                company = find_or_create_company(db, data.company_name.strip(), normalize_domain(data.domain))
                db.commit()
                if company.research_status in ("not_started", "failed"):
                    research_company(db, company, follow_board=True, actor=request.state.user.username)
            except ResearchError as exc:
                db.rollback()
                flash(request, f"Company research skipped: {exc}", "warning")

    campaign, pf = build_campaign(db, data, actor=request.state.user.username)
    if campaign is None:
        db.rollback()
        return render(
            request, db, "outreach/form.html", _form_ctx(db, values, pf.errors, pf.warnings, pf.duplicate_campaigns), status_code=422
        )
    for w in pf.warnings:
        flash(request, w, "warning")
    flash(
        request,
        f"Created {len(campaign.targets)} personalised email thread(s) for {len(campaign.positions)} position(s). "
        "Review each email and attachment below, then approve.",
        "success",
    )
    return redirect(f"/campaigns/{campaign.id}")
