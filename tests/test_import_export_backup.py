"""CSV/XLSX import & export, formula-injection safety, backup/restore."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from openpyxl import Workbook, load_workbook

from app.models import Contact, JobPosting, User
from app.security import encrypt, hash_password
from app.services.backup import BackupError, create_backup, restore_backup
from app.services.common import get_gmail_state
from app.services.exporter import dataset, safe_cell, to_csv, to_xlsx
from app.services.importer import ImportFileError, commit_contacts, commit_jobs, guess_mapping, read_table, save_upload
from tests.conftest import setup_profile, store_resume_fixture

CSV = (
    "Full Name,E-mail,Company,Designation,Source URL\n"
    "Priya S,priya@acme.example.org,Acme,HR,https://acme.example.org/careers\n"
    "Bad Row,not-an-email,Acme,HR,\n"
    "Dup,PRIYA@acme.example.org,Acme,HR,\n"
    "No Source,hr@beta.example.org,Beta,HR,\n"
)


def test_csv_contact_import_with_mapping(db) -> None:  # type: ignore[no-untyped-def]
    batch = save_upload(CSV.encode(), "contacts.csv", "contacts", db)
    assert batch.mapping == {
        "email": "E-mail",
        "name": "Full Name",
        "company": "Company",
        "title": "Designation",
        "source_url": "Source URL",
    }
    commit_contacts(db, batch, batch.mapping, provenance_confirmed=True, default_source_url="")
    assert (batch.imported, batch.invalid, batch.duplicates) == (2, 1, 1)
    priya = db.query(Contact).filter_by(email="priya@acme.example.org").one()
    assert priya.verified and priya.source_url.startswith("https://")
    assert not db.query(Contact).filter_by(email="hr@beta.example.org").one().verified  # no source -> unverified


def test_reimport_dedupes(db) -> None:  # type: ignore[no-untyped-def]
    b1 = save_upload(CSV.encode(), "c.csv", "contacts", db)
    commit_contacts(db, b1, b1.mapping, False, "")
    b2 = save_upload(CSV.encode(), "c.csv", "contacts", db)
    commit_contacts(db, b2, b2.mapping, False, "")
    assert b2.imported == 0 and b2.duplicates == 3


def test_xlsx_job_import(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    wb = Workbook()
    ws = wb.active
    ws.append(["Job Title", "Company", "Job URL", "Location", "Description"])
    ws.append(["Python Developer", "Acme", "https://acme.example.org/jobs/1", "Pune, India", "Freshers. Python, SQL."])
    ws.append(["Senior Architect", "Acme", "https://acme.example.org/jobs/2", "Pune, India", ""])
    ws.append(["Missing URL", "Acme", "", "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    batch = save_upload(buf.getvalue(), "jobs.xlsx", "jobs", db)
    assert batch.mapping["title"] == "Job Title" and batch.mapping["job_url"] == "Job URL"
    commit_jobs(db, batch, batch.mapping)
    assert batch.imported == 2 and batch.invalid == 1
    statuses = {j.title: j.status for j in db.query(JobPosting).all()}
    assert statuses["Python Developer"] == "New" and statuses["Senior Architect"] == "Not Relevant"


def test_import_rejects_bad_files(db) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ImportFileError):
        save_upload(b"x", "evil.exe", "contacts", db)
    with pytest.raises(ImportFileError):
        read_table(b"not a zip", "x.xlsx")
    batch = save_upload(b"name\nx\n", "c.csv", "contacts", db)
    with pytest.raises(ImportFileError, match="email"):
        commit_contacts(db, batch, {}, False, "")


def test_guess_mapping() -> None:
    assert guess_mapping(["HR Email", "Organisation"], "contacts") == {"email": "HR Email", "company": "Organisation"}


def test_csv_export_neutralises_formulas(db) -> None:  # type: ignore[no-untyped-def]
    db.add(Contact(email="x@acme.example.org", name='=HYPERLINK("http://evil")', company="+cmd"))
    db.commit()
    headers, rows = dataset(db, "contacts")
    out = to_csv(headers, rows).decode("utf-8-sig")
    assert "'=HYPERLINK" in out and "'+cmd" in out
    assert safe_cell("-1+2") == "'-1+2" and safe_cell(5) == 5


def test_xlsx_export_roundtrip(db) -> None:  # type: ignore[no-untyped-def]
    db.add(Contact(email="x@acme.example.org", name="Asha"))
    db.commit()
    for name in ("jobs", "contacts", "applications", "analytics"):
        headers, rows = dataset(db, name)
        wb = load_workbook(io.BytesIO(to_xlsx(headers, rows, name)))
        assert [c.value for c in wb.active[1]] == headers


def test_backup_excludes_credentials_and_restores(db) -> None:  # type: ignore[no-untyped-def]
    db.add(User(username="owner", password_hash=hash_password("correct horse battery")))
    setup_profile(db, full_name="Asha")
    st = get_gmail_state(db)
    st.refresh_token_enc = encrypt("RT")
    st.email_address = "me@gmail.com"
    db.add(Contact(email="keep@acme.example.org"))
    r = store_resume_fixture(db, "resume_backend.pdf", "Backend", [])
    db.commit()
    blob = create_backup(db)
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        data = json.loads(zf.read("data.json"))
        assert "users" not in data
        assert data["gmail_sync_state"][0]["refresh_token_enc"] is None
        assert f"resumes/{r.stored_filename}" in zf.namelist()
        assert "argon2" not in zf.read("data.json").decode()
    db.query(Contact).delete()
    db.commit()
    counts = restore_backup(db, blob)
    assert counts["contacts"] == 1 and db.query(Contact).one().email == "keep@acme.example.org"
    assert db.query(User).count() == 1  # login untouched
    assert get_gmail_state(db).refresh_token_enc == ""  # must reconnect


def test_restore_rejects_zip_slip_and_garbage(db) -> None:  # type: ignore[no-untyped-def]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"app": "ApplyFlow", "format": 1}))
        zf.writestr("data.json", "{}")
        zf.writestr("../../etc/passwd", "x")
    with pytest.raises(BackupError, match="Unexpected file"):
        restore_backup(db, buf.getvalue())
    with pytest.raises(BackupError):
        restore_backup(db, b"not a zip")
