"""Factual metrics computed from the database. No estimates."""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Application, EmailDraft, FollowUp, JobPosting, JobSource, Resume
from app.services.common import local_date_of, local_today


def summary(db: Session, days: int = 14) -> dict[str, Any]:
    def count(stmt: Any) -> int:
        return int(db.scalar(stmt) or 0)

    discovered = count(select(func.count(JobPosting.id)).where(JobPosting.status != "Duplicate"))
    saved = count(select(func.count(JobPosting.id)).where(JobPosting.status == "Saved"))
    applied = count(select(func.count(Application.id)).where(Application.portal_applied_at.is_not(None)))
    initial_sent = count(select(func.count(EmailDraft.id)).where(EmailDraft.kind == "initial", EmailDraft.status == "sent"))
    bounced = count(select(func.count(Application.id)).where(Application.bounced_at.is_not(None)))
    replies = count(select(func.count(Application.id)).where(Application.replied_at.is_not(None), Application.sent_at.is_not(None)))
    fu_sent = count(select(func.count(FollowUp.id)).where(FollowUp.status == "sent"))
    fu_due = count(select(func.count(Application.id)).where(Application.followup_status == "due"))
    denom = initial_sent - bounced
    rate = f"{100 * replies / denom:.1f}%" if denom > 0 else "—"

    # discovery -> portal application time
    deltas = []
    for job_first_seen, applied_on in db.execute(
        select(JobPosting.first_seen_at, Application.portal_applied_at)
        .join(Application, Application.job_id == JobPosting.id)
        .where(Application.portal_applied_at.is_not(None))
    ):
        if applied_on is not None:
            deltas.append((applied_on - local_date_of(job_first_seen)).days)
    median_days = f"{statistics.median(deltas):g} days" if deltas else "—"

    metrics = [
        {"label": "Jobs discovered", "value": discovered, "definition": "Stored job leads, excluding duplicates"},
        {"label": "Jobs saved", "value": saved, "definition": "Jobs currently in Saved status"},
        {"label": "Applied via portal", "value": applied, "definition": "Applications with a recorded portal application date"},
        {"label": "Application emails sent", "value": initial_sent, "definition": "Initial emails accepted by Gmail (live mode)"},
        {"label": "Replies received", "value": replies, "definition": "Applications with a detected or manually recorded reply"},
        {"label": "Bounces detected", "value": bounced, "definition": "Applications with a detected hard bounce"},
        {"label": "Follow-ups sent", "value": fu_sent, "definition": "Follow-up emails accepted by Gmail"},
        {"label": "Follow-ups due", "value": fu_due, "definition": "Applications currently flagged as follow-up due"},
        {"label": "Response rate", "value": rate, "definition": "Replies ÷ (application emails sent − hard bounces)"},
        {
            "label": "Median discovery → application",
            "value": median_days,
            "definition": "Median days from first seen to portal application date",
        },
    ]

    # jobs by source by day
    today = local_today()
    start_day = today - timedelta(days=days - 1)
    by_day: dict[str, Counter[str]] = defaultdict(Counter)
    src_names = {s.id: s.name for s in db.scalars(select(JobSource)).all()}
    from app.services.common import local_day_bounds_utc

    start_utc, _ = local_day_bounds_utc(start_day)
    for first_seen, source_id, origin in db.execute(
        select(JobPosting.first_seen_at, JobPosting.source_id, JobPosting.origin).where(
            JobPosting.first_seen_at >= start_utc, JobPosting.status != "Duplicate"
        )
    ):
        d = local_date_of(first_seen).isoformat()
        fallback = origin.title() if origin else "Manual"
        name = src_names.get(source_id, fallback) if source_id is not None else fallback
        by_day[d][name] += 1
    day_rows: list[dict[str, Any]] = []
    for i in range(days):
        d = (start_day + timedelta(days=i)).isoformat()
        day_rows.append({"day": d, "total": sum(by_day[d].values()), "by_source": dict(by_day[d])})
    max_day = max((r["total"] for r in day_rows), default=0)

    # resume usage by role tag
    usage: Counter[str] = Counter()
    for resume_id, n in db.execute(
        select(EmailDraft.resume_id, func.count(EmailDraft.id))
        .where(EmailDraft.status == "sent", EmailDraft.resume_id.is_not(None))
        .group_by(EmailDraft.resume_id)
    ):
        r = db.get(Resume, resume_id)
        for tag in (r.role_tags if r else []) or ["untagged"]:
            usage[tag] += n
    return {
        "metrics": metrics,
        "days": day_rows,
        "max_day": max_day,
        "resume_usage": usage.most_common(),
        "has_data": discovered > 0 or initial_sent > 0,
    }


# ---------------------------------------------------------------- dashboard (stored records only)


def _week_start(d: Any) -> Any:
    return d - timedelta(days=d.weekday())


def dashboard(db: Session, weeks: int = 8) -> dict[str, Any]:
    """Cards, weekly series and campaign performance — every number is a count of stored records."""
    from app.models import CampaignTarget, Company, Contact, OutreachCampaign
    from app.services.charts import grouped_bars
    from app.services.common import local_day_bounds_utc

    def count(stmt: Any) -> int:
        return int(db.scalar(stmt) or 0)

    today = local_today()
    first_week = _week_start(today) - timedelta(weeks=weeks - 1)
    start_utc, _ = local_day_bounds_utc(first_week)
    week_keys = [first_week + timedelta(weeks=i) for i in range(weeks)]
    labels = [w.strftime("%d %b") for w in week_keys]

    def bucket(dates: list[Any]) -> list[int]:
        c: Counter[Any] = Counter(_week_start(local_date_of(d)) for d in dates if d is not None)
        return [c.get(w, 0) for w in week_keys]

    sent_dates = list(db.scalars(select(EmailDraft.sent_at).where(EmailDraft.status == "sent", EmailDraft.sent_at >= start_utc)).all())
    reply_dates = list(db.scalars(select(Application.replied_at).where(Application.replied_at >= start_utc)).all())
    applied_days = list(db.scalars(select(Application.portal_applied_at).where(Application.portal_applied_at >= first_week)).all())
    applied = [0] * weeks
    for d in applied_days:
        idx = (_week_start(d) - first_week).days // 7
        if 0 <= idx < weeks:
            applied[idx] += 1
    outreach_started = bucket(list(db.scalars(select(Application.sent_at).where(Application.sent_at >= start_utc)).all()))

    sent_w, reply_w = bucket(sent_dates), bucket(reply_dates)
    initial_sent = count(select(func.count(EmailDraft.id)).where(EmailDraft.kind == "initial", EmailDraft.status == "sent"))
    bounced = count(select(func.count(Application.id)).where(Application.bounced_at.is_not(None), Application.sent_at.is_not(None)))
    replies = count(select(func.count(Application.id)).where(Application.replied_at.is_not(None), Application.sent_at.is_not(None)))
    denom = initial_sent - bounced

    campaigns = []
    for c in db.scalars(
        select(OutreachCampaign).where(OutreachCampaign.status != "cancelled").order_by(OutreachCampaign.updated_at.desc()).limit(8)
    ).all():
        drafts = [d for t in c.targets for d in t.drafts]
        sent = sum(1 for d in drafts if d.status == "sent")
        threads_sent = sum(1 for t in c.targets if any(d.status == "sent" for d in t.drafts))
        replied = sum(1 for t in c.targets if t.application is not None and t.application.replied_at)
        campaigns.append(
            {
                "c": c,
                "sent": sent,
                "threads": len(c.targets),
                "threads_sent": threads_sent,
                "replied": replied,
                "rate": round(100 * replied / threads_sent) if threads_sent else None,
            }
        )

    cards = {
        "companies": count(select(func.count(Company.id))),
        "contacts": count(select(func.count(Contact.id)).where(or_contacts_used())),
        "jobs": count(select(func.count(JobPosting.id)).where(JobPosting.status.in_(("New", "Reviewed", "Saved", "Applied")))),
        "emails_sent": count(select(func.count(EmailDraft.id)).where(EmailDraft.status == "sent")),
        "campaigns_active": count(
            select(func.count(OutreachCampaign.id)).where(
                OutreachCampaign.status == "active", OutreachCampaign.automation_enabled.is_(True)
            )
        ),
        "campaigns_review": count(select(func.count(OutreachCampaign.id)).where(OutreachCampaign.status == "draft")),
        "followups_pending": count(
            select(func.count(EmailDraft.id)).where(EmailDraft.kind == "followup", EmailDraft.status.in_(("draft", "failed", "unknown")))
        )
        + count(select(func.count(Application.id)).where(Application.followup_status == "due")),
        "replies": count(select(func.count(Application.id)).where(Application.replied_at.is_not(None))),
        "applied": count(select(func.count(Application.id)).where(Application.portal_applied_at.is_not(None))),
        "threads_scheduled": count(
            select(func.count(CampaignTarget.id))
            .join(OutreachCampaign, OutreachCampaign.id == CampaignTarget.campaign_id)
            .where(OutreachCampaign.status == "active", CampaignTarget.status.in_(("pending", "active")))
        ),
    }
    return {
        "cards": cards,
        "labels": labels,
        "email_chart": grouped_bars(labels, [("Emails sent", "fill-chart-1", sent_w), ("Replies", "fill-chart-2", reply_w)]),
        "app_chart": grouped_bars(
            labels, [("Applied on portal", "fill-chart-1", applied), ("Email applications", "fill-chart-2", outreach_started)]
        ),
        "table": list(zip(labels, sent_w, reply_w, applied, outreach_started, strict=True)),
        "reply_rate": round(100 * replies / denom, 1) if denom > 0 else None,
        "reply_num": replies,
        "reply_den": denom,
        "campaigns": campaigns,
    }


def or_contacts_used() -> Any:
    """HR contacts = contacts linked to a company or that you have drafted/sent to (imports you never used are excluded)."""
    from app.models import Contact

    return (Contact.company_id.is_not(None)) | (Contact.id.in_(select(EmailDraft.contact_id)))
