"""Resume PDFs survive a lost disk (database copy), Replace PDF keeps links, and the "approve all" resume check mode."""

from __future__ import annotations

import hashlib

from app.db import SessionLocal
from app.models import Resume
from app.services import campaigns as cs
from app.services import drafts as ds
from app.services.backup import create_backup, restore_backup
from app.services.common import get_profile
from app.services.outreach import OutreachInput, ScheduleInput, build_campaign
from app.services.resumes import read_resume_bytes, replace_resume_file, resume_available, resume_path
from tests.conftest import connect_gmail, default_template, fixture_bytes, make_app, make_contact, setup_profile, store_resume_fixture


def _input(positions: list[str]) -> OutreachInput:
    return OutreachInput(
        company_name="ABC",
        domain="",
        emails_text="hr@abc.example.org",
        positions=positions,
        provenance_note="careers page",
        provenance_confirmed=True,
        schedule=ScheduleInput(schedule_kind="once"),
    )


def test_pdf_is_stored_in_database_and_restored_to_disk(db) -> None:  # type: ignore[no-untyped-def]
    r = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer"])
    db.commit()
    assert r.file_data and hashlib.sha256(r.file_data).hexdigest() == r.sha256
    resume_path(r).unlink()
    assert resume_available(r)
    assert hashlib.sha256(read_resume_bytes(r)).hexdigest() == r.sha256
    assert resume_path(r).is_file()  # re-cached on disk


def test_replace_pdf_keeps_id_and_links(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    r = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer"])
    c = make_contact(db)
    d = ds.create_draft(db, make_app(db, c, title="Python Backend Developer"), c, default_template(db))
    db.commit()
    resume_path(r).unlink()
    r.file_data = None
    db.commit()
    assert not resume_available(r)
    old_sha = r.sha256
    replace_resume_file(db, r, fixture_bytes("resume_frontend.pdf"), "New_Resume.pdf")
    db.commit()
    assert r.id == d.resume_id and r.sha256 != old_sha and resume_available(r)
    assert "React" in {p.value for p in r.parsed if p.category == "skill"}  # skills re-parsed from the new PDF
    assert ds.check_draft(db, d).attachment_name


def test_approve_all_mode_never_asks_to_choose(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    connect_gmail(db)
    store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer"])
    store_resume_fixture(db, "resume_frontend.pdf", "Frontend", ["frontend developer"])
    db.commit()
    strict, _ = build_campaign(db, _input(["Embedded Firmware Engineer"]))
    assert strict.positions[0].resume_choice_required
    assert any("choose the resume" in b for b in cs.approval_issues(db, strict).blockers)
    get_profile(db).resume_check_mode = "approve_all"
    assert ds.auto_resolve_resume_choices(db) >= 1
    db.commit()
    assert not strict.positions[0].resume_choice_required
    assert not cs.approval_issues(db, strict).blockers
    cs.approve(db, strict, cs.approval_hash(strict), "owner")
    relaxed, _ = build_campaign(db, _input(["Hardware Test Engineer"]))
    d = relaxed.targets[0].drafts[0]
    assert not d.resume_choice_required and d.resume_id and d.attach_resume
    assert ds.check_draft(db, d).ok


def test_approve_all_turns_missing_pdf_into_a_warning_but_still_blocks_sending(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db)
    connect_gmail(db)
    r = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer"])
    get_profile(db).resume_check_mode = "approve_all"
    db.commit()
    c, _ = build_campaign(db, _input(["Backend Developer"]))
    resume_path(r).unlink()
    r.file_data = None
    db.commit()
    issues = cs.approval_issues(db, c)
    assert not issues.blockers and any("missing" in w for w in issues.warnings)
    cs.approve(db, c, cs.approval_hash(c), "owner")
    assert any("Replace PDF" in b for b in ds.check_draft(db, c.targets[0].drafts[0]).blockers)


def test_backup_carries_pdfs_once_and_restores_database_copy(db) -> None:  # type: ignore[no-untyped-def]
    import io
    import json
    import zipfile

    r = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer"])
    db.commit()
    resume_path(r).unlink()  # only the database copy is left
    blob = create_backup(db)
    zf = zipfile.ZipFile(io.BytesIO(blob))
    assert f"resumes/{r.stored_filename}" in zf.namelist()
    assert "file_data" not in json.loads(zf.read("data.json"))["resumes"][0]
    restore_backup(db, blob)
    with SessionLocal() as s2:
        again = s2.get(Resume, r.id)
        assert again.file_data and hashlib.sha256(again.file_data).hexdigest() == again.sha256 and resume_path(again).is_file()


def test_resume_pages_and_settings(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        r = store_resume_fixture(s, "resume_backend.pdf", "Backend", ["backend developer"])
        rid = r.id
        resume_path(r).unlink()
        r.file_data = None
        s.commit()
    page = auth_client.get("/resumes").text
    assert "PDF missing" in page and "Replace PDF" in page
    assert "Upload missing PDF" in auth_client.get(f"/resumes/{rid}").text
    r2 = auth_client.post(
        f"/resumes/{rid}/replace",
        data={"csrf_token": auth_client.csrf},
        files={"file": ("Backend.pdf", fixture_bytes("resume_backend.pdf"), "application/pdf")},
        follow_redirects=True,
    )
    assert "replaced" in r2.text and "PDF missing" not in auth_client.get("/resumes").text
    r3 = auth_client.post(
        "/settings/resume-check", data={"csrf_token": auth_client.csrf, "resume_check_mode": "approve_all"}, follow_redirects=True
    )
    assert "Approve all" in r3.text
    with SessionLocal() as s:
        assert get_profile(s).resume_check_mode == "approve_all"
    assert auth_client.post("/settings/resume-check", data={"csrf_token": auth_client.csrf, "resume_check_mode": "x"}).status_code == 400
