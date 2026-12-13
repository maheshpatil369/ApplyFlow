"""Shared helpers: profile singleton, audit log, application timeline, local-time helpers."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import utcnow
from app.models import Application, ApplicationEvent, AuditLog, GmailSyncState, UserProfile


def get_profile(db: Session) -> UserProfile:
    profile = db.scalar(select(UserProfile).order_by(UserProfile.id).limit(1))
    if profile is None:
        profile = UserProfile()
        db.add(profile)
        db.flush()
    return profile


def get_gmail_state(db: Session) -> GmailSyncState:
    state = db.scalar(select(GmailSyncState).order_by(GmailSyncState.id).limit(1))
    if state is None:
        state = GmailSyncState()
        db.add(state)
        db.flush()
    return state


def audit(
    db: Session,
    action: str,
    entity_type: str = "",
    entity_id: Any = "",
    actor: str = "system",
    ip: str = "",
    **detail: Any,
) -> None:
    """Append an audit entry. Never pass secrets in ``detail``."""
    db.add(
        AuditLog(
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id or ""),
            actor=actor,
            ip=ip,
            detail={k: v for k, v in detail.items() if "token" not in k.lower() and "password" not in k.lower()},
        )
    )


def add_event(db: Session, app: Application, kind: str, detail: str = "", at: datetime | None = None) -> None:
    db.add(ApplicationEvent(application_id=app.id, kind=kind, detail=detail, at=at or utcnow()))


# Stages before the application has actually been submitted; automatic updates only move forward from these.
PRE_APPLY_STAGES = ("Interested", "Saved", "To Apply", "Preparing Application")


def set_stage(db: Session, app: Application, stage: str, reason: str = "", *, only_forward: bool = False) -> bool:
    """Move an application to ``stage`` and record it in the timeline (status history).

    ``only_forward``: used by automatic updates (marking applied, sending an email) so they never undo a stage
    the user set by hand, e.g. an email sent while the application is at "Interview".
    """
    from app.models import APPLICATION_STAGES

    if stage not in APPLICATION_STAGES or stage == app.stage:
        return False
    if only_forward and app.stage not in PRE_APPLY_STAGES:
        return False
    old = app.stage
    app.stage = stage
    add_event(db, app, "stage", f"{old} → {stage}" + (f" ({reason})" if reason else ""))
    return True


def tz() -> ZoneInfo:
    try:
        return ZoneInfo(get_settings().timezone)
    except Exception:  # pragma: no cover - invalid tz name
        return ZoneInfo("UTC")


def local_today() -> date:
    return datetime.now(tz()).date()


def local_day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    """UTC naive [start, end) for a local calendar day."""
    zone = tz()
    start_local = datetime.combine(day, time.min, tzinfo=zone)
    end_local = start_local + timedelta(days=1)
    utc = ZoneInfo("UTC")
    return (
        start_local.astimezone(utc).replace(tzinfo=None),
        end_local.astimezone(utc).replace(tzinfo=None),
    )


def local_to_utc(day: str | date, hhmm: str = "09:00") -> datetime:
    """Local calendar date + 'HH:MM' (APPLYFLOW_TIMEZONE, default Asia/Kolkata) -> naive UTC."""
    d = date.fromisoformat(day) if isinstance(day, str) else day
    hour, _, minute = (hhmm or "09:00").partition(":")
    local = datetime.combine(d, time(int(hour), int(minute or 0)), tzinfo=tz())
    return local.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def is_past(dt: datetime) -> bool:
    """True when a (naive UTC) moment is already behind us."""
    return dt < utcnow()


def local_now_label() -> str:
    """e.g. '01 Dec 2026, 10:33 PM IST' (for validation messages)."""
    local = datetime.now(tz())
    hour = local.hour % 12 or 12
    return f"{local:%d %b %Y}, {hour}:{local:%M} {'AM' if local.hour < 12 else 'PM'} {local.tzname() or ''}".strip()


def to_local(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz())


def local_date_of(dt: datetime) -> date:
    local = to_local(dt)
    assert local is not None
    return local.date()


def split_list(value: str) -> list[str]:
    """Split comma / newline separated user input into a clean, de-duplicated list."""
    items: list[str] = []
    for part in (value or "").replace("\n", ",").split(","):
        p = " ".join(part.split())
        if p and p.lower() not in (i.lower() for i in items):
            items.append(p)
    return items
