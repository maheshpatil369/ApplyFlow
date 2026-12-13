"""Offline sync: the browser keeps a copy of your data (IndexedDB) and queues changes made offline.

* ``GET /api/sync/snapshot`` — companies, applications and reminders for the offline copy.
* ``POST /api/sync/push`` — queued changes. Every op carries a browser-made ``op_id``; replaying an op returns the
  stored result, so a flaky connection never applies a change twice. Records created offline carry a
  ``client_uuid`` and are matched against existing records (same company name, same company + job title), so the
  same thing added on two devices is merged instead of duplicated. For edits the browser sends the value it
  started from; if the server value changed meanwhile, the server value is kept and the op is reported as a
  conflict with both values, so nothing is silently lost.

Only data entry is synced. Nothing here sends email or submits anything to another site.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.deps import csrf_protect, require_user
from app.models import APPLICATION_STAGES, REMINDER_KINDS, Application, Company, Reminder, SyncOp
from app.services import normalize as nz
from app.services.common import add_event, audit, local_to_utc, set_stage
from app.services.company_import import find_duplicate_application
from app.services.directory import get_or_add_company, match_company

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])

MAX_OPS = 200
UUID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")
COMPANY_FIELDS = {"city": 300, "industry": 200, "company_type": 100, "notes": 5000}


class OpError(ValueError):
    pass


def _iso(d: datetime | date | None) -> str | None:
    return d.isoformat() if d else None


def company_row(c: Company) -> dict[str, Any]:
    return {
        "id": c.id,
        "uuid": c.client_uuid,
        "name": c.name,
        "city": c.city,
        "country": c.country,
        "industry": c.industry,
        "company_type": c.company_type,
        "website_url": c.website_url or (f"https://{c.domain}" if c.domain else ""),
        "careers_url": c.careers_url,
        "linkedin_url": c.linkedin_url,
        "status": c.status,
        "fit_priority": c.fit_priority,
        "required_skills": c.required_skills[:600],
        "roles_of_interest": c.roles_of_interest[:600],
        "remote_policy": c.remote_policy,
        "notes": c.notes,
        "updated_at": _iso(c.updated_at),
    }


def app_row(a: Application) -> dict[str, Any]:
    return {
        "id": a.id,
        "uuid": a.client_uuid,
        "company": a.company,
        "company_id": a.company_id,
        "job_title": a.job_title,
        "stage": a.stage,
        "job_url": a.job_url,
        "deadline": _iso(a.deadline),
        "notes": a.notes,
        "applied_on": _iso(a.portal_applied_at),
        "next_followup_on": _iso(a.next_followup_on),
        "email_status": a.email_status,
        "updated_at": _iso(a.updated_at),
        "created_at": _iso(a.created_at),
    }


def reminder_row(r: Reminder) -> dict[str, Any]:
    return {
        "id": r.id,
        "uuid": r.client_uuid,
        "title": r.title,
        "kind": r.kind,
        "due_at": _iso(r.due_at),
        "application_id": r.application_id,
        "company_id": r.company_id,
        "done": r.done_at is not None,
    }


def data_version(db: Session) -> str:
    """Changes whenever a synced record is added, edited or removed; pages carry it so the offline copy refreshes."""
    from sqlalchemy import func

    parts = []
    for model in (Company, Application, Reminder):
        n, last = db.execute(select(func.count(model.id), func.max(model.updated_at))).one()
        parts.append(f"{n}:{last.isoformat() if last else ''}")
    return "|".join(parts)


@router.get("/api/sync/snapshot")
def snapshot(db: Session = Depends(get_db)) -> JSONResponse:
    return JSONResponse(
        {
            "generated_at": utcnow().isoformat(),
            "version": data_version(db),
            "stages": list(APPLICATION_STAGES),
            "companies": [company_row(c) for c in db.scalars(select(Company).order_by(Company.name))],
            "applications": [app_row(a) for a in db.scalars(select(Application).order_by(Application.updated_at.desc()))],
            "reminders": [reminder_row(r) for r in db.scalars(select(Reminder).where(Reminder.done_at.is_(None)))],
        },
        headers={"Cache-Control": "no-store"},
    )


def _text(data: dict[str, Any], key: str, limit: int) -> str:
    v = data.get(key, "")
    return nz.collapse_ws(str(v))[:limit] if key != "notes" else str(v).strip()[:limit]


def _uuid(op: dict[str, Any]) -> str | None:
    u = str(op.get("client_uuid") or "")
    if not u:
        return None
    if not UUID_RE.match(u):
        raise OpError("invalid client_uuid")
    return u


def _find_app(db: Session, op: dict[str, Any]) -> Application:
    a = None
    if op.get("entity_id"):
        a = db.get(Application, int(op["entity_id"]))
    elif op.get("client_uuid"):
        a = db.scalar(select(Application).where(Application.client_uuid == _uuid(op)))
    if a is None:
        raise OpError("application not found (deleted on the server?)")
    return a


def _company_create(db: Session, op: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    data, uuid = op.get("data") or {}, _uuid(op)
    name = _text(data, "name", 200)
    if not name:
        raise OpError("company name is required")
    if uuid and (c := db.scalar(select(Company).where(Company.client_uuid == uuid))):
        return "merged", {"id": c.id}
    existing = match_company(db, name)
    c = existing or get_or_add_company(db, name)
    for url_key in ("website_url", "careers_url"):
        url = str(data.get(url_key) or "").strip()
        if url and nz.is_http_url(url) and not getattr(c, url_key):
            setattr(c, url_key, url[:500])
    for k, limit in COMPANY_FIELDS.items():
        v = _text(data, k, limit)
        if v and not getattr(c, k):  # never overwrite what the server already has
            setattr(c, k, v)
    if existing is None and uuid:
        c.client_uuid = uuid
    db.flush()
    return ("merged" if existing else "applied"), {"id": c.id}


def _app_create(db: Session, op: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    data, uuid = op.get("data") or {}, _uuid(op)
    company, title = _text(data, "company", 200), _text(data, "job_title", 300)
    if not company or not title:
        raise OpError("company and job title are required")
    if uuid and (a := db.scalar(select(Application).where(Application.client_uuid == uuid))):
        return "merged", {"id": a.id}
    co = None
    if data.get("company_id"):
        co = db.get(Company, int(data["company_id"]))
    if co is None and data.get("company_uuid"):
        co = db.scalar(select(Company).where(Company.client_uuid == str(data["company_uuid"])))
    co = co or get_or_add_company(db, company)
    dup = find_duplicate_application(db, co.name, title, co.id)
    notes = _text(data, "notes", 5000)
    if dup is not None:
        if notes and notes not in dup.notes:
            dup.notes = (dup.notes + "\n\n" + notes).strip()[:5000]
            add_event(db, dup, "note", "Notes added from an offline entry")
        return "merged", {"id": dup.id, "message": f"Already tracked ({dup.stage}); merged into the existing record."}
    stage = str(data.get("stage") or "Interested")
    url = str(data.get("job_url") or "").strip()
    a = Application(
        company=co.name,
        company_id=co.id,
        job_title=title,
        notes=notes,
        client_uuid=uuid,
        stage=stage if stage in APPLICATION_STAGES else "Interested",
        job_url=url[:1500] if url and nz.is_http_url(url) else "",
    )
    dl = str(data.get("deadline") or "")
    if dl:
        try:
            a.deadline = date.fromisoformat(dl)
        except ValueError:
            pass
    db.add(a)
    db.flush()
    add_event(db, a, "created", f"Created offline ({a.stage}), synced")
    return "applied", {"id": a.id}


def _app_update(db: Session, op: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    a = _find_app(db, op)
    data, base = op.get("data") or {}, op.get("base") or {}
    conflicts: dict[str, dict[str, str]] = {}
    changed = False
    if "stage" in data:
        new = str(data["stage"])
        if new not in APPLICATION_STAGES:
            raise OpError(f"unknown stage {new!r}")
        if a.stage != new:
            if "stage" in base and base["stage"] != a.stage:
                conflicts["stage"] = {"yours": new, "server": a.stage}
            else:
                changed |= set_stage(db, a, new, "changed offline")
                if new == "Applied" and a.portal_applied_at is None and a.sent_at is None:
                    a.portal_applied_at = date.fromisoformat(str(data.get("changed_on"))[:10]) if data.get("changed_on") else None
    if "notes" in data:
        new_notes = str(data["notes"]).strip()[:5000]
        if new_notes != a.notes:
            if "notes" in base and str(base["notes"]).strip() != a.notes.strip():
                # Both sides edited the notes: keep the server text and append yours, so nothing is lost.
                a.notes = (a.notes + "\n\n[Offline edit]\n" + new_notes).strip()[:5000]
                conflicts["notes"] = {"yours": new_notes, "server": a.notes}
                add_event(db, a, "note", "Offline notes edit merged with newer server notes")
            else:
                a.notes = new_notes
                add_event(db, a, "note", "Notes edited offline")
            changed = True
    db.flush()
    if conflicts:
        return "conflict", {"id": a.id, "conflicts": conflicts, "record": app_row(a)}
    return ("applied" if changed else "merged"), {"id": a.id, "record": app_row(a)}


def _reminder_create(db: Session, op: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    data, uuid = op.get("data") or {}, _uuid(op)
    if uuid and (r := db.scalar(select(Reminder).where(Reminder.client_uuid == uuid))):
        return "merged", {"id": r.id}
    title, kind = _text(data, "title", 300), str(data.get("kind") or "other")
    if not title or kind not in REMINDER_KINDS:
        raise OpError("reminder needs a title and a valid type")
    try:
        due = local_to_utc(str(data.get("due_on"))[:10], str(data.get("due_time") or "09:00")[:5])
    except ValueError as exc:
        raise OpError("invalid reminder date") from exc
    aid = data.get("application_id")
    if not aid and data.get("application_uuid"):
        aid = db.scalar(select(Application.id).where(Application.client_uuid == str(data["application_uuid"])))
    app = db.get(Application, int(aid)) if aid else None
    r = Reminder(
        title=title,
        kind=kind,
        due_at=due,
        client_uuid=uuid,
        application_id=app.id if app else None,
        company_id=app.company_id if app else None,
    )
    db.add(r)
    db.flush()
    return "applied", {"id": r.id}


HANDLERS = {
    ("company", "create"): _company_create,
    ("application", "create"): _app_create,
    ("application", "update"): _app_update,
    ("reminder", "create"): _reminder_create,
}


@router.post("/api/sync/push")
async def push(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"detail": "Expected JSON"}, status_code=400)
    ops = body.get("ops") if isinstance(body, dict) else None
    if not isinstance(ops, list) or len(ops) > MAX_OPS:
        return JSONResponse({"detail": f"Send a list of at most {MAX_OPS} ops"}, status_code=400)
    results = []
    for op in ops:
        op_id = str((op or {}).get("op_id") or "") if isinstance(op, dict) else ""
        if not op_id or not UUID_RE.match(op_id):
            results.append({"op_id": op_id, "status": "rejected", "error": "missing op_id"})
            continue
        done = db.get(SyncOp, op_id)
        if done is not None:  # replay: same answer, nothing applied twice
            results.append({"op_id": op_id, "status": done.status, **done.result})
            continue
        key = (str(op.get("entity")), str(op.get("action")))
        handler = HANDLERS.get(key)
        sp = db.begin_nested()
        try:
            if handler is None:
                raise OpError("unsupported change")
            status, result = handler(db, op)
            sp.commit()
        except (OpError, ValueError, TypeError, IntegrityError) as exc:
            sp.rollback()
            status, result = "rejected", {"error": str(exc)[:300] if isinstance(exc, OpError) else "invalid data"}
        db.add(SyncOp(op_id=op_id, entity=key[0][:20], action=key[1][:20], entity_id=result.get("id"), status=status, result=result))
        db.commit()
        results.append({"op_id": op_id, "status": status, **result})
    if any(r["status"] in ("applied", "merged", "conflict") for r in results):
        audit(
            db,
            "sync.pushed",
            "sync",
            "",
            actor=request.state.user.username,
            applied=sum(r["status"] == "applied" for r in results),
            conflicts=sum(r["status"] == "conflict" for r in results),
        )
        db.commit()
    return JSONResponse({"results": results})
