"""One agenda for everything with a date: your own reminders, application deadlines, interviews and follow-ups.

Only ``Reminder`` rows are stored here; the other items are read from their own tables, so editing an interview
or a deadline updates the agenda automatically and nothing is duplicated.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db import utcnow
from app.models import Application, FollowUp, Interview, Reminder
from app.services.common import local_date_of, local_today

CLOSED_STAGES = ("Offer", "Selected", "Rejected", "Withdrawn")


@dataclass
class AgendaItem:
    day: date
    kind: str  # application|deadline|interview|followup|other
    title: str
    href: str
    at: datetime | None = None  # UTC, when a time is known
    reminder: Reminder | None = None

    @property
    def overdue(self) -> bool:
        return self.day < local_today()


def agenda(db: Session, *, days_ahead: int = 30, include_overdue: bool = True, limit: int = 200) -> list[AgendaItem]:
    today = local_today()
    end = today + timedelta(days=days_ahead)
    start = today - timedelta(days=365) if include_overdue else today
    out: list[AgendaItem] = []
    for r in db.scalars(
        select(Reminder).options(selectinload(Reminder.application)).where(Reminder.done_at.is_(None)).order_by(Reminder.due_at)
    ):
        d = local_date_of(r.due_at)
        if start <= d <= end:
            href = (
                f"/applications/{r.application_id}"
                if r.application_id
                else (f"/companies/{r.company_id}" if r.company_id else "/reminders")
            )
            out.append(AgendaItem(d, r.kind, r.title, href, r.due_at, r))
    for a in db.scalars(
        select(Application).where(
            Application.deadline.is_not(None),
            Application.stage.in_(("Interested", "Saved", "To Apply", "Preparing Application", "On Hold")),
        )
    ):
        if a.deadline and start <= a.deadline <= end:
            out.append(AgendaItem(a.deadline, "deadline", f"Apply by: {a.job_title} at {a.company}", f"/applications/{a.id}"))
    for i in db.scalars(
        select(Interview)
        .options(selectinload(Interview.application))
        .where(Interview.scheduled_at.is_not(None), Interview.status == "scheduled")
    ):
        assert i.scheduled_at is not None
        d = local_date_of(i.scheduled_at)
        if start <= d <= end:
            out.append(
                AgendaItem(
                    d,
                    "interview",
                    f"{i.round_name}: {i.application.job_title} at {i.application.company}",
                    f"/interviews/{i.application_id}",
                    i.scheduled_at,
                )
            )
    for f in db.scalars(select(FollowUp).options(selectinload(FollowUp.application)).where(FollowUp.status.in_(("due", "drafted")))):
        if start <= f.due_on <= end and f.application.stage not in CLOSED_STAGES:
            out.append(
                AgendaItem(
                    f.due_on,
                    "followup",
                    f"Follow up: {f.application.job_title} at {f.application.company}",
                    f"/applications/{f.application_id}",
                )
            )
    for a in db.scalars(select(Application).where(Application.next_followup_on.is_not(None), Application.stage.not_in(CLOSED_STAGES))):
        if a.next_followup_on and start <= a.next_followup_on <= end:
            out.append(
                AgendaItem(a.next_followup_on, "followup", f"Follow up (your date): {a.job_title} at {a.company}", f"/applications/{a.id}")
            )
    out.sort(key=lambda x: (x.day, x.at or datetime.combine(x.day, datetime.min.time())))
    return out[:limit]


def complete(reminder: Reminder) -> None:
    reminder.done_at = utcnow()
