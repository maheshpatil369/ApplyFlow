"""Sources: compliant adapters, health dashboard, pause/resume, run now."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, get_db
from app.deps import client_ip, csrf_protect, flash, redirect, render, require_user
from app.models import JobSource, SourceRun
from app.services.common import audit
from app.services.discovery import run_source
from app.sources.base import all_adapters, get_adapter

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/sources")
def source_list(request: Request, db: Session = Depends(get_db)) -> Response:
    sources = db.scalars(select(JobSource).where(JobSource.adapter_type != "manual").order_by(JobSource.name)).all()
    return render(request, db, "sources/list.html", {"sources": sources, "adapters": all_adapters(), "nav": "sources"})


@router.get("/sources/new")
def source_new(request: Request, type: str = "greenhouse", db: Session = Depends(get_db)) -> Response:
    try:
        adapter = get_adapter(type)
    except KeyError as exc:
        raise HTTPException(404, "Unknown adapter") from exc
    return render(request, db, "sources/new.html", {"adapter": adapter, "adapters": all_adapters(), "nav": "sources"})


@router.post("/sources")
async def source_create(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    try:
        adapter = get_adapter(str(form.get("adapter_type", "")))
    except KeyError as exc:
        raise HTTPException(400, "Unknown adapter") from exc
    if adapter.kind == "manual":
        raise HTTPException(400, "Manual sources are created automatically")
    config = {f.name: str(form.get(f.name, "")).strip() for f in adapter.config_fields}
    config = {k: v for k, v in config.items() if v}
    errors = adapter.validate_config(config)
    if not form.get("terms_ack"):
        errors.append("Confirm that you reviewed the source's terms.")
    if errors:
        for e in errors:
            flash(request, e, "error")
        return redirect(f"/sources/new?type={adapter.adapter_type}")
    url = adapter.build_url(config)
    name = str(form.get("name", "")).strip() or config.get("company_name") or url
    src = JobSource(
        name=name[:200],
        adapter_type=adapter.adapter_type,
        source_url=url[:1000],
        config=config,
        rate_limit_seconds=adapter.default_rate_limit,
        terms_notes=adapter.terms_notes,
        robots_policy="checked each run" if adapter.requires_robots else "n/a (documented public API)",
    )
    db.add(src)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        flash(request, "That source already exists.", "warning")
        return redirect("/sources")
    audit(db, "source.created", "source", src.id, actor=request.state.user.username, adapter=adapter.adapter_type)
    db.commit()
    flash(request, f"Source '{src.name}' added. Use 'Run now' to test it.", "success")
    return redirect(f"/sources/{src.id}")


def _source(db: Session, sid: int) -> JobSource:
    s = db.get(JobSource, sid)
    if s is None or s.adapter_type == "manual":
        raise HTTPException(404, "Source not found")
    return s


@router.get("/sources/{sid}")
def source_detail(sid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    s = _source(db, sid)
    runs = db.scalars(select(SourceRun).where(SourceRun.source_id == s.id).order_by(SourceRun.started_at.desc()).limit(30)).all()
    return render(request, db, "sources/detail.html", {"s": s, "runs": runs, "adapter": get_adapter(s.adapter_type), "nav": "sources"})


@router.post("/sources/{sid}")
async def source_update(sid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    s = _source(db, sid)
    form = await request.form()
    action = str(form.get("action", "save"))
    if action == "pause":
        s.paused, s.pause_reason = True, "Paused by you"
    elif action == "resume":
        if s.robots_policy == "disallowed":
            flash(request, "robots.txt disallows this source; it cannot be resumed. Use manual import.", "error")
            return redirect(f"/sources/{s.id}")
        s.paused, s.pause_reason, s.consecutive_failures, s.next_run_at = False, "", 0, None
    elif action == "save":
        s.name = str(form.get("name", s.name)).strip()[:200] or s.name
        try:
            s.rate_limit_seconds = min(max(float(str(form.get("rate_limit_seconds", s.rate_limit_seconds))), 1.0), 120.0)
            s.timeout_seconds = min(max(float(str(form.get("timeout_seconds", s.timeout_seconds))), 5.0), 120.0)
        except ValueError:
            flash(request, "Rate limit and timeout must be numbers.", "error")
    audit(db, f"source.{action}", "source", s.id, actor=request.state.user.username, ip=client_ip(request))
    db.commit()
    flash(request, "Source updated.", "success")
    return redirect(f"/sources/{s.id}")


def _run_one(source_id: int) -> None:
    with SessionLocal() as db:
        s = db.get(JobSource, source_id)
        if s is not None:
            run_source(db, s, trigger="manual", discovery_hour=get_settings().discovery_hour)


@router.post("/sources/{sid}/run")
def source_run(sid: int, request: Request, background: BackgroundTasks, db: Session = Depends(get_db)) -> Response:
    s = _source(db, sid)
    if s.paused:
        flash(request, "Resume the source before running it.", "warning")
        return redirect(f"/sources/{s.id}")
    background.add_task(_run_one, s.id)
    flash(request, "Run started. Refresh in a few seconds to see results.", "info")
    return redirect(f"/sources/{s.id}")


@router.post("/sources/{sid}/delete")
def source_delete(sid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    s = _source(db, sid)
    db.delete(s)
    audit(db, "source.deleted", "source", sid, actor=request.state.user.username)
    db.commit()
    flash(request, "Source deleted. Jobs already discovered were kept.", "success")
    return redirect("/sources")
