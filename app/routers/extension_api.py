"""API for the Auto Apply browser extension.

Authentication is a personal token created on the Auto Apply page (``Authorization: Bearer afx_...``); only its hash
is stored. Bearer tokens are not sent automatically by browsers, so these routes don't need CSRF tokens. The
extension calls them from its own background page, which has host permission for your ApplyFlow address; web pages
can't read the responses (no CORS headers are sent).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.deps import client_ip
from app.models import ExtensionToken, Resume, User
from app.security import rate_limiter
from app.services import auto_apply as aa
from app.services.common import audit

router = APIRouter(prefix="/api/ext")


def ext_token(request: Request, db: Session = Depends(get_db)) -> ExtensionToken:
    if not rate_limiter.hit(f"ext:{client_ip(request)}", 300, 60):
        raise HTTPException(429, "Too many requests")
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    t = aa.verify_token(db, token) if token else None
    if t is None:
        if token and not rate_limiter.hit(f"ext-bad:{client_ip(request)}", 20, 600):
            raise HTTPException(429, "Too many failed attempts")
        raise HTTPException(401, "Not connected — create a new connection code on the Auto Apply page.")
    user = db.get(User, t.user_id)
    if user is None:
        raise HTTPException(401, "Account not found")
    request.state.user = user
    db.commit()  # last_used_at
    return t


def _json(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


@router.get("/me")
def me(request: Request, t: ExtensionToken = Depends(ext_token), db: Session = Depends(get_db)) -> JSONResponse:
    from app.services.common import get_profile

    p = get_profile(db)
    return _json(
        {
            "username": request.state.user.username,
            "full_name": p.full_name,
            "token_label": t.label,
            "expires_at": t.expires_at.isoformat(),
            "version": aa.data_version(db),
        }
    )


@router.get("/profile")
def profile(t: ExtensionToken = Depends(ext_token), db: Session = Depends(get_db)) -> JSONResponse:
    payload = aa.profile_payload(db)
    db.commit()  # builtin rules created on first use
    return _json(payload)


@router.get("/resumes/{rid}/file")
def resume_file(rid: int, t: ExtensionToken = Depends(ext_token), db: Session = Depends(get_db)) -> Response:
    from app.services.resumes import ResumeError, read_resume_bytes

    r = db.get(Resume, rid)
    if r is None or not r.is_active:
        raise HTTPException(404, "Resume not found")
    try:
        data = read_resume_bytes(r)
    except (ResumeError, OSError) as exc:
        raise HTTPException(404, "Resume file unavailable") from exc
    return Response(
        data,
        media_type="application/pdf",
        headers={"Cache-Control": "no-store", "X-Filename": r.attachment_filename, "X-Content-Type-Options": "nosniff"},
    )


@router.post("/resumes/recommend")
async def resume_recommend(request: Request, t: ExtensionToken = Depends(ext_token), db: Session = Depends(get_db)) -> JSONResponse:
    from app.services.resumes import all_resumes, recommend_resume
    from app.services.skills import extract_skills

    body = await _body(request)
    title = str(body.get("job_title") or "")[:300]
    text = str(body.get("job_text") or "")[:20000]
    rec = recommend_resume(all_resumes(db), title, extract_skills(f"{title}\n{text}"), text)
    default = aa.get_settings_row(db).default_resume_id
    return _json(
        {
            "recommended_id": rec.recommended_id or default,
            "requires_choice": rec.requires_choice,
            "reason": rec.reason,
            "default_id": default,
            "matches": [{"id": m.resume_id, "label": m.label, "score": m.score} for m in rec.matches],
        }
    )


@router.get("/applications/check")
def check_application(
    url: str = "", company: str = "", title: str = "", t: ExtensionToken = Depends(ext_token), db: Session = Depends(get_db)
) -> JSONResponse:
    a = aa.find_application(db, url[:1500], company[:200], title[:300])
    if a is None:
        return _json({"found": False})
    return _json(
        {
            "found": True,
            "id": a.id,
            "stage": a.stage,
            "applied": a.portal_applied_at is not None,
            "applied_on": a.portal_applied_at.isoformat() if a.portal_applied_at else None,
        }
    )


@router.post("/runs")
async def save_run(request: Request, t: ExtensionToken = Depends(ext_token), db: Session = Depends(get_db)) -> JSONResponse:
    body = await _body(request)
    try:
        run = aa.record_run(db, body)
    except aa.RunError as exc:
        db.rollback()
        return _json({"detail": str(exc)}, 400)
    if run.status == "submitted":
        audit(
            db, "autoapply.submitted", "application", run.application_id or "", actor=request.state.user.username, site=run.site, run=run.id
        )
    db.commit()
    return _json({"id": run.id, "status": run.status, "verified": run.verified, "application_id": run.application_id})


@router.post("/logout")
def logout(request: Request, t: ExtensionToken = Depends(ext_token), db: Session = Depends(get_db)) -> JSONResponse:
    t.revoked_at = utcnow()
    audit(db, "extension.disconnected", "extension_token", t.id, actor=request.state.user.username)
    db.commit()
    return _json({"ok": True})


async def _body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "Expected JSON") from exc
    if not isinstance(body, dict):
        raise HTTPException(400, "Expected a JSON object")
    return body
