"""Audit log browsing for Settings: every entry is kept; this only searches, filters and pages through them."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.orm import Session

from app.models import AuditLog
from app.services.common import local_day_bounds_utc

PAGE_SIZE = 50
CATEGORY_LABELS = {
    "auth": "Sign-in & security",
    "settings": "Settings",
    "automation": "Campaign automation",
    "gmail": "Gmail connection",
    "send": "Email sending",
    "quick_send": "Quick Send",
    "outreach": "HR outreach",
    "campaign": "Campaigns",
    "company": "Companies",
    "contact": "Contacts",
    "inbound": "Replies & bounces",
    "resume": "Resumes",
    "job": "Jobs",
    "source": "Sources",
    "discovery": "Discovery",
    "import": "Imports",
    "data": "Data, exports & backups",
}
ENTITY_LINKS = {
    "draft": "/drafts/{}",
    "campaign": "/campaigns/{}",
    "company": "/companies/{}",
    "contact": "/contacts/{}",
    "resume": "/resumes/{}",
    "job": "/jobs/{}",
    "source": "/sources/{}",
    "import": "/imports/{}",
}


@dataclass
class AuditFilter:
    q: str = ""
    kind: str = ""  # "cat:auth" for a whole category, or an exact action such as "send.accepted"
    who: str = ""
    date_from: str = ""
    date_to: str = ""
    page: int = 1

    @classmethod
    def from_params(cls, params: Any) -> AuditFilter:
        def text(name: str, limit: int) -> str:
            return str(params.get(name, "") or "").strip()[:limit]

        try:
            page = max(1, min(int(params.get("audit_page") or 1), 100_000))
        except (TypeError, ValueError):
            page = 1
        return cls(text("audit_q", 100), text("audit_kind", 80), text("audit_who", 80), text("audit_from", 10), text("audit_to", 10), page)

    def params(self, **override: Any) -> dict[str, Any]:
        values = {
            "audit_q": self.q,
            "audit_kind": self.kind,
            "audit_who": self.who,
            "audit_from": self.date_from,
            "audit_to": self.date_to,
            "audit_page": self.page if self.page > 1 else "",
        }
        values.update({f"audit_{k}": v for k, v in override.items()})
        return {k: v for k, v in values.items() if v not in ("", None)}

    @property
    def active(self) -> bool:
        return bool(self.q or self.kind or self.who or self.date_from or self.date_to)


def _day(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _conditions(f: AuditFilter) -> list[Any]:
    conds: list[Any] = []
    if f.kind.startswith("cat:"):
        conds.append(AuditLog.action.like(f"{f.kind[4:]}.%"))
    elif f.kind:
        conds.append(AuditLog.action == f.kind)
    if f.who:
        conds.append(AuditLog.actor == f.who)
    start, end = _day(f.date_from), _day(f.date_to)
    if start:
        conds.append(AuditLog.at >= local_day_bounds_utc(start)[0])
    if end:
        conds.append(AuditLog.at < local_day_bounds_utc(end)[1])
    for word in f.q.split()[:8]:  # every word must match somewhere in the entry
        like = f"%{word}%"
        conds.append(
            or_(
                AuditLog.action.ilike(like),
                AuditLog.entity_type.ilike(like),
                AuditLog.entity_id.ilike(like),
                AuditLog.actor.ilike(like),
                AuditLog.ip.ilike(like),
                cast(AuditLog.detail, String).ilike(like),
            )
        )
    return conds


def search(db: Session, f: AuditFilter) -> tuple[list[AuditLog], int, int]:
    """(entries on this page, total matching, number of pages). Newest first."""
    conds = _conditions(f)
    where = and_(*conds) if conds else None
    count_q = select(func.count(AuditLog.id))
    rows_q = select(AuditLog)
    if where is not None:
        count_q, rows_q = count_q.where(where), rows_q.where(where)
    total = int(db.scalar(count_q) or 0)
    pages = max(1, -(-total // PAGE_SIZE))
    f.page = min(f.page, pages)
    rows = list(db.scalars(rows_q.order_by(AuditLog.at.desc(), AuditLog.id.desc()).offset((f.page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all())
    return rows, total, pages


def all_matching(db: Session, f: AuditFilter) -> list[AuditLog]:
    conds = _conditions(f)
    q = select(AuditLog)
    if conds:
        q = q.where(and_(*conds))
    return list(db.scalars(q.order_by(AuditLog.at.desc(), AuditLog.id.desc())).all())


def kinds(db: Session) -> list[dict[str, Any]]:
    """Categories (e.g. "auth") with their exact actions and counts, for the Type filter."""
    groups: dict[str, dict[str, Any]] = {}
    for action, n in db.execute(select(AuditLog.action, func.count(AuditLog.id)).group_by(AuditLog.action)):
        cat = action.split(".", 1)[0]
        g = groups.setdefault(
            cat, {"cat": cat, "label": CATEGORY_LABELS.get(cat, cat.replace("_", " ").title()), "count": 0, "actions": []}
        )
        g["count"] += n
        g["actions"].append((action, n))
    for g in groups.values():
        g["actions"].sort()
    return sorted(groups.values(), key=lambda g: g["label"])


def actors(db: Session) -> list[str]:
    return [a for (a,) in db.execute(select(AuditLog.actor).distinct().order_by(AuditLog.actor)) if a]


def entity_link(entry: AuditLog) -> str:
    pattern = ENTITY_LINKS.get(entry.entity_type)
    return pattern.format(entry.entity_id) if pattern and entry.entity_id.isdigit() else ""


def category_label(action: str) -> str:
    cat = action.split(".", 1)[0]
    return CATEGORY_LABELS.get(cat, cat.replace("_", " ").title())
