"""Jinja2 environment with display filters (autoescape on)."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode

from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from app.services.common import local_today, to_local

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"
_static_tokens: dict[str, tuple[tuple[int, int], str]] = {}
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


def _clock(local: datetime) -> str:
    return local.strftime("%I:%M %p").lstrip("0")


def smartdt(value: datetime | None) -> str:
    """'Today, 4:05 PM' · 'Yesterday, 9:40 PM' · 'Monday, 10:12 AM' · '28 Nov, 10:12 AM' · '28 Nov 2025, 10:12 AM' (local time)."""
    if value is None:
        return "—"
    local = to_local(value)
    if local is None:
        return "—"
    days = (local_today() - local.date()).days
    if days == 0:
        return f"Today, {_clock(local)}"
    if days == 1:
        return f"Yesterday, {_clock(local)}"
    if 1 < days < 7:
        return f"{local:%A}, {_clock(local)}"
    if local.year == local_today().year:
        return f"{local.day} {local:%b}, {_clock(local)}"
    return f"{local.day} {local:%b %Y}, {_clock(local)}"


def since(value: datetime | None) -> str:
    """Relative time: 'just now', '12 minutes ago', '3 hours ago', '2 days ago', '5 weeks ago', '3 months ago'."""
    if value is None:
        return ""
    from app.db import utcnow

    secs = max(0, int((utcnow() - value).total_seconds()))

    def unit(n: int, word: str) -> str:
        return f"{n} {word}{'' if n == 1 else 's'} ago"

    if secs < 60:
        return "just now"
    if secs < 3600:
        return unit(secs // 60, "minute")
    if secs < 86400:
        return unit(secs // 3600, "hour")
    if secs < 14 * 86400:
        return unit(secs // 86400, "day")
    if secs < 60 * 86400:
        return unit(secs // (7 * 86400), "week")
    if secs < 365 * 86400:
        return unit(secs // (30 * 86400), "month")
    return unit(secs // (365 * 86400), "year")


def static_url(path: str) -> str:
    """``/static/<path>?v=<content hash>``: when a file changes its URL changes, so a browser can never keep running an
    old script or stylesheet from its cache (which made new buttons look "dead")."""
    file = STATIC_DIR / path
    try:
        st = file.stat()
    except OSError:
        return f"/static/{path}"
    stamp = (st.st_mtime_ns, st.st_size)
    cached = _static_tokens.get(path)
    if cached is None or cached[0] != stamp:
        cached = (stamp, hashlib.sha256(file.read_bytes()).hexdigest()[:10])
        _static_tokens[path] = cached
    return f"/static/{path}?v={cached[1]}"


def until(value: datetime | None) -> str:
    """Countdown to a future moment: 'due now', 'in 12 minutes', 'in 3 hours', 'in 2 days'."""
    if value is None:
        return ""
    from app.db import utcnow

    secs = int((value - utcnow()).total_seconds())
    if secs <= 60:
        return "due now"

    def unit(n: int, word: str) -> str:
        return f"in {n} {word}{'' if n == 1 else 's'}"

    if secs < 3600:
        return unit(secs // 60, "minute")
    if secs < 86400:
        return unit(secs // 3600, "hour")
    return unit(secs // 86400, "day")


def clock_now() -> dict[str, object]:
    """Server time in the configured zone for the header clock (the browser then ticks it, synced to this moment)."""
    from datetime import UTC

    from app.config import get_settings
    from app.db import utcnow

    now = utcnow()
    local = to_local(now)
    assert local is not None
    hour = local.hour % 12 or 12
    return {
        "ms": int(now.replace(tzinfo=UTC).timestamp() * 1000),
        "date": f"{local:%a}, {local.day} {local:%b}",
        "time": f"{hour}:{local:%M} {'AM' if local.hour < 12 else 'PM'}",
        "tz_name": get_settings().timezone,
        "tz": local.tzname() or get_settings().timezone,
    }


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
    # campaigns / targets / companies
    "active": "badge-green",
    "paused": "badge-amber",
    "completed": "badge-slate",
    "stopped": "badge-red",
    "pending": "badge-blue",
    "waiting": "badge-amber",
    "scheduled": "badge-blue",
    "replied": "badge-violet",
    "hard bounced": "badge-red",
    "soft bounced": "badge-amber",
    "follow-up due": "badge-amber",
    "delivered": "badge-green",
    "drafted": "badge-slate",
    "test sent": "badge-blue",
    "Researching": "badge-blue",
    "Suitable": "badge-green",
    "Contacted": "badge-blue",
    "Replied": "badge-violet",
    "Interview": "badge-violet",
    "Rejected": "badge-red",
    "No response": "badge-slate",
    "not_started": "badge-slate",
    "done": "badge-green",
    "partial": "badge-amber",
    # application stages / contact relationship statuses
    "Interested": "badge-slate",
    "Preparing Application": "badge-amber",
    "Assessment": "badge-blue",
    "Offer": "badge-green",
    "Selected": "badge-green",
    "Withdrawn": "badge-slate",
    "Not Contacted": "badge-slate",
    "Connection Requested": "badge-blue",
    "Connected": "badge-blue",
    "Message Sent": "badge-amber",
    "Referral Received": "badge-green",
    "No Response": "badge-slate",
    "Do Not Contact": "badge-red",
}


def badge(status: str) -> str:
    return STATUS_STYLES.get(status or "", "badge-slate")


def score_class(score: int) -> str:
    return "score-high" if score >= 70 else "score-mid" if score >= 45 else "score-low"


env.filters.update(
    smartdt=smartdt,
    since=since,
    until=until,
    localdt=localdt,
    localdate=localdate,
    ago=ago,
    filesize=filesize,
    nl=or_not_listed,
    nl2br=nl2br,
    badge=badge,
    score_class=score_class,
)
HELP: dict[str, tuple[str, str]] = {
    "automation": (
        "Automated campaign",
        "After you approve a campaign and activate it, ApplyFlow sends its emails on schedule: the first email at the start time, "
        "then each follow-up the chosen number of days after the previous one in that thread.\n\n"
        "It only sends the exact emails you approved, only in Live mode, never more than the daily limits, and the Settings "
        "emergency stop halts everything at once.\n\n"
        "A conversation stops automatically when the recipient replies, opts out, hard-bounces, is marked do-not-contact or "
        "invalid, when the maximum attempts are reached, or if Gmail authorization expires (campaigns pause).",
    ),
    "role_matching": (
        "Role matching",
        "Each opening is compared with your profile and resumes using fixed rules: skills match 40%, experience 20%, project "
        "relevance 15%, location/work mode 15%, role 10%.\n\n"
        "Skills = required skills found in your profile or resumes. Experience = fresher/internship → 100, required years within "
        "your maximum → 100 − 15 per year, not listed → 70, more than your maximum → 20. A component without data is left out "
        "rather than guessed. Nothing is invented about you.",
    ),
    "resume_selection": (
        "Resume selection",
        "Every resume is scored for the position: skills found in the resume (60 points), matching role tags (25) and title "
        "similarity (15). If the position lists no skills, role tags (65) and title similarity (35) decide.\n\n"
        "If the best score is below 40, or two resumes are within 6 points, ApplyFlow asks you to choose. You can always change it.",
    ),
    "tracking": (
        "Email statuses",
        "Drafted: written, not approved. Scheduled: approved in an active campaign, waiting for its time. Sending: being handed to Gmail. "
        "Sent: Gmail accepted it — this is not proof it reached the inbox. Delivered: shown only with evidence (a reply or "
        "automatic reply came back). Replied: a person answered in the thread. Hard bounce: permanent failure (address doesn't exist). "
        "Soft bounce: temporary problem; nothing is stopped. Failed: Gmail refused it. Follow-up due: a follow-up is ready. "
        "Cancelled: you stopped it.\n\n"
        "Opens are not tracked: tracking pixels are unreliable and intrusive.",
    ),
    "careers": (
        "Careers discovery",
        "ApplyFlow reads the company's own homepage, finds its careers page (a linked Careers/Jobs page, or /careers and /jobs), and "
        "looks for a job board on Greenhouse, Lever, Ashby or SmartRecruiters. Openings come from those boards' official public APIs, "
        "or from schema.org job data published on the careers page.\n\n"
        "robots.txt is respected; nothing behind a login or CAPTCHA is read; LinkedIn/Naukri/Indeed are never scraped. "
        "If nothing is published, you'll see that — openings are never made up.",
    ),
    "daily_limit": (
        "Daily sending limits",
        "Gmail limits how many emails an account may send per day (Google publishes the current quotas; personal accounts get "
        "far fewer than Workspace accounts), and sudden bursts of cold email hurt your reputation and spam scores.\n\n"
        "ApplyFlow enforces your global daily cap plus a per-campaign limit. When a limit is reached, the rest waits until tomorrow — "
        "nothing is sent twice, and nothing tries to work around Gmail's limits.",
    ),
    "approval": (
        "Approval",
        "Approving records a fingerprint (SHA-256) of every email exactly as shown: recipient, subject, body and attachment. "
        "The scheduler only sends an email whose current content still matches. Editing or regenerating any email removes its "
        "approval and pauses the campaign until you approve again.",
    ),
}

env.globals.update(qs=qs, HELP=HELP, clock_now=clock_now, static_url=static_url)
