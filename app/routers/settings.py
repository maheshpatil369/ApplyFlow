"""Settings & Security: profile, preferences, sending, Gmail, password, TOTP, backup, export, deletion."""

from __future__ import annotations

from urllib.parse import urlencode

import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db, utcnow
from app.deps import client_ip, csrf_protect, flash, form_bool, form_int, is_htmx, redirect, render, require_user, safe_back
from app.models import EXPERIENCE_LEVELS, SEND_MODES, WORK_MODES, AppRelease, AuditLog
from app.routers.overview import apply_profile_form
from app.security import decrypt, encrypt, hash_password, password_problems, verify_password
from app.services import audit_log
from app.services.audit_log import AuditFilter
from app.services.backup import BackupError, create_backup, restore_backup, wipe
from app.services.common import audit, get_gmail_state, get_profile
from app.services.discovery import rescore_all
from app.services.exporter import dataset, to_csv, to_xlsx
from app.services.gmail import SCOPE_COMPOSE, SCOPE_READONLY, SCOPE_SEND, is_connected
from app.services.release import version_label
from app.services.skills import ROLE_PATTERNS

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


def _audit_context(db: Session, f: AuditFilter) -> dict:
    rows, total, pages = audit_log.search(db, f)
    return {
        "audit_rows": rows,
        "audit_total": total,
        "audit_pages": pages,
        "audit_filter": f,
        "audit_kinds": audit_log.kinds(db),
        "audit_actors": audit_log.actors(db),
        "audit_all": int(db.scalar(select(func.count(AuditLog.id))) or 0),
        "audit_link": audit_log.entity_link,
        "audit_category": audit_log.category_label,
        "audit_page_size": audit_log.PAGE_SIZE,
    }


@router.get("/settings/audit")
def settings_audit(request: Request, db: Session = Depends(get_db)) -> Response:
    """Live search/filter/paging of the audit log (HTMX fragment); opened directly it goes to the Settings page."""
    f = AuditFilter.from_params(request.query_params)
    if not is_htmx(request):
        query = urlencode(f.params())
        return redirect(f"/settings{'?' + query if query else ''}#audit")
    return render(request, db, "settings/_audit.html", _audit_context(db, f))


@router.get("/settings/audit.csv")
def settings_audit_csv(request: Request, db: Session = Depends(get_db)) -> Response:
    """Download every entry matching the current search and filters."""
    f = AuditFilter.from_params(request.query_params)
    rows = audit_log.all_matching(db, f)
    headers = ["When (UTC)", "Type", "Action", "Who", "Item", "Item id", "Details", "IP"]
    data = [
        [
            a.at.isoformat(sep=" ", timespec="seconds"),
            audit_log.category_label(a.action),
            a.action,
            a.actor,
            a.entity_type,
            a.entity_id,
            "; ".join(f"{k}={v}" for k, v in (a.detail or {}).items()),
            a.ip,
        ]
        for a in rows
    ]
    audit(db, "data.exported", actor=request.state.user.username, ip=client_ip(request), dataset="audit_log", rows=len(rows))
    db.commit()
    return Response(
        to_csv(headers, data),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="applyflow-audit-log-{utcnow():%Y%m%d}.csv"'},
    )


@router.get("/settings")
def settings_page(request: Request, db: Session = Depends(get_db)) -> Response:
    settings = get_settings()
    totp_uri = ""
    pending = request.session.get("totp_pending")
    if pending:
        totp_uri = pyotp.TOTP(pending).provisioning_uri(name=request.state.user.username, issuer_name="ApplyFlow")
    return render(
        request,
        db,
        "settings/index.html",
        {
            "all_roles": list(ROLE_PATTERNS),
            "levels": EXPERIENCE_LEVELS,
            "modes": WORK_MODES,
            "send_modes": SEND_MODES,
            "gmail": get_gmail_state(db),
            "gmail_configured": settings.gmail_configured,
            "redirect_uri": settings.oauth_redirect_uri,
            "scope_compose": SCOPE_COMPOSE,
            "scope_send": SCOPE_SEND,
            "scope_readonly": SCOPE_READONLY,
            **_audit_context(db, AuditFilter.from_params(request.query_params)),
            "totp_pending": pending,
            "totp_uri": totp_uri,
            "releases": db.scalars(select(AppRelease).order_by(AppRelease.number.desc()).limit(10)).all(),
            "version_label": version_label,
            "nav": "settings",
        },
    )


@router.post("/settings/profile")
async def settings_profile(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    profile = get_profile(db)
    section = str(form.get("section", "about"))
    if section not in ("about", "roles", "locations", "skills"):
        raise HTTPException(400, "Unknown section")
    errors = apply_profile_form(profile, form, section)
    if errors:
        db.rollback()
        for e in errors:
            flash(request, e, "error")
        return redirect("/settings")
    db.commit()
    if section != "about":
        n = rescore_all(db, profile)
        flash(request, f"Preferences saved; re-scored {n} active jobs.", "success")
    else:
        flash(request, "Profile saved.", "success")
    return redirect("/settings")


@router.post("/settings/sending")
async def settings_sending(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    profile = get_profile(db)
    mode = str(form.get("send_mode", profile.send_mode))
    if mode not in SEND_MODES:
        raise HTTPException(400, "Invalid mode")
    if mode == "live" and profile.send_mode != "live":
        if not form_bool(form, "live_ack"):
            flash(request, "To enable live sending, tick the acknowledgement box.", "error")
            return redirect("/settings#sending")
        if not is_connected(db):
            flash(request, "Connect Gmail before enabling live sending.", "error")
            return redirect("/settings#sending")
    profile.send_mode = mode
    profile.daily_send_cap = min(max(form_int(form, "daily_send_cap", 10) or 10, 1), 50)
    profile.recontact_cooldown_days = min(max(form_int(form, "recontact_cooldown_days", 30) or 30, 7), 365)
    profile.max_followups_per_application = min(max(form_int(form, "max_followups_per_application", 1) or 1, 1), 2)
    profile.followup_default_days = min(max(form_int(form, "followup_default_days", 5) or 5, 1), 7)
    profile.include_opt_out_line = form_bool(form, "include_opt_out_line")
    audit(db, "settings.sending", actor=request.state.user.username, ip=client_ip(request), mode=mode, cap=profile.daily_send_cap)
    db.commit()
    flash(request, f"Sending settings saved (mode: {mode.replace('_', ' ')}).", "success")
    return redirect("/settings#sending")


@router.post("/settings/resume-check")
async def settings_resume_check(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    mode = str(form.get("resume_check_mode", "strict"))
    if mode not in ("strict", "approve_all"):
        raise HTTPException(400, "Invalid resume check mode")
    profile = get_profile(db)
    profile.resume_check_mode = mode
    note = ""
    if mode == "approve_all":
        from app.services.drafts import auto_resolve_resume_choices

        n = auto_resolve_resume_choices(db)
        note = f" {n} waiting email(s) now use their best-matching resume." if n else ""
    audit(db, "settings.resume_check", actor=request.state.user.username, ip=client_ip(request), mode=mode)
    db.commit()
    label = (
        "Approve all — the best-matching resume is used automatically."
        if mode == "approve_all"
        else "Match strictly — you choose when matching is unsure."
    )
    flash(request, f"Resume check: {label}{note}", "success")
    return redirect(safe_back(form.get("back"), "/settings#resume-check"))


@router.post("/settings/automation")
async def settings_automation(request: Request, db: Session = Depends(get_db)) -> Response:
    """Global campaign-automation switch and emergency stop. Never switched on implicitly."""
    form = await request.form()
    profile = get_profile(db)
    action = str(form.get("action", ""))
    actor, ip = request.state.user.username, client_ip(request)
    if action == "enable":
        if not form_bool(form, "automation_ack"):
            flash(request, "Tick the acknowledgement to enable campaign automation.", "error")
            return redirect("/settings#automation")
        profile.automation_opt_in = True
        msg = "Campaign automation enabled. Nothing is sent until you approve and activate a specific campaign."
    elif action == "disable":
        profile.automation_opt_in = False
        from app.models import OutreachCampaign
        from app.services.campaigns import pause

        for c in db.scalars(
            select(OutreachCampaign).where(OutreachCampaign.status == "active", OutreachCampaign.automation_enabled.is_(True))
        ).all():
            pause(db, c, "Paused: campaign automation was turned off in Settings", actor=actor)
        msg = "Campaign automation disabled; active campaigns were paused."
    elif action == "emergency_stop":
        profile.automation_emergency_stop = True
        msg = "Emergency stop is ON. No automated email will be sent until you release it."
    elif action == "release_stop":
        profile.automation_emergency_stop = False
        msg = "Emergency stop released. Active campaigns continue on their schedule."
    else:
        raise HTTPException(400, "Unknown action")
    audit(db, f"automation.{action}", actor=actor, ip=ip)
    db.commit()
    flash(request, msg, "warning" if action == "emergency_stop" else "success")
    return redirect(safe_back(form.get("back"), "/settings#automation"))


@router.post("/settings/send-mode")
async def settings_send_mode(request: Request, db: Session = Depends(get_db)) -> Response:
    """Header toggle: Live ON (real recipients) / OFF (Draft mode: approvals create Gmail drafts, nothing is sent).

    Turning Live ON is confirmed in the browser first and needs a connected Gmail account. Test mode (send to
    yourself) stays available in Settings -> Sending; the toggle treats it as "Live OFF".
    """
    form = await request.form()
    mode = str(form.get("mode", ""))
    if mode not in ("live", "draft_only"):
        raise HTTPException(400, "Invalid mode")
    back = safe_back(form.get("back"), "/settings#sending")
    profile = get_profile(db)
    if mode == profile.send_mode:
        return redirect(back)
    if mode == "live" and not is_connected(db):
        flash(request, "Connect Gmail first (Settings → Gmail) before turning Live mode on.", "error")
        return redirect(back)
    old = profile.send_mode
    profile.send_mode = mode
    audit(db, "settings.send_mode_toggle", actor=request.state.user.username, ip=client_ip(request), old=old, new=mode)
    db.commit()
    if mode == "live":
        flash(request, "Live mode is ON — approved emails are sent to real recipients.", "warning")
    else:
        flash(
            request,
            "Live mode is OFF — Draft mode: approving creates Gmail drafts and nothing is sent. Automated campaigns wait.",
            "success",
        )
    return redirect(back)


@router.post("/settings/password")
async def settings_password(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    user = request.state.user
    if not verify_password(user.password_hash, str(form.get("current", ""))):
        flash(request, "Current password is incorrect.", "error")
        return redirect("/settings#security")
    new = str(form.get("new", ""))
    problems = password_problems(new) + ([] if new == str(form.get("new2", "")) else ["Passwords do not match."])
    if problems:
        flash(request, " ".join(problems), "error")
        return redirect("/settings#security")
    user.password_hash = hash_password(new)
    user.session_version += 1
    audit(db, "auth.password_changed", "user", user.id, actor=user.username, ip=client_ip(request))
    db.commit()
    request.session.clear()
    return redirect("/login")


@router.post("/settings/sessions/revoke")
def settings_revoke(request: Request, db: Session = Depends(get_db)) -> Response:
    user = request.state.user
    user.session_version += 1
    audit(db, "auth.sessions_revoked", "user", user.id, actor=user.username, ip=client_ip(request))
    db.commit()
    request.session.clear()
    return redirect("/login")


@router.post("/settings/totp/start")
def totp_start(request: Request) -> Response:
    request.session["totp_pending"] = pyotp.random_base32()
    return redirect("/settings#security")


@router.post("/settings/totp/confirm")
async def totp_confirm(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    secret = request.session.get("totp_pending")
    if not secret or not pyotp.TOTP(secret).verify(str(form.get("code", "")).replace(" ", ""), valid_window=1):
        flash(request, "Code did not match. Try again.", "error")
        return redirect("/settings#security")
    user = request.state.user
    user.totp_secret_enc = encrypt(secret)
    user.totp_enabled = True
    request.session.pop("totp_pending", None)
    audit(db, "auth.totp_enabled", "user", user.id, actor=user.username, ip=client_ip(request))
    db.commit()
    flash(request, "Two-factor authentication enabled.", "success")
    return redirect("/settings#security")


@router.post("/settings/totp/disable")
async def totp_disable(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    user = request.state.user
    if not user.totp_enabled:
        return redirect("/settings#security")
    if not pyotp.TOTP(decrypt(user.totp_secret_enc or "")).verify(str(form.get("code", "")).replace(" ", ""), valid_window=1):
        flash(request, "Code did not match.", "error")
        return redirect("/settings#security")
    user.totp_enabled = False
    user.totp_secret_enc = None
    audit(db, "auth.totp_disabled", "user", user.id, actor=user.username, ip=client_ip(request))
    db.commit()
    flash(request, "Two-factor authentication disabled.", "success")
    return redirect("/settings#security")


@router.get("/settings/backup")
def settings_backup(request: Request, db: Session = Depends(get_db)) -> Response:
    blob = create_backup(db)
    audit(db, "data.backup_downloaded", actor=request.state.user.username, ip=client_ip(request), size=len(blob))
    db.commit()
    name = f"applyflow-backup-{utcnow():%Y%m%d-%H%M%S}.zip"
    return Response(blob, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/settings/restore")
async def settings_restore(request: Request, file: UploadFile, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    if str(form.get("confirm", "")) != "RESTORE":
        flash(request, "Type RESTORE to confirm. Restoring replaces all current data.", "error")
        return redirect("/settings#data")
    try:
        counts = restore_backup(db, await file.read())
    except BackupError as exc:
        flash(request, f"Restore failed: {exc}", "error")
        return redirect("/settings#data")
    audit(db, "data.restored", actor=request.state.user.username, ip=client_ip(request), rows=sum(counts.values()))
    db.commit()
    flash(request, f"Restored {sum(counts.values())} rows. Reconnect Gmail (tokens are never included in backups).", "success")
    return redirect("/settings#data")


@router.get("/export/{name}.{fmt}")
def export(name: str, fmt: str, request: Request, db: Session = Depends(get_db)) -> Response:
    if name not in ("jobs", "contacts", "applications", "analytics") or fmt not in ("csv", "xlsx"):
        raise HTTPException(404, "Unknown export")
    headers, rows = dataset(db, name)
    stamp = f"{utcnow():%Y%m%d}"
    audit(db, "data.exported", actor=request.state.user.username, ip=client_ip(request), dataset=name, fmt=fmt)
    db.commit()
    if fmt == "csv":
        return Response(
            to_csv(headers, rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="applyflow-{name}-{stamp}.csv"'},
        )
    return Response(
        to_xlsx(headers, rows, name),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="applyflow-{name}-{stamp}.xlsx"'},
    )


@router.post("/settings/delete-data")
async def settings_delete(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    scope = str(form.get("scope", ""))
    if str(form.get("confirm", "")) != "DELETE" or scope not in ("jobs", "contacts", "everything"):
        flash(request, "Type DELETE and choose what to delete.", "error")
        return redirect("/settings#data")
    wipe(db, scope)
    audit(db, "data.deleted", actor=request.state.user.username, ip=client_ip(request), scope=scope)
    db.commit()
    flash(request, f"Deleted: {scope}.", "success")
    return redirect("/settings#data")
