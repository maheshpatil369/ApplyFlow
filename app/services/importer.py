"""CSV / XLSX / PDF import with preview, column mapping, validation and dedup. Never sends anything."""

from __future__ import annotations

import csv
import io
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import utcnow
from app.models import Contact, ImportBatch
from app.security import safe_filename
from app.services import email_utils as eu
from app.services.normalize import EMAIL_RX, is_http_url
from app.services.scoring import Preferences
from app.sources.base import RawJob, parse_iso

CONTACT_FIELDS = {
    "email": ["email", "e-mail", "mail", "email address", "hr email", "recruiter email"],
    "name": ["name", "full name", "contact", "contact name", "hr name", "recruiter", "recruiter name"],
    "company": ["company", "organisation", "organization", "employer", "company name"],
    "title": ["title", "designation", "position", "role"],
    "source_url": ["source", "source url", "url", "link", "source link", "where found"],
    "notes": ["notes", "note", "comments"],
}
JOB_FIELDS = {
    "title": ["title", "job title", "role", "position"],
    "company": ["company", "company name", "employer", "organization"],
    "job_url": ["url", "job url", "link", "apply link", "application url", "job link"],
    "location": ["location", "city", "place"],
    "description": ["description", "details", "job description", "jd"],
    "posted_at": ["posted", "posted date", "date", "date posted"],
    "closes_at": ["closing date", "deadline", "last date", "apply by"],
    "recruitment_email": ["email", "hr email", "contact email", "recruitment email"],
    "salary": ["salary", "ctc", "stipend", "compensation"],
}
MAX_ROWS = 5000


class ImportFileError(ValueError):
    pass


@dataclass
class Table:
    headers: list[str]
    rows: list[list[str]]
    warnings: list[str] = field(default_factory=list)


def read_table(data: bytes, filename: str) -> Table:
    name = filename.lower()
    if name.endswith(".csv"):
        text = data.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(io.StringIO(text), dialect)
        all_rows = [[c.strip() for c in r] for r in reader if any(c.strip() for c in r)]
    elif name.endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # openpyxl raises many types for bad files
            raise ImportFileError("Could not read the XLSX file.") from exc
        ws = wb.worksheets[0]
        all_rows = []
        for r in ws.iter_rows(values_only=True):
            cells = ["" if v is None else (v.isoformat() if isinstance(v, datetime) else str(v)).strip() for v in r]
            if any(cells):
                all_rows.append(cells)
        wb.close()
    elif name.endswith(".pdf"):
        return _pdf_contacts_table(data)
    else:
        raise ImportFileError("Supported formats: .csv, .xlsx, .pdf")
    if not all_rows:
        raise ImportFileError("The file contains no rows.")
    headers = [h or f"Column {i + 1}" for i, h in enumerate(all_rows[0])]
    rows = [r + [""] * (len(headers) - len(r)) for r in all_rows[1 : MAX_ROWS + 1]]
    warnings = [f"Only the first {MAX_ROWS} rows were read."] if len(all_rows) - 1 > MAX_ROWS else []
    return Table(headers, rows, warnings)


def _pdf_contacts_table(data: bytes) -> Table:
    """Extract email addresses literally present in a PDF, with the line they appear on."""
    import pymupdf

    if not data.startswith(b"%PDF-"):
        raise ImportFileError("File content is not a PDF.")
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
        text = "\n".join(p.get_text("text") for p in doc)
        doc.close()
    except Exception as exc:
        raise ImportFileError("Could not read the PDF.") from exc
    rows = []
    seen = set()
    for line in text.splitlines():
        for m in EMAIL_RX.finditer(line):
            email = m.group(1).lower()
            if email in seen:
                continue
            seen.add(email)
            rows.append([email, line.strip()[:300]])
    if not rows:
        raise ImportFileError("No email addresses found in the PDF.")
    return Table(["email", "notes"], rows, ["PDF import: only addresses literally present in the document were extracted."])


def guess_mapping(headers: list[str], kind: str) -> dict[str, str]:
    fields = CONTACT_FIELDS if kind == "contacts" else JOB_FIELDS
    mapping: dict[str, str] = {}
    lowered = {h: re.sub(r"[_\s]+", " ", h.strip().lower()) for h in headers}
    for target, synonyms in fields.items():
        for h, low in lowered.items():
            if low in synonyms and h not in mapping.values():
                mapping[target] = h
                break
    return mapping


def save_upload(data: bytes, filename: str, kind: str, db: Session) -> ImportBatch:
    settings = get_settings()
    if len(data) > settings.max_import_mb * 1024 * 1024:
        raise ImportFileError(f"File exceeds {settings.max_import_mb} MB.")
    ext = Path(filename).suffix.lower()
    if ext not in (".csv", ".xlsx", ".pdf"):
        raise ImportFileError("Supported formats: .csv, .xlsx, .pdf")
    table = read_table(data, filename)  # validates
    stored = f"{uuid.uuid4().hex}{ext}"
    settings.import_dir.mkdir(parents=True, exist_ok=True)
    (settings.import_dir / stored).write_bytes(data)
    batch = ImportBatch(
        kind=kind,
        filename=safe_filename(filename, "import", ext.lstrip("."), 200),
        stored_name=stored,
        total_rows=len(table.rows),
        mapping=guess_mapping(table.headers, kind),
        errors=table.warnings,
    )
    db.add(batch)
    db.flush()
    return batch


def load_batch_table(batch: ImportBatch) -> Table:
    settings = get_settings()
    if not re.fullmatch(r"[0-9a-f]{32}\.(csv|xlsx|pdf)", batch.stored_name or ""):
        raise ImportFileError("Import file reference is invalid.")
    path = settings.import_dir / batch.stored_name
    if not path.is_file():
        raise ImportFileError("Uploaded file is no longer available; upload it again.")
    return read_table(path.read_bytes(), batch.stored_name)


def _cell(row: list[str], headers: list[str], mapping: dict[str, str], key: str) -> str:
    col = mapping.get(key)
    if not col or col not in headers:
        return ""
    return row[headers.index(col)].strip()


def commit_contacts(
    db: Session, batch: ImportBatch, mapping: dict[str, str], provenance_confirmed: bool, default_source_url: str
) -> ImportBatch:
    if "email" not in mapping:
        raise ImportFileError("Map a column to 'email'.")
    table = load_batch_table(batch)
    imported = dup = invalid = 0
    errors: list[str] = list(batch.errors or [])
    seen: set[str] = set()
    for i, row in enumerate(table.rows, start=2):
        email = eu.normalize_email(_cell(row, table.headers, mapping, "email"))
        if not eu.is_valid_email_syntax(email):
            invalid += 1
            if len(errors) < 50:
                errors.append(f"Row {i}: invalid email '{email[:60]}'")
            continue
        if email in seen or db.scalar(select(Contact.id).where(Contact.email == email)):
            dup += 1
            continue
        seen.add(email)
        source_url = _cell(row, table.headers, mapping, "source_url") or default_source_url
        has_source = is_http_url(source_url)
        db.add(
            Contact(
                email=email,
                name=_cell(row, table.headers, mapping, "name")[:200],
                company=_cell(row, table.headers, mapping, "company")[:200],
                title=_cell(row, table.headers, mapping, "title")[:200],
                notes=_cell(row, table.headers, mapping, "notes")[:2000],
                source_type="import",
                source_url=source_url[:1500] if has_source else "",
                verified=bool(provenance_confirmed and has_source),
                verified_note="Imported with a public source URL (confirmed by you)" if provenance_confirmed and has_source else "",
                import_batch_id=batch.id,
                discovered_at=utcnow(),
            )
        )
        imported += 1
    batch.mapping = mapping
    batch.imported, batch.duplicates, batch.invalid, batch.errors = imported, dup, invalid, errors
    batch.status = "committed"
    _cleanup(batch)
    db.commit()
    return batch


def commit_jobs(db: Session, batch: ImportBatch, mapping: dict[str, str]) -> ImportBatch:
    from app.services.common import get_profile
    from app.services.discovery import upsert_job

    for req in ("title", "company", "job_url"):
        if req not in mapping:
            raise ImportFileError(f"Map a column to '{req}'.")
    table = load_batch_table(batch)
    prefs = Preferences.from_profile(get_profile(db))
    now = utcnow()
    imported = dup = invalid = 0
    errors: list[str] = list(batch.errors or [])
    for i, row in enumerate(table.rows, start=2):
        url = _cell(row, table.headers, mapping, "job_url")
        title = _cell(row, table.headers, mapping, "title")
        if not is_http_url(url) or not title:
            invalid += 1
            if len(errors) < 50:
                errors.append(f"Row {i}: missing title or invalid URL")
            continue
        desc = _cell(row, table.headers, mapping, "description")
        email = eu.normalize_email(_cell(row, table.headers, mapping, "recruitment_email"))
        raw = RawJob(
            external_id=url,
            title=title,
            company=_cell(row, table.headers, mapping, "company") or "Not listed",
            location=_cell(row, table.headers, mapping, "location"),
            description=desc,
            job_url=url,
            posted_at=parse_iso(_cell(row, table.headers, mapping, "posted_at")),
            closes_at=parse_iso(_cell(row, table.headers, mapping, "closes_at")),
            salary=_cell(row, table.headers, mapping, "salary"),
            listing_url=f"import:{batch.filename}",
        )
        result = upsert_job(db, raw, prefs, None, now, origin="import", keep_filtered=True)
        if result.outcome == "updated":
            dup += 1
        elif result.job is not None:
            imported += 1
            if email and eu.is_valid_email_syntax(email) and not result.job.recruitment_email:
                # Provenance: the user's file. Not treated as publicly verified.
                result.job.recruitment_email = email
                result.job.recruitment_email_source_url = f"import:{batch.filename} row {i}"
                result.job.recruitment_email_found_at = now
    batch.mapping = mapping
    batch.imported, batch.duplicates, batch.invalid, batch.errors = imported, dup, invalid, errors
    batch.status = "committed"
    _cleanup(batch)
    db.commit()
    return batch


def _cleanup(batch: ImportBatch) -> None:
    try:
        (get_settings().import_dir / batch.stored_name).unlink(missing_ok=True)
    except OSError:
        pass


def preview_rows(table: Table, limit: int = 15) -> list[list[str]]:
    return table.rows[:limit]


def mapping_from_form(form: Any, kind: str) -> dict[str, str]:
    fields = CONTACT_FIELDS if kind == "contacts" else JOB_FIELDS
    out = {}
    for key in fields:
        val = str(form.get(f"map_{key}", "") or "")
        if val:
            out[key] = val
    return out
