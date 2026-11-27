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
