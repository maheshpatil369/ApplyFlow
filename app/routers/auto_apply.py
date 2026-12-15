"""Auto Apply page: the answers the browser extension fills in, your answer rules, and extension connections."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.deps import csrf_protect, flash, redirect, render, require_user
from app.models import ANSWER_CHOICES, AnswerRule, ExtensionToken, Resume
from app.services import auto_apply as aa
from app.services import normalize as nz
from app.services.common import audit, get_profile

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/auto-apply")
def page(request: Request, db: Session = Depends(get_db)) -> Response:
    return _page(request, db)


def _page(request: Request, db: Session, new_token: str | None = None) -> Response:
    profile = get_profile(db)
    row = aa.get_settings_row(db)
    aa.ensure_builtin_rules(db)
    db.commit()
    tokens = db.scalars(select(ExtensionToken).where(ExtensionToken.revoked_at.is_(None)).order_by(ExtensionToken.created_at.desc())).all()
    return render(
        request,
        db,
        "auto_apply.html",
        {
            "p": profile,
            "data": row.data or {},
            "row": row,
            "fields": aa.SETTINGS_FIELDS,
            "sections": aa.SECTIONS,
            "rules": db.scalars(select(AnswerRule).order_by(AnswerRule.builtin.desc(), AnswerRule.id)).all(),
            "resumes": db.scalars(select(Resume).where(Resume.is_active.is_(True)).order_by(Resume.label)).all(),
            "suggestions": aa.resume_suggestions(db, profile),
            "facts": aa.resume_facts(db),
            "tokens": tokens,
            "now": utcnow(),
            "new_token": new_token,
            "runs": aa.recent_runs(db),
            "server_url": str(request.base_url).rstrip("/"),
            "nav": "auto_apply",
        },
    )


@router.post("/auto-apply")
async def save(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    values: dict[str, object] = {}
    for key in form:
        if key == "csrf_token":
            continue
        f = aa.FIELDS_BY_KEY.get(key)
        values[key] = form.getlist(key) if (f and f.kind == "list") or key == "work_modes" else form.get(key)
    # Unticked checkbox groups send nothing: the hidden "__lists" marker says which groups were on the form.
    for key in str(form.get("__lists", "")).split(","):
        if key and key not in values:
            values[key] = []
    values.pop("__lists", None)
    try:
        aa.save_settings(db, get_profile(db), values)
    except aa.SettingsError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect("/auto-apply")
    audit(db, "autoapply.settings_saved", "auto_apply", 1, actor=request.state.user.username)
    db.commit()
    flash(request, "Saved. The extension uses the new answers the next time you open it.", "success")
    return redirect("/auto-apply" + str(form.get("__anchor", ""))[:40])


@router.post("/auto-apply/use-suggestion")
async def use_suggestion(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    key = str(form.get("key", ""))
    profile = get_profile(db)
    sug = {s["key"]: s for s in aa.resume_suggestions(db, profile)}.get(key)
    if sug is None:
        flash(request, "That suggestion is no longer available.", "warning")
        return redirect("/auto-apply")
    try:
        aa.save_settings(db, profile, {key: sug["value"]})
    except aa.SettingsError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect("/auto-apply")
    db.commit()
    flash(request, f"{sug['label']} saved from your resume.", "success")
    return redirect("/auto-apply")


@router.post("/auto-apply/rules")
async def save_rules(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    for rule in db.scalars(select(AnswerRule)).all():
        a = str(form.get(f"answer_{rule.id}", rule.answer))
        if a in ANSWER_CHOICES:
            rule.answer = a
        if f"text_{rule.id}" in form:
            rule.text_value = str(form.get(f"text_{rule.id}", "")).strip()[:1000]
        if rule.answer == "text" and not rule.text_value:
            rule.answer = "ask"
    q = nz.collapse_ws(str(form.get("new_question", "")))[:300]
    if q:
        key = "custom_" + aa.slug(q)
        if db.scalar(select(AnswerRule).where(AnswerRule.key == key)) is None:
            a = str(form.get("new_answer", "ask"))
            text = str(form.get("new_text", "")).strip()[:1000]
            pats = [p for p in (nz.collapse_ws(x)[:120] for x in str(form.get("new_patterns", "")).split(";")) if p][:10]
            db.add(AnswerRule(key=key, question=q, patterns=pats, answer=a if a in ANSWER_CHOICES else "ask", text_value=text))
    db.commit()
    flash(request, "Answer rules saved.", "success")
    return redirect("/auto-apply#rules")


@router.post("/auto-apply/rules/{rid}/delete")
def delete_rule(rid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    rule = db.get(AnswerRule, rid)
    if rule is None or rule.builtin:
        raise HTTPException(404, "Rule not found")
    db.delete(rule)
    db.commit()
    return redirect("/auto-apply#rules")


@router.post("/auto-apply/connect")
async def connect(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    token = aa.create_token(db, request.state.user.id, str(form.get("label", "")) or "Chrome")
    audit(db, "extension.token_created", "extension_token", "", actor=request.state.user.username)
    db.commit()
    # Shown once, in this response only (never put in a cookie or URL).
    return _page(request, db, new_token=token)


@router.post("/auto-apply/tokens/{tid}/revoke")
def revoke(tid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    t = db.get(ExtensionToken, tid)
    if t is None:
        raise HTTPException(404, "Connection not found")
    t.revoked_at = utcnow()
    audit(db, "extension.token_revoked", "extension_token", t.id, actor=request.state.user.username)
    db.commit()
    flash(request, "Disconnected. That browser can no longer read your data.", "success")
    return redirect("/auto-apply#connect")
