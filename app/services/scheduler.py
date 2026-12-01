"""In-process APScheduler: daily discovery, follow-up reminders, Gmail sync and campaign automation.

Only ``job_campaigns`` can send email, and only for campaigns you approved and explicitly activated, with the global
automation switch on, the emergency stop off and Live mode selected (see ``app.services.campaigns``). It takes a
database lease, so even two app processes (e.g. during a rolling deploy) never run it at the same time, and every
send uses the same atomic claim as a manual approval. Run a single app worker (or SCHEDULER_ENABLED=false on extra
workers and run ``python -m app.cli scheduler`` in one process).
"""

from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.config import get_settings
from app.db import SessionLocal, utcnow

log = logging.getLogger("applyflow.scheduler")
_scheduler: BackgroundScheduler | None = None


def job_discovery() -> None:
    from app.services.discovery import run_all

    with SessionLocal() as db:
        runs = run_all(db, trigger="scheduled", only_due=True, discovery_hour=get_settings().discovery_hour)
        log.info("scheduled discovery: %d source runs, %d new", len(runs), sum(r.new for r in runs))


def job_followups() -> None:
    from app.services.followups import mark_due

    with SessionLocal() as db:
        n = mark_due(db)
        if n:
            log.info("follow-up reminders: %d applications due", n)


def job_gmail_sync() -> None:
    from app.services.campaigns import acquire_lease, release_lease
    from app.services.gmail import GmailClient, GmailError, is_connected, needs_reconnect
    from app.services.sync import sync

    with SessionLocal() as db:
        if not is_connected(db) or needs_reconnect(db):
            return
        if not acquire_lease(db, "gmail_sync"):
            return
        try:
            with GmailClient(db) as client:
                sync(db, client)
        except GmailError as exc:
            log.warning("gmail sync failed: %s", exc)
        finally:
            release_lease(db, "gmail_sync")


def job_campaigns() -> None:
    """Runs on the server every CAMPAIGN_TICK_MINUTES (default 1) whether or not anyone has the website open."""
    from app.services.campaigns import any_active, anything_due, process_due, send_blocker
    from app.services.common import get_gmail_state
    from app.services.drafts import recover_stale_sending

    with SessionLocal() as db:
        recovered = recover_stale_sending(db)
        if recovered:
            log.warning("recovered %d interrupted send(s); Gmail Sent is checked before any retry", recovered)
        if not any_active(db):
            return  # nothing automated: no lease, no writes
        sync_first = False
        if anything_due(db) and not send_blocker(db) and get_settings().gmail_sync_enabled:
            last = get_gmail_state(db).last_sync_at
            sync_first = last is None or (utcnow() - last).total_seconds() > 120  # don't hit Gmail every minute
    if sync_first:
        job_gmail_sync()  # pick up replies/bounces first so they stop follow-ups before anything is sent
    with SessionLocal() as db:
        report = process_due(db)
        if report.sent or report.errors:
            log.info(
                "campaigns: sent %d, stopped %d, deferred %d, errors %d", report.sent, report.stopped, report.deferred, len(report.errors)
            )


def start() -> BackgroundScheduler | None:
    global _scheduler
    settings = get_settings()
    if not settings.scheduler_enabled or _scheduler is not None:
        return _scheduler
    sched = BackgroundScheduler(timezone=settings.timezone, job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600})
    sched.add_job(job_discovery, CronTrigger(hour=settings.discovery_hour, minute=0), id="discovery")
    sched.add_job(job_discovery, IntervalTrigger(hours=1), id="discovery_catchup")  # only runs sources whose next_run_at passed
    sched.add_job(job_followups, IntervalTrigger(hours=1), id="followups")
    if settings.gmail_sync_enabled:
        sched.add_job(job_gmail_sync, IntervalTrigger(minutes=settings.gmail_sync_minutes), id="gmail_sync")
    # Sync runs first in each cycle so replies stop follow-ups before they are due.
    sched.add_job(job_campaigns, IntervalTrigger(minutes=settings.campaign_tick_minutes), id="campaigns")
    sched.start()
    _scheduler = sched
    log.info(
        "scheduler started (discovery at %02d:00 %s; campaign check every %d min)",
        settings.discovery_hour,
        settings.timezone,
        settings.campaign_tick_minutes,
    )
    return sched


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
