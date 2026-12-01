"""Resume Library: upload, parsed data, tags, secure download, comparison panel."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import csrf_protect, flash, form_bool, redirect, render, require_user
from app.models import JobPosting, Resume
from app.security import safe_filename
from app.services.common import audit, split_list
from app.services.resumes import (
    ResumeError,
    _replace_parsed,
    all_resumes,
    delete_resume,
    parse_resume_text,
    read_resume_bytes,
    recommend_resume,
    replace_resume_file,
    resume_available,
    store_resume,
)
from app.services.skills import ROLE_PATTERNS
from app.uploads import UploadTooLarge, read_upload_limited

router = APIRouter(dependencies=[Depends(require_user), Depends(csrf_protect)])


@router.get("/resumes")
def resume_list(request: Request, db: Session = Depends(get_db)) -> Response:
    resumes = all_resumes(db)
    available = {r.id: resume_available(r) for r in resumes}
    return render(
        request,
        db,
        "resumes/list.html",
        {
            "resumes": resumes,
            "available": available,
            "missing": [r for r in resumes if not available[r.id]],
            "roles": list(ROLE_PATTERNS),
            "nav": "resumes",
        },
    )


@router.post("/resumes")
async def resume_upload(request: Request, file: UploadFile, db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    tags = [str(t) for t in form.getlist("role_tags") if t]
    try:
        data = await read_upload_limited(file, get_settings().max_resume_mb * 1024 * 1024)
        r = store_resume(db, data, file.filename or "resume.pdf", str(form.get("label", "")).strip(), tags)
    except UploadTooLarge:
        flash(request, f"Resume exceeds {get_settings().max_resume_mb} MB.", "error")
        return redirect("/resumes")
    except ResumeError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect("/resumes")
    audit(db, "resume.uploaded", "resume", r.id, size=r.size_bytes)
    db.commit()
    flash(request, f"Uploaded '{r.label}'. Review the parsed skills and role tags.", "success")
    return redirect(f"/resumes/{r.id}")


def _resume(db: Session, rid: int) -> Resume:
    r = db.get(Resume, rid)
    if r is None:
        raise HTTPException(404, "Resume not found")
    return r


@router.get("/resumes/compare")
def resume_compare(request: Request, job_id: int, db: Session = Depends(get_db)) -> Response:
    job = db.get(JobPosting, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    rec = recommend_resume(all_resumes(db), job.title, job.skills or [], job.description)
    return render(request, db, "resumes/_compare.html", {"rec": rec, "job": job})


@router.get("/resumes/{rid}")
def resume_detail(rid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    r = _resume(db, rid)
    groups: dict[str, list] = {"skill": [], "project": [], "experience": []}
    for p in r.parsed:
        groups.setdefault(p.category, []).append(p)
    return render(
        request,
        db,
        "resumes/detail.html",
        {"r": r, "groups": groups, "roles": list(ROLE_PATTERNS), "available": resume_available(r), "nav": "resumes"},
    )


@router.post("/resumes/{rid}")
async def resume_update(rid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    r = _resume(db, rid)
    form = await request.form()
    r.label = str(form.get("label", r.label)).strip()[:200] or r.label
    r.role_tags = [str(t) for t in form.getlist("role_tags") if t] + [t.lower() for t in split_list(str(form.get("custom_tags", "")))]
    r.attachment_filename = safe_filename(str(form.get("attachment_filename", r.attachment_filename)), "Resume", "pdf")
    r.is_active = form_bool(form, "is_active")
    db.commit()
    flash(request, "Resume updated.", "success")
    return redirect(f"/resumes/{r.id}")


@router.post("/resumes/{rid}/replace")
async def resume_replace(rid: int, request: Request, file: UploadFile, db: Session = Depends(get_db)) -> Response:
    """Upload a new PDF for this resume (e.g. its file was lost). Its id, tags and campaign links are kept."""
    r = _resume(db, rid)
    try:
        data = await read_upload_limited(file, get_settings().max_resume_mb * 1024 * 1024)
        replace_resume_file(db, r, data, file.filename or r.original_filename)
    except UploadTooLarge:
        flash(request, f"Resume exceeds {get_settings().max_resume_mb} MB.", "error")
        return redirect(f"/resumes/{r.id}")
    except ResumeError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return redirect(f"/resumes/{r.id}")
    audit(db, "resume.replaced", "resume", r.id, size=r.size_bytes)
    db.commit()
    flash(request, f"PDF for '{r.label}' replaced. Emails that use this resume will attach the new file.", "success")
    return redirect(f"/resumes/{r.id}")


@router.post("/resumes/{rid}/reparse")
def resume_reparse(rid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    r = _resume(db, rid)
    _replace_parsed(db, r, parse_resume_text(r.extracted_text))
    db.commit()
    flash(request, "Re-parsed.", "success")
    return redirect(f"/resumes/{r.id}")


@router.post("/resumes/{rid}/delete")
def resume_delete(rid: int, request: Request, db: Session = Depends(get_db)) -> Response:
    r = _resume(db, rid)
    delete_resume(db, r)
    audit(db, "resume.deleted", "resume", rid)
    db.commit()
    flash(request, "Resume and its file were deleted.", "success")
    return redirect("/resumes")


@router.get("/resumes/{rid}/download")
def resume_download(rid: int, db: Session = Depends(get_db)) -> Response:
    r = _resume(db, rid)
    try:
        data = read_resume_bytes(r)
    except (ResumeError, OSError) as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{r.attachment_filename}"', "X-Content-Type-Options": "nosniff"},
    )
