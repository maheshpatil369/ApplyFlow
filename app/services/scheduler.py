"""In-process APScheduler: daily discovery, follow-up reminders, and Gmail sync.

None of these jobs sends email. Run a single app worker (or SCHEDULER_ENABLED=false on extra
workers and run ``python -m app.cli scheduler`` in one process).
"""

from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.config import get_settings
from app.db import SessionLocal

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
    from app.services.gmail import GmailClient, GmailError, is_connected
    from app.services.sync import sync

    with SessionLocal() as db:
        if not is_connected(db):
            return
        try:
            with GmailClient(db) as client:
                sync(db, client)
        except GmailError as exc:
            log.warning("gmail sync failed: %s", exc)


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
        sched.add_job(job_gmail_sync, IntervalTrigger(minutes=30), id="gmail_sync")
    sched.start()
    _scheduler = sched
    log.info("scheduler started (discovery at %02d:00 %s)", settings.discovery_hour, settings.timezone)
    return sched


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
