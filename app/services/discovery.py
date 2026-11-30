"""Job discovery pipeline: fetch -> normalize -> filter -> score -> dedupe -> upsert -> expire."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import JobPosting, JobSource, SourceRun, UserProfile
from app.services import normalize as nz
from app.services.common import audit, get_profile, local_day_bounds_utc, local_today
from app.services.scoring import Evaluation, JobFacts, Preferences, evaluate, title_prefilter
from app.sources.base import (
    PoliteHttp,
    RateLimited,
    RawJob,
    RobotsDisallowed,
    SourceError,
    get_adapter,
)

log = logging.getLogger("applyflow.discovery")

MAX_CONSECUTIVE_FAILURES = 5
STALE_LOCK = timedelta(minutes=30)

HttpFactory = Callable[[JobSource], PoliteHttp]


def default_http_factory(source: JobSource) -> PoliteHttp:
    return PoliteHttp(min_interval=source.rate_limit_seconds, timeout=source.timeout_seconds)


@dataclass
class UpsertResult:
    outcome: str  # new|updated|duplicate|filtered
    job: JobPosting | None
    reason: str = ""


def facts_for(raw: RawJob) -> JobFacts:
    return JobFacts(
        title=raw.title,
        company=raw.company,
        location=raw.location,
        description=raw.description or "",
        posted_at=raw.posted_at,
        closes_at=raw.closes_at,
        work_mode=raw.work_mode,
        experience_explicit=raw.experience_text,
    )


def apply_evaluation(job: JobPosting, ev: Evaluation) -> None:
    job.relevance_score = ev.score
    job.relevance_reasons = ev.reasons


def upsert_job(
    db: Session,
    raw: RawJob,
    prefs: Preferences,
    source: JobSource | None,
    now: datetime,
    origin: str = "source",
    keep_filtered: bool = False,
) -> UpsertResult:
    """Insert or update one job. Filtered jobs are not stored unless ``keep_filtered`` (manual adds)."""
    canon = nz.canonical_url(raw.job_url)
    if not canon:
        return UpsertResult("filtered", None, "Missing job URL")
    facts = facts_for(raw)
    ev = evaluate(facts, prefs, now)

    existing = db.scalar(select(JobPosting).where(JobPosting.canonical_url == canon))
    if existing is not None:
        existing.last_checked_at = now
        if raw.description and raw.description != existing.description:
            existing.description = raw.description
        if raw.closes_at:
            existing.closes_at = raw.closes_at
        _fill_facts(existing, raw, facts)
        if existing.status in ("New", "Reviewed", "Saved"):
            apply_evaluation(existing, ev)
            if raw.closes_at and raw.closes_at < now:
                existing.status = "Expired"
        return UpsertResult("updated", existing)

    if ev.excluded and not keep_filtered:
        return UpsertResult("filtered", None, ev.exclusion_reason)

    key = nz.dedup_key(raw.company, raw.title, raw.location)
    twin = db.scalar(
        select(JobPosting).where(JobPosting.dedup_key == key, JobPosting.status != "Duplicate").order_by(JobPosting.id).limit(1)
    )
    job = JobPosting(
        source_id=source.id if source else None,
        source_name=source.name if source else ("Manual" if origin == "manual" else origin.title()),
        external_id=raw.external_id[:200],
        title=raw.title[:300],
        company=(raw.company or "Not listed")[:200],
        location=raw.location[:300],
        description=raw.description,
        posted_at=raw.posted_at,
        closes_at=raw.closes_at,
        salary=raw.salary[:200],
        job_url=raw.job_url[:1500],
        canonical_url=canon[:1500],
        apply_url=(raw.apply_url or raw.job_url)[:1500],
        source_listing_url=(raw.listing_url or (source.source_url if source else ""))[:1500],
        norm_title=nz.norm_title(raw.title)[:300],
        norm_company=nz.norm_company(raw.company)[:200],
        norm_location=nz.norm_location(raw.location)[:300],
        dedup_key=key,
        first_seen_at=now,
        last_checked_at=now,
        origin=origin,
        status="New",
    )
    _fill_facts(job, raw, facts)
    apply_evaluation(job, ev)
    if ev.excluded:
        job.status = "Not Relevant"
        job.notes = f"Auto-flagged: {ev.exclusion_reason}"
    outcome = "new"
    if twin is not None:
        job.status = "Duplicate"
        outcome = "duplicate"
    db.add(job)
    db.flush()
    if twin is not None:
        job.duplicate_of_id = twin.id
    return UpsertResult(outcome, job)


def _fill_facts(job: JobPosting, raw: RawJob, facts: JobFacts) -> None:
    department = str((raw.extra or {}).get("department") or "").strip()
    if department:
        job.department = department[:200]
    job.work_mode = facts.work_mode
    job.country = facts.country
    job.skills = facts.skills
    job.experience_min_years = facts.experience.min_years
    job.experience_text = facts.experience.text[:300]
    job.fresher_eligible = facts.experience.fresher_eligible
    if not job.recruitment_email:
        emails = nz.published_recruitment_emails(raw.description)
        if emails:
            job.recruitment_email = emails[0]
            job.recruitment_email_source_url = raw.job_url[:1500]
            job.recruitment_email_found_at = utcnow()


def next_daily_run(now: datetime, hour: int) -> datetime:
    from zoneinfo import ZoneInfo

    from app.services.common import tz

    utc = ZoneInfo("UTC")
    local_now = now.replace(tzinfo=utc).astimezone(tz())
    candidate = local_now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate.astimezone(utc).replace(tzinfo=None)


def run_source(
    db: Session,
    source: JobSource,
    trigger: str = "manual",
    http_factory: HttpFactory | None = None,
    now: datetime | None = None,
    discovery_hour: int = 7,
) -> SourceRun:
    now = now or utcnow()
    run = SourceRun(source_id=source.id, started_at=now, trigger=trigger)
    db.add(run)

    if not source.enabled or source.paused:
        run.status = "skipped"
        run.error = source.pause_reason or "Source is paused"
        run.finished_at = utcnow()
        db.commit()
        return run
    if source.running_since and now - source.running_since < STALE_LOCK:
        run.status = "skipped"
        run.error = "A run for this source is already in progress"
        run.finished_at = utcnow()
        db.commit()
        return run
    source.running_since = now
    db.commit()

    profile = get_profile(db)
    prefs = Preferences.from_profile(profile)
    adapter = get_adapter(source.adapter_type)
    reasons: Counter[str] = Counter()
    from app.models import Company

    linked_company_id = db.scalar(select(Company.id).where(Company.source_id == source.id))
    factory = http_factory or default_http_factory
    try:
        with factory(source) as http:
            raws = adapter.fetch(http, source.config or {})
            run.fetched = len(raws)
            seen: set[str] = set()
            detail_budget = int(str((source.config or {}).get("max_details") or 20)) if adapter.supports_detail else 0
            for raw in raws:
                canon = nz.canonical_url(raw.job_url)
                if canon:
                    seen.add(canon)
                if adapter.supports_detail and not raw.description:
                    known = db.scalar(select(JobPosting.id).where(JobPosting.canonical_url == canon))
                    if known is None and not title_prefilter(raw.title, prefs) and detail_budget > 0:
                        detail_budget -= 1
                        try:
                            raw = adapter.fetch_detail(http, raw, source.config or {})
                        except SourceError as exc:
                            log.info("detail fetch failed for %s: %s", raw.job_url, exc)
                result = upsert_job(db, raw, prefs, source, now)
                if linked_company_id and result.job is not None and result.job.company_id is None:
                    result.job.company_id = linked_company_id
                if result.outcome == "filtered":
                    run.filtered += 1
                    reasons[result.reason] += 1
                elif result.outcome == "new":
                    run.new += 1
                elif result.outcome == "duplicate":
                    run.duplicates += 1
                else:
                    run.updated += 1
            if adapter.complete_listing and raws:
                run.expired = _expire_missing(db, source, seen, now)
        run.status = "success"
        run.filter_reasons = dict(reasons.most_common(12))
        source.last_success_at = now
        source.last_error = ""
        source.consecutive_failures = 0
        source.last_found_count = run.new
        if source.robots_policy == "unknown" and adapter.requires_robots:
            source.robots_policy = "allowed"
    except RobotsDisallowed as exc:
        run.status = "error"
        run.error = str(exc)
        source.robots_policy = "disallowed"
        source.paused = True
        source.pause_reason = "Paused automatically: robots.txt disallows access. Use manual import instead."
        source.last_error = str(exc)
        source.consecutive_failures += 1
        audit(db, "source.auto_paused", "source", source.id, reason="robots_disallowed")
    except RateLimited as exc:
        run.status = "error"
        run.error = str(exc)
        source.last_error = str(exc)
        source.consecutive_failures += 1
        source.next_run_at = now + timedelta(seconds=exc.retry_after_seconds)
    except (SourceError, ValueError, KeyError) as exc:
        run.status = "error"
        run.error = str(exc)[:2000]
        source.last_error = str(exc)[:2000]
        source.consecutive_failures += 1
    finally:
        source.running_since = None
        source.last_run_at = now
        run.finished_at = utcnow()
        if run.status == "success" or source.next_run_at is None or source.next_run_at <= now:
            source.next_run_at = next_daily_run(now, discovery_hour)
        if source.consecutive_failures >= MAX_CONSECUTIVE_FAILURES and not source.paused:
            source.paused = True
            source.pause_reason = f"Paused automatically after {source.consecutive_failures} consecutive failures."
        db.commit()
    return run


def _expire_missing(db: Session, source: JobSource, seen: set[str], now: datetime) -> int:
    rows = db.scalars(
        select(JobPosting).where(
            JobPosting.source_id == source.id,
            JobPosting.status.in_(("New", "Reviewed", "Saved")),
            JobPosting.last_checked_at < now,
        )
    ).all()
    count = 0
    for job in rows:
        if job.canonical_url not in seen:
            job.status = "Expired"
            job.notes = (job.notes + "\n" if job.notes else "") + f"No longer listed by source as of {now:%Y-%m-%d}."
            count += 1
    return count


def run_all(
    db: Session,
    trigger: str = "manual",
    http_factory: HttpFactory | None = None,
    only_due: bool = False,
    discovery_hour: int = 7,
) -> list[SourceRun]:
    now = utcnow()
    q = select(JobSource).where(JobSource.enabled.is_(True), JobSource.paused.is_(False), JobSource.adapter_type != "manual")
    runs = []
    for source in db.scalars(q.order_by(JobSource.id)).all():
        if only_due and source.next_run_at and source.next_run_at > now:
            continue
        runs.append(run_source(db, source, trigger, http_factory, discovery_hour=discovery_hour))
    return runs


def rescore_all(db: Session, profile: UserProfile | None = None) -> int:
    profile = profile or get_profile(db)
    prefs = Preferences.from_profile(profile)
    now = utcnow()
    n = 0
    for job in db.scalars(select(JobPosting).where(JobPosting.status.in_(("New", "Reviewed", "Saved")))).all():
        facts = JobFacts(
            title=job.title,
            company=job.company,
            location=job.location,
            description=job.description,
            posted_at=job.posted_at,
            closes_at=job.closes_at,
            work_mode=job.work_mode,
            experience_explicit="",
        )
        apply_evaluation(job, evaluate(facts, prefs, now))
        n += 1
    db.commit()
    return n


def leads_today(db: Session) -> int:
    start, end = local_day_bounds_utc(local_today())
    return int(
        db.scalar(
            select(func.count(JobPosting.id)).where(
                JobPosting.first_seen_at >= start,
                JobPosting.first_seen_at < end,
                JobPosting.status.not_in(("Duplicate", "Not Relevant")),
            )
        )
        or 0
    )
