"""Sources: compliant adapters, health dashboard, pause/resume, run now."""

from __future__ import annotations

from urllib.parse import quote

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
    name = str(form.get("name", "")).strip()
    src = _create_source(db, adapter.adapter_type, config, name, request.state.user.username)
    if src is None:
        flash(request, "That source already exists.", "warning")
        return redirect("/sources")
    flash(request, f"Source '{src.name}' added. Use 'Run now' to test it.", "success")
    return redirect(f"/sources/{src.id}")


def _create_source(db: Session, adapter_type: str, config: dict, name: str, actor: str) -> JobSource | None:
    """Create and commit a JobSource; ``None`` when the same adapter+URL already exists."""
    adapter = get_adapter(adapter_type)
    url = adapter.build_url(config)
    src = JobSource(
        name=(name or config.get("company_name") or url)[:200],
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
        return None
    audit(db, "source.created", "source", src.id, actor=actor, adapter=adapter.adapter_type)
    db.commit()
    return src


def ensure_company(db: Session, name: str, careers_url: str = "") -> None:
    from app.services.company_research import find_or_create_company

    company = find_or_create_company(db, name, None)
    if careers_url and not company.careers_url:
        company.careers_url = careers_url[:1500]


@router.get("/sources/directory")
def source_directory(request: Request, q: str = "", db: Session = Depends(get_db)) -> Response:
    from app.sources.detect import search_directory

    watched = {(s.adapter_type, s.source_url) for s in db.scalars(select(JobSource)).all()}
    rows = []
    for c in search_directory(q[:100]):
        srcs = c.sources()
        is_watched = bool(srcs) and all((t, get_adapter(t).build_url(cfg)) in watched for t, cfg in srcs)
        rows.append({"c": c, "platforms": sorted({t for t, _ in srcs}), "watched": is_watched})
    return render(request, db, "sources/directory.html", {"rows": rows, "q": q, "nav": "sources"})


@router.post("/sources/directory")
async def source_directory_add(request: Request, db: Session = Depends(get_db)) -> Response:
    """Watch one or more directory companies (one JobSource per job board)."""
    from app.sources.detect import find_in_directory

    form = await request.form()
    names = [str(n) for n in form.getlist("name")][:50]
    added, skipped, unreadable = 0, 0, []
    for n in names:
        c = find_in_directory(n)
        if c is None:
            continue
        ensure_company(db, c.name, careers_url=c.careers_url)
        if not c.sources():
            unreadable.append(c.name)
            continue
        for t, cfg in c.sources():
            if _create_source(
                db, t, cfg, c.name if len(c.urls) == 1 else f"{c.name} ({cfg.get('careers_url', t)})", request.state.user.username
            ):
                added += 1
            else:
                skipped += 1
    db.commit()
    if added:
        flash(
            request,
            f"Watching {added} new job board{'s' if added != 1 else ''}. They run with the next discovery, or use Run now.",
            "success",
        )
    if skipped:
        flash(request, f"{skipped} job board{'s were' if skipped != 1 else ' was'} already watched.", "info")
    if unreadable:
        flash(
            request,
            f"No readable job board for {', '.join(unreadable)}; the company was added so you still get "
            "its careers link and referral searches.",
            "warning",
        )
    q = str(form.get("q") or "")[:100]
    return redirect("/sources/directory" + (f"?q={quote(q)}" if q else ""), request)


@router.post("/sources/from-link")
async def source_from_link(request: Request, db: Session = Depends(get_db)) -> Response:
    """Paste any job / careers link; the job board behind it is detected (Job Alert's ``add --url``)."""
    from app.sources.detect import detect_source

    form = await request.form()
    url = str(form.get("url", "")).strip()[:1000]
    company = str(form.get("company_name", "")).strip()[:200]
    try:
        adapter_type, config = detect_source(url, company)
    except ValueError as exc:
        flash(request, str(exc), "error")
        return redirect("/sources")
    errors = get_adapter(adapter_type).validate_config(config)
    if errors:
        for e in errors:
            flash(request, e, "error")
        return redirect("/sources")
    if company:
        ensure_company(db, company, careers_url=url)
        db.commit()
    src = _create_source(db, adapter_type, config, company, request.state.user.username)
    if src is None:
        flash(request, "That job board is already watched.", "info")
        return redirect("/sources")
    flash(request, f"Detected a {get_adapter(adapter_type).label} job board. Source '{src.name}' added; use Run now to test it.", "success")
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
