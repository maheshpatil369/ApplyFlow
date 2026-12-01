"""Portable backup / restore (works for SQLite and PostgreSQL).

A backup is a ZIP containing ``manifest.json``, ``data.json`` (all application tables) and
``resumes/<uuid>.pdf``. Credentials are deliberately excluded: the ``users`` table and Gmail
tokens are not exported, so a backup file never contains a password hash or OAuth token.
"""

from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, DateTime, delete, insert, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import Base, utcnow
from app.models import GmailSyncState, User

FORMAT_VERSION = 1
EXCLUDED_TABLES = {User.__tablename__}
SECRET_COLUMNS = {GmailSyncState.__tablename__: {"refresh_token_enc", "access_token_enc", "access_token_expires_at"}}
# Resume PDFs travel as resumes/<uuid>.pdf files in the ZIP; their database copy is rebuilt from them on restore.
BULKY_COLUMNS = {"resumes": {"file_data"}}
RESUME_NAME = re.compile(r"^resumes/[0-9a-f]{32}\.pdf$")
MAX_BACKUP_BYTES = 500 * 1024 * 1024


class BackupError(ValueError):
    pass


def _tables() -> list[Any]:
    return [t for t in Base.metadata.sorted_tables if t.name not in EXCLUDED_TABLES]


def _encode(v: Any) -> Any:
    if isinstance(v, datetime):
        return {"__dt__": v.isoformat()}
    if isinstance(v, date):
        return {"__d__": v.isoformat()}
    if isinstance(v, bytes):
        return {"__b__": base64.b64encode(v).decode()}
    return v


def _decode(v: Any) -> Any:
    if isinstance(v, dict) and len(v) == 1:
        if "__dt__" in v:
            return datetime.fromisoformat(v["__dt__"])
        if "__d__" in v:
            return date.fromisoformat(v["__d__"])
        if "__b__" in v:
            return base64.b64decode(v["__b__"])
    return v


def create_backup(db: Session) -> bytes:
    from alembic.runtime.migration import MigrationContext

    data: dict[str, list[dict[str, Any]]] = {}
    for table in _tables():
        secret = SECRET_COLUMNS.get(table.name, set())
        bulky = BULKY_COLUMNS.get(table.name, set())
        rows = []
        for row in db.execute(select(table)).mappings():
            rows.append({k: (None if k in secret else _encode(v)) for k, v in row.items() if k not in bulky})
        data[table.name] = rows
    revision = MigrationContext.configure(db.connection()).get_current_revision()
    manifest = {
        "app": "ApplyFlow",
        "format": FORMAT_VERSION,
        "created_at": utcnow().isoformat(),
        "alembic_revision": revision,
        "tables": {k: len(v) for k, v in data.items()},
        "excludes": ["users", "gmail tokens"],
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        zf.writestr("data.json", json.dumps(data))
        rdir = get_settings().resume_dir
        written: set[str] = set()
        if rdir.is_dir():
            for p in sorted(rdir.glob("*.pdf")):
                if re.fullmatch(r"[0-9a-f]{32}\.pdf", p.name):
                    zf.write(p, f"resumes/{p.name}")
                    written.add(p.name)
        # PDFs that only exist in the database (disk reset on the host) are included too.
        from app.models import Resume

        for r in db.query(Resume).all():
            if r.stored_filename not in written and r.file_data and re.fullmatch(r"[0-9a-f]{32}\.pdf", r.stored_filename):
                zf.writestr(f"resumes/{r.stored_filename}", bytes(r.file_data))
    return buf.getvalue()


def restore_backup(db: Session, blob: bytes) -> dict[str, int]:
    if len(blob) > MAX_BACKUP_BYTES:
        raise BackupError("Backup file is too large.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as exc:
        raise BackupError("Not a valid ApplyFlow backup (bad ZIP).") from exc
    with zf:
        names = zf.namelist()
        for n in names:
            if n not in ("manifest.json", "data.json") and not RESUME_NAME.match(n):
                raise BackupError(f"Unexpected file in backup: {n!r}")
        try:
            manifest = json.loads(zf.read("manifest.json"))
            data = json.loads(zf.read("data.json"))
        except (KeyError, json.JSONDecodeError) as exc:
            raise BackupError("Backup is missing manifest.json or data.json.") from exc
        if manifest.get("app") != "ApplyFlow" or manifest.get("format") != FORMAT_VERSION:
            raise BackupError("Backup format not recognised.")
        tables = _tables()
        known = {t.name for t in tables}
        if not set(data).issubset(known):
            raise BackupError("Backup contains unknown tables (created by a newer version?).")
        counts: dict[str, int] = {}
        try:
            for table in reversed(tables):
                db.execute(delete(table))
            for table in tables:
                rows = data.get(table.name, [])
                cols = {c.name: c for c in table.columns}
                clean = []
                for r in rows:
                    row = {}
                    for k, v in r.items():
                        if k not in cols:
                            continue
                        v = _decode(v)
                        if isinstance(cols[k].type, DateTime) and isinstance(v, str):
                            v = datetime.fromisoformat(v)
                        if isinstance(cols[k].type, Date) and isinstance(v, str):
                            v = date.fromisoformat(v)
                        if v is None and not cols[k].nullable and cols[k].default is not None and not callable(cols[k].default.arg):
                            v = cols[k].default.arg
                        if v is None and not cols[k].nullable and k in SECRET_COLUMNS.get(table.name, set()):
                            v = ""
                        row[k] = v
                    clean.append(row)
                if clean:
                    db.execute(insert(table), clean)
                counts[table.name] = len(clean)
            _reset_sequences(db, tables)
            db.commit()
            db.expire_all()
        except Exception:
            db.rollback()
            raise
        rdir = get_settings().resume_dir
        rdir.mkdir(parents=True, exist_ok=True)
        from app.models import Resume

        by_name = {r.stored_filename: r for r in db.query(Resume).all()}
        for n in names:
            if RESUME_NAME.match(n):
                name = n.split("/", 1)[1]
                blob = zf.read(n)
                (rdir / name).write_bytes(blob)
                if name in by_name:
                    by_name[name].file_data = blob
        db.commit()
    return counts


def _reset_sequences(db: Session, tables: list[Any]) -> None:
    if db.bind is None or db.bind.dialect.name != "postgresql":
        return
    from sqlalchemy import text

    for t in tables:
        if "id" in t.columns:
            db.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), COALESCE(MAX(id), 1)) FROM {t.name}"))


def wipe(db: Session, scope: str) -> None:
    """Data deletion controls. scope: jobs | contacts | everything (keeps login account)."""
    from app.models import CampaignTarget, Contact, EmailDraft, ImportBatch, JobPosting

    if scope == "jobs":
        db.execute(delete(JobPosting).where(~JobPosting.applications.any()))
    elif scope == "contacts":
        used = select(EmailDraft.contact_id).union(select(CampaignTarget.contact_id))
        db.execute(delete(Contact).where(Contact.id.not_in(used)))
        db.execute(delete(ImportBatch))
    elif scope == "everything":
        for table in reversed(_tables()):
            db.execute(delete(table))
        for p in get_settings().resume_dir.glob("*.pdf"):
            p.unlink(missing_ok=True)
        for p in get_settings().import_dir.glob("*"):
            p.unlink(missing_ok=True)
    else:
        raise BackupError("Unknown deletion scope")
    db.commit()
