"""Quick Send pop-up: GET returns the small form, POST sends and returns the result (HTMX fragments)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import client_ip, csrf_protect, render, require_user
from app.models import Resume
from app.security import rate_limiter
from app.services.common import get_gmail_state, get_profile
from app.services.quick_send import QuickSendResult, quick_send

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


def _context(db: Session) -> dict[str, Any]:
    """Heads-up items shown above the form (the form still works: the email is kept as a draft)."""
    profile, gmail = get_profile(db), get_gmail_state(db)
    notes: list[tuple[str, str]] = []
    if not profile.full_name:
        notes.append(("Add your full name in Settings → Profile — it signs the email.", "/settings#profile"))
    if not db.scalar(select(Resume.id).where(Resume.is_active.is_(True)).limit(1)):
        notes.append(("Upload a resume on the Resumes page — it is attached to the email.", "/resumes"))
    if not gmail.refresh_token_enc:
        notes.append(("Connect Gmail in Settings to send or create drafts.", "/settings#gmail"))
    elif gmail.auth_error:
        notes.append(("Gmail authorization expired — reconnect it in Settings.", "/settings#gmail"))
    return {"notes": notes, "result": None, "v": {}}


@router.get("/quick-send")
def quick_send_form(request: Request, db: Session = Depends(get_db)) -> Response:
    return render(request, db, "quick_send/_body.html", _context(db))


@router.post("/quick-send")
async def quick_send_submit(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    email, position = str(form.get("email", "")), str(form.get("position", ""))
    ctx = _context(db)
    ctx["v"] = {"email": email.strip()[:254], "position": position.strip()[:300]}
    if not rate_limiter.hit(f"quick-send:{client_ip(request)}", 20, 600):
        ctx["result"] = QuickSendResult("error", "Too many Quick Sends in a short time — wait a few minutes.")
    else:
        ctx["result"] = quick_send(db, email, position, actor=request.state.user.username, ip=client_ip(request))
    return render(request, db, "quick_send/_body.html", ctx)
