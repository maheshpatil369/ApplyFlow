"""Overview dashboard, onboarding wizard, and analytics page."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.deps import csrf_protect, flash, form_bool, form_int, redirect, render, require_user
from app.models import (
    EXPERIENCE_LEVELS,
    WORK_MODES,
    Application,
    ApplicationEvent,
    Company,
    EmailDraft,
    JobPosting,
    JobSource,
    Resume,
)
from app.services.analytics import dashboard, summary, tracker
from app.services.common import get_gmail_state, get_profile, local_day_bounds_utc, local_today, split_list
from app.services.discovery import leads_today, rescore_all
from app.services.drafts import live_sent_today
from app.services.skills import ROLE_PATTERNS, canonical_skill

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/")
def overview(request: Request, db: Session = Depends(get_db)) -> Response:
    profile = get_profile(db)

    def count(stmt):  # type: ignore[no-untyped-def]
        return int(db.scalar(stmt) or 0)

    start, end = local_day_bounds_utc(local_today())
    cards = {
        "new_today": leads_today(db),
        "saved": count(select(func.count(JobPosting.id)).where(JobPosting.status == "Saved")),
        "applied": count(select(func.count(Application.id)).where(Application.portal_applied_at.is_not(None))),
        "emails_sent": count(select(func.count(EmailDraft.id)).where(EmailDraft.status == "sent")),
        "sent_today": live_sent_today(db),
        "replies": count(select(func.count(Application.id)).where(Application.replied_at.is_not(None))),
        "followups_due": count(select(func.count(Application.id)).where(Application.followup_status == "due")),
        "awaiting_review": count(select(func.count(EmailDraft.id)).where(EmailDraft.status.in_(("draft", "failed", "unknown")))),
    }
    from app.models import Contact, Interview, OutreachMessage
    from app.services.common import local_today as _today

    total_apps = count(select(func.count(Application.id)).where(Application.stage.not_in(("Interested", "Saved", "Preparing Application"))))
    positive = count(select(func.count(Application.id)).where(Application.stage.in_(("Interview", "Offer", "Selected"))))
    career = {
        "matching": count(
            select(func.count(JobPosting.id)).where(JobPosting.relevance_score >= 60, JobPosting.status.in_(("New", "Reviewed", "Saved")))
        ),
        "interviews": count(select(func.count(Interview.id)).where(Interview.status == "scheduled", Interview.scheduled_at >= utcnow())),
        "referrals_requested": count(
            select(func.count(func.distinct(OutreachMessage.contact_id))).where(
                OutreachMessage.kind.in_(("referral", "alumni")),
                OutreachMessage.sent_marked_at.is_not(None),
                OutreachMessage.contact_id.is_not(None),
            )
        ),
        "referral_responses": count(
            select(func.count(Contact.id)).where(Contact.relationship_status.in_(("Replied", "Referral Received")))
        ),
        "referrals_received": count(select(func.count(Contact.id)).where(Contact.relationship_status == "Referral Received")),
        "success_rate": round(100 * positive / total_apps) if total_apps else None,
        "submitted": total_apps,
        "overdue_followups": count(
            select(func.count(Application.id)).where(
                Application.next_followup_on < _today(), Application.followup_status.in_(("none", "due")), Application.closed_at.is_(None)
            )
        ),
    }
    sources = db.scalars(select(JobSource).where(JobSource.adapter_type != "manual")).all()
    active_sources = [s for s in sources if s.enabled and not s.paused]
    failing = [s for s in sources if s.last_error]
    checklist = [
        ("Complete your profile", bool(profile.full_name and profile.skills), "/onboarding"),
        ("Add at least one job source", bool(active_sources), "/sources"),
        ("Upload a resume", bool(db.scalar(select(Resume.id).limit(1))), "/resumes"),
        ("Connect Gmail", bool(get_gmail_state(db).refresh_token_enc), "/settings#gmail"),
        ("Research a company or start HR outreach", bool(db.scalar(select(Company.id).limit(1))), "/outreach"),
    ]
    top_jobs = db.scalars(
        select(JobPosting)
        .where(JobPosting.status == "New")
        .order_by(JobPosting.relevance_score.desc(), JobPosting.first_seen_at.desc())
        .limit(6)
    ).all()
    recent = db.scalars(select(ApplicationEvent).order_by(ApplicationEvent.at.desc()).limit(8)).all()
    today_runs_new = cards["new_today"]
    return render(
        request,
        db,
        "overview.html",
        {
            "cards": cards,
            "career": career,
            "checklist": checklist,
            "active_sources": active_sources,
            "failing": failing,
            "top_jobs": top_jobs,
            "recent": recent,
            "below_target": today_runs_new < profile.daily_lead_target_min,
            "today_start": start,
            "today_end": end,
            "dash": dashboard(db),
            "track": tracker(db),
            "nav": "overview",
        },
    )


@router.get("/analytics")
def analytics_page(request: Request, db: Session = Depends(get_db)) -> Response:
    return render(request, db, "analytics.html", {"a": summary(db), "nav": "analytics"})


# ---------------------------------------------------------------- onboarding

STEPS = ["About you", "Roles & experience", "Locations & work mode", "Skills & keywords"]


@router.get("/onboarding")
def onboarding(request: Request, step: int = 1, db: Session = Depends(get_db)) -> Response:
    step = min(max(step, 1), len(STEPS))
    return render(
        request,
        db,
        "onboarding.html",
        {
            "step": step,
            "steps": STEPS,
            "all_roles": list(ROLE_PATTERNS),
            "levels": EXPERIENCE_LEVELS,
            "modes": WORK_MODES,
            "nav": "settings",
        },
    )


def apply_profile_form(profile, form, section: str) -> list[str]:  # type: ignore[no-untyped-def]
    """Shared by onboarding and settings. Returns validation errors."""
    errors: list[str] = []
    if section == "about":
        profile.full_name = str(form.get("full_name", "")).strip()[:200]
        profile.contact_email = str(form.get("contact_email", "")).strip()[:254]
        profile.phone = str(form.get("phone", "")).strip()[:40]
        profile.education = str(form.get("education", "")).strip()[:300]
        gy = form_int(form, "graduation_year")
        if gy is not None and not 1980 <= gy <= 2040:
            errors.append("Graduation year looks wrong.")
        else:
            profile.graduation_year = gy
        for f in ("portfolio_url", "github_url", "linkedin_url"):
            v = str(form.get(f, "")).strip()
            if v and not v.startswith(("https://", "http://")):
                errors.append(f"{f.replace('_', ' ').title()} must start with https://")
            else:
                setattr(profile, f, v[:500])
    elif section == "roles":
        roles = [r for r in form.getlist("target_roles") if r] + split_list(str(form.get("custom_roles", "")))
        profile.target_roles = list(dict.fromkeys(r.strip().lower() for r in roles if r.strip()))
        profile.experience_levels = [lvl for lvl in form.getlist("experience_levels") if lvl in EXPERIENCE_LEVELS]
        mx = form_int(form, "max_experience_years", 2)
        profile.max_experience_years = min(max(mx or 0, 0), 5)
    elif section == "locations":
        profile.preferred_locations = split_list(str(form.get("preferred_locations", "")))
        profile.country = str(form.get("country", "India")).strip()[:80] or "India"
        profile.work_modes = [m for m in form.getlist("work_modes") if m in WORK_MODES]
        profile.allow_international_remote = form_bool(form, "allow_international_remote")
        if not profile.work_modes:
            errors.append("Select at least one work mode.")
    elif section == "skills":
        profile.skills = [canonical_skill(s) for s in split_list(str(form.get("skills", "")))]
        profile.include_keywords = split_list(str(form.get("include_keywords", "")))
        profile.exclude_keywords = split_list(str(form.get("exclude_keywords", "")))
        lo = form_int(form, "daily_lead_target_min", 30) or 30
        hi = form_int(form, "daily_lead_target_max", 40) or 40
        profile.daily_lead_target_min, profile.daily_lead_target_max = sorted((min(max(lo, 1), 200), min(max(hi, 1), 200)))
    return errors


@router.post("/onboarding")
async def onboarding_save(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    step = form_int(form, "step", 1) or 1
    section = {1: "about", 2: "roles", 3: "locations", 4: "skills"}.get(step, "about")
    profile = get_profile(db)
    errors = apply_profile_form(profile, form, section)
    if errors:
        db.rollback()
        for e in errors:
            flash(request, e, "error")
        return redirect(f"/onboarding?step={step}")
    if step >= len(STEPS):
        profile.onboarding_completed = True
        db.commit()
        rescore_all(db, profile)
        flash(request, "Profile saved. Next: add job sources and upload a resume.", "success")
        return redirect("/")
    db.commit()
    return redirect(f"/onboarding?step={step + 1}")
