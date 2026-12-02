"""Smart Email pop-up (HTMX fragments) and the toast notification feed (JSON, read by app.js)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import client_ip, csrf_protect, render, require_user
from app.security import rate_limiter
from app.services import smart_email as se
from app.services.company_research import ResearchError

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])
TEMPLATE = "smart_email/_body.html"


def _job(job_id: str) -> se.SmartJob:
    job = se.get_job(job_id)
    if job is None:
        raise HTTPException(404, "That Smart Email is gone (the server restarted or it expired). Start a new one.")
    return job


def _show(request: Request, db: Session, job: se.SmartJob | None, **extra: Any) -> Response:
    ctx: dict[str, Any] = {"job": job, "delay": se.SEND_DELAY_SECONDS, "v": {}, "error": ""}
    ctx.update(extra)
    return render(request, db, TEMPLATE, ctx)


@router.get("/smart-email")
def smart_email_form(request: Request, db: Session = Depends(get_db)) -> Response:
    return _show(request, db, None)


@router.post("/smart-email")
async def smart_email_start(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    v = {k: str(form.get(k, "")).strip() for k in ("text", "email", "role")}
    if not rate_limiter.hit(f"smart-email:{client_ip(request)}", 30, 600):
        return _show(request, db, None, v=v, error="Too many Smart Emails in a short time. Wait a few minutes.")
    try:
        job = se.start(v["text"], v["email"], v["role"], actor=request.state.user.username, ip=client_ip(request))
    except ResearchError as exc:
        return _show(request, db, None, v=v, error=str(exc))
    return _show(request, db, job)


@router.get("/smart-email/{job_id}")
def smart_email_status(job_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    return _show(request, db, _job(job_id))


@router.post("/smart-email/{job_id}/rewrite")
def smart_email_rewrite(job_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    return _show(request, db, se.rewrite(_job(job_id).id))


@router.post("/smart-email/{job_id}/queue")
async def smart_email_queue(job_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    job = _job(job_id)
    form = await request.form()
    to, subject, body = (str(form.get(k, "")) for k in ("to", "subject", "body"))
    action = str(form.get("action", "send"))
    se.queue(db, job, to, subject, body, send=action == "send")
    return _show(request, db, job)


@router.post("/smart-email/{job_id}/cancel")
def smart_email_cancel(job_id: str) -> JSONResponse:
    return JSONResponse({"ok": se.cancel(_job(job_id).id)})


@router.post("/smart-email/{job_id}/send-now")
def smart_email_send_now(job_id: str) -> JSONResponse:
    return JSONResponse({"ok": se.send_now(_job(job_id).id)})


@router.get("/notifications")
def notifications_feed() -> JSONResponse:
    return JSONResponse({"items": se.notifications()}, headers={"Cache-Control": "no-store"})


@router.post("/notifications/{job_id}/dismiss")
def notifications_dismiss(job_id: str) -> JSONResponse:
    return JSONResponse({"ok": se.dismiss(job_id)})
