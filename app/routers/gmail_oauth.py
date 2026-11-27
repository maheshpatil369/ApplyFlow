"""Gmail connect / callback / disconnect."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import client_ip, csrf_protect, flash, redirect, require_user
from app.security import rate_limiter
from app.services.common import audit
from app.services.gmail import GmailError, disconnect, exchange_code, start_authorization, validate_state

router = APIRouter(dependencies=[Depends(require_user)])


@router.post("/gmail/connect", dependencies=[Depends(csrf_protect)])
def gmail_connect(request: Request) -> Response:
    if not rate_limiter.hit(f"oauth:{client_ip(request)}", 10, 600):
        flash(request, "Too many connection attempts; wait a few minutes.", "error")
        return redirect("/settings#gmail")
    try:
        url = start_authorization(request.session)
    except GmailError as exc:
        flash(request, str(exc), "error")
        return redirect("/settings#gmail")
    return RedirectResponse(url, status_code=303)


@router.get("/gmail/callback")
def gmail_callback(request: Request, state: str = "", code: str = "", error: str = "", db: Session = Depends(get_db)) -> Response:
    if not rate_limiter.hit(f"oauth-cb:{client_ip(request)}", 10, 600):
        flash(request, "Too many OAuth callbacks; wait a few minutes.", "error")
        return redirect("/settings#gmail")
    try:
        verifier = validate_state(request.session, state)
    except GmailError as exc:
        audit(db, "gmail.oauth_state_rejected", ip=client_ip(request))
        db.commit()
        flash(request, str(exc), "error")
        return redirect("/settings#gmail")
    if error or not code:
        flash(request, f"Google did not authorize access ({error or 'no code'}).", "error")
        return redirect("/settings#gmail")
    try:
        st = exchange_code(db, code, verifier)
    except GmailError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect("/settings#gmail")
    audit(db, "gmail.connected", actor=request.state.user.username, ip=client_ip(request), account=st.email_address, scopes=st.scopes)
    db.commit()
    from app.services.common import get_profile

    mode = get_profile(db).send_mode
    mode_note = f" Current sending mode: {mode.replace('_', ' ')}." if mode else ""
    flash(request, f"Connected Gmail account {st.email_address}.{mode_note}", "success")
    return redirect("/settings#gmail")


@router.post("/gmail/disconnect", dependencies=[Depends(csrf_protect)])
def gmail_disconnect(request: Request, db: Session = Depends(get_db)) -> Response:
    disconnect(db)
    audit(db, "gmail.disconnected", actor=request.state.user.username, ip=client_ip(request))
    db.commit()
    flash(request, "Gmail disconnected and tokens deleted (revocation requested from Google).", "success")
    return redirect("/settings#gmail")
