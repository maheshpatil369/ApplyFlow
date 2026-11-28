"""Contact Import: CSV/XLSX/PDF upload, column mapping, preview, commit; contact management."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import client_ip, csrf_protect, flash, form_bool, redirect, render, require_user
from app.models import Contact, EmailDraft, ImportBatch
from app.services import email_utils as eu
from app.services.common import audit
from app.services.importer import (
    CONTACT_FIELDS,
    JOB_FIELDS,
    ImportFileError,
    commit_contacts,
    commit_jobs,
    load_batch_table,
    mapping_from_form,
    preview_rows,
    save_upload,
)
from app.services.normalize import is_http_url
from app.uploads import UploadTooLarge, read_upload_limited
from app.config import get_settings

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/contacts")
def contact_list(request: Request, q: str = "", filter: str = "", db: Session = Depends(get_db)) -> Response:
    stmt = select(Contact)
    if q:
        like = f"%{q[:100]}%"
        stmt = stmt.where(or_(Contact.email.ilike(like), Contact.name.ilike(like), Contact.company.ilike(like)))
    if filter == "unverified":
        stmt = stmt.where(Contact.verified.is_(False))
    elif filter == "suppressed":
        stmt = stmt.where(or_(Contact.do_not_contact.is_(True), Contact.hard_bounced.is_(True), Contact.invalid.is_(True)))
    contacts = db.scalars(stmt.order_by(Contact.created_at.desc()).limit(500)).all()
    batches = db.scalars(select(ImportBatch).order_by(ImportBatch.created_at.desc()).limit(10)).all()
    total = db.scalar(select(func.count(Contact.id))) or 0
    return render(
        request,
        db,
        "contacts/list.html",
        {"contacts": contacts, "batches": batches, "q": q, "filter": filter, "total": total, "nav": "contacts"},
    )


@router.post("/contacts/upload")
async def contact_upload(request: Request, file: UploadFile, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    kind = "jobs" if form.get("kind") == "jobs" else "contacts"
    try:
        data = await read_upload_limited(file, get_settings().max_import_mb * 1024 * 1024)
        batch = save_upload(data, file.filename or "upload.csv", kind, db)
    except UploadTooLarge:
        flash(request, f"File exceeds {get_settings().max_import_mb} MB.", "error")
        return redirect("/contacts")
    except ImportFileError as exc:
        flash(request, str(exc), "error")
        return redirect("/contacts")
    db.commit()
    return redirect(f"/imports/{batch.id}")


@router.get("/imports/{batch_id}")
def import_preview(batch_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    batch = db.get(ImportBatch, batch_id)
    if batch is None:
        raise HTTPException(404, "Import not found")
    table = None
    error = ""
    if batch.status == "preview":
        try:
            table = load_batch_table(batch)
        except ImportFileError as exc:
            error = str(exc)
    fields = CONTACT_FIELDS if batch.kind == "contacts" else JOB_FIELDS
    return render(
        request,
        db,
        "contacts/import.html",
        {
            "batch": batch,
            "table": table,
            "rows": preview_rows(table) if table else [],
            "fields": list(fields),
            "error": error,
            "nav": "contacts",
        },
    )


@router.post("/imports/{batch_id}/commit")
async def import_commit(batch_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    batch = db.get(ImportBatch, batch_id)
    if batch is None or batch.status != "preview":
        raise HTTPException(404, "Import not found or already committed")
    form = await request.form()
    mapping = mapping_from_form(form, batch.kind)
    try:
        if batch.kind == "contacts":
            src = str(form.get("default_source_url", "")).strip()
            commit_contacts(db, batch, mapping, form_bool(form, "provenance_confirmed"), src if is_http_url(src) else "")
        else:
            commit_jobs(db, batch, mapping)
    except ImportFileError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/imports/{batch.id}")
    audit(db, "import.committed", "import", batch.id, kind=batch.kind, imported=batch.imported, ip=client_ip(request))
    db.commit()
    flash(
        request,
        f"Imported {batch.imported}, skipped {batch.duplicates} duplicates and {batch.invalid} invalid rows. Nothing was sent.",
        "success",
    )
    return redirect(f"/imports/{batch.id}")


@router.post("/contacts/new")
async def contact_new(request: Request, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    email = eu.normalize_email(str(form.get("email", "")))
    if not eu.is_valid_email_syntax(email):
        flash(request, "Enter a valid email address.", "error")
        return redirect("/contacts")
    if db.scalar(select(Contact.id).where(Contact.email == email)):
        flash(request, "That contact already exists.", "warning")
        return redirect("/contacts")
    source_url = str(form.get("source_url", "")).strip()
    has_source = is_http_url(source_url)
    c = Contact(
        email=email,
        name=str(form.get("name", "")).strip()[:200],
        company=str(form.get("company", "")).strip()[:200],
        title=str(form.get("title", "")).strip()[:200],
        source_type="manual",
        source_url=source_url[:1500] if has_source else "",
        verified=has_source and form_bool(form, "published_confirmed"),
        verified_note="Added manually with public source URL" if has_source and form_bool(form, "published_confirmed") else "",
        notes=str(form.get("notes", "")).strip()[:2000],
    )
    db.add(c)
    db.commit()
    flash(
        request,
        "Contact added." + ("" if c.verified else " It stays unverified (sending disabled) until you record where it was published."),
        "success",
    )
    return redirect(f"/contacts/{c.id}")


def _contact(db: Session, cid: int) -> Contact:
    c = db.get(Contact, cid)
    if c is None:
        raise HTTPException(404, "Contact not found")
    return c


@router.get("/contacts/{cid}")
def contact_detail(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _contact(db, cid)
    drafts = db.scalars(select(EmailDraft).where(EmailDraft.contact_id == c.id).order_by(EmailDraft.created_at.desc())).all()
    return render(request, db, "contacts/detail.html", {"c": c, "drafts": drafts, "nav": "contacts"})


@router.post("/contacts/{cid}")
async def contact_update(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _contact(db, cid)
    form = await request.form()
    action = str(form.get("action", "save"))
    actor = request.state.user.username
    if action == "save":
        c.name = str(form.get("name", "")).strip()[:200]
        c.company = str(form.get("company", "")).strip()[:200]
        c.title = str(form.get("title", "")).strip()[:200]
        c.notes = str(form.get("notes", "")).strip()[:2000]
    elif action == "verify":
        src = str(form.get("source_url", "")).strip()
        if not is_http_url(src):
            flash(request, "Provide the public URL where this address is published.", "error")
            return redirect(f"/contacts/{c.id}")
        c.source_url = src[:1500]
        c.verified = True
        c.verified_note = str(form.get("verified_note", "")).strip()[:300] or "Provenance recorded by you"
        audit(db, "contact.verified", "contact", c.id, actor=actor, source=src[:200])
    elif action == "unverify":
        c.verified = False
        c.verified_note = ""
    elif action == "dnc":
        c.do_not_contact = True
        c.dnc_reason = str(form.get("dnc_reason", "")).strip()[:300] or "Marked by you"
        audit(db, "contact.dnc", "contact", c.id, actor=actor)
    elif action == "undnc":
        c.do_not_contact = False
        c.dnc_reason = ""
        audit(db, "contact.dnc_removed", "contact", c.id, actor=actor)
    elif action == "invalid":
        c.invalid = not c.invalid
    elif action == "clear_bounce":
        c.hard_bounced = False
    elif action == "mx":
        c.mx_status = eu.mx_check(c.email)
        msg = {
            "mx_found": "Domain has mail servers (this does not prove the mailbox exists).",
            "no_mx": "Domain publishes no mail servers — the address is likely undeliverable.",
            "dns_error": "DNS lookup failed; try again later.",
        }[c.mx_status]
        flash(request, msg, "info")
    db.commit()
    if action != "mx":
        flash(request, "Contact updated.", "success")
    return redirect(f"/contacts/{c.id}")


@router.post("/contacts/{cid}/delete")
def contact_delete(cid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    c = _contact(db, cid)
    if db.scalar(select(EmailDraft.id).where(EmailDraft.contact_id == c.id)):
        flash(request, "This contact has email history; mark it do-not-contact instead of deleting.", "warning")
        return redirect(f"/contacts/{c.id}")
    db.delete(c)
    db.commit()
    flash(request, "Contact deleted.", "success")
    return redirect("/contacts")
