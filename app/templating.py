"""Jinja2 environment with display filters (autoescape on)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode

from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from app.services.common import local_today, to_local

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
env = templates.env


def localdt(value: datetime | None, fmt: str = "%d %b %Y, %H:%M") -> str:
    if value is None:
        return "Not listed"
    local = to_local(value)
    return local.strftime(fmt) if local else "Not listed"


def localdate(value: datetime | date | None) -> str:
    if value is None:
        return "Not listed"
    if isinstance(value, datetime):
        local = to_local(value)
        return local.strftime("%d %b %Y") if local else "Not listed"
    return value.strftime("%d %b %Y")


def ago(value: datetime | None) -> str:
    if value is None:
        return "—"
    local = to_local(value)
    if local is None:
        return "—"
    days = (local_today() - local.date()).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    return f"{days} days ago"


def filesize(n: int | None) -> str:
    if not n:
        return "0 B"
    size = float(n)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def or_not_listed(value: object) -> str:
    if value in (None, "", [], "Not listed"):
        return "Not listed"
    return str(value)


def nl2br(value: str) -> Markup:
    return Markup("<br>".join(str(escape(line)) for line in (value or "").split("\n")))  # noqa: S704 - every line is escaped


def qs(params: dict[str, object], **overrides: object) -> str:
    merged = {**{k: v for k, v in params.items() if v not in (None, "")}, **overrides}
    merged = {k: v for k, v in merged.items() if v not in (None, "")}
    return urlencode(merged)


STATUS_STYLES = {
    "New": "badge-blue",
    "Reviewed": "badge-slate",
    "Saved": "badge-amber",
    "Applied": "badge-green",
    "Not Relevant": "badge-slate",
    "Expired": "badge-red",
    "Duplicate": "badge-slate",
    "Draft": "badge-slate",
    "Queued": "badge-blue",
    "Sent": "badge-green",
    "Bounce Detected": "badge-red",
    "Reply Received": "badge-violet",
    "Follow-up Due": "badge-amber",
    "Follow-up Sent": "badge-green",
    "Closed": "badge-slate",
    "None": "badge-slate",
    "draft": "badge-slate",
    "sending": "badge-blue",
    "sent": "badge-green",
    "failed": "badge-red",
    "unknown": "badge-amber",
    "gmail_draft": "badge-blue",
    "cancelled": "badge-slate",
    "reply": "badge-violet",
    "auto_reply": "badge-slate",
    "hard_bounce": "badge-red",
    "soft_bounce": "badge-amber",
    "opt_out": "badge-red",
    "success": "badge-green",
    "error": "badge-red",
    "skipped": "badge-slate",
    "running": "badge-blue",
}


def badge(status: str) -> str:
    return STATUS_STYLES.get(status or "", "badge-slate")


def score_class(score: int) -> str:
    return "score-high" if score >= 70 else "score-mid" if score >= 45 else "score-low"


env.filters.update(
    localdt=localdt, localdate=localdate, ago=ago, filesize=filesize, nl=or_not_listed, nl2br=nl2br, badge=badge, score_class=score_class
)
env.globals.update(qs=qs)
