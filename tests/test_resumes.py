"""Resume extraction, secure storage and deterministic matching."""

from __future__ import annotations

import pytest

from app.config import get_settings
from app.security import safe_filename
from app.services.resumes import ResumeError, recommend_resume, resume_path, resume_skills, store_resume
from tests.conftest import fixture_bytes, store_resume_fixture


def test_extract_and_parse(db) -> None:  # type: ignore[no-untyped-def]
    r = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer", "python developer"])
    skills = resume_skills(r)
    assert {"Python", "Django", "FastAPI", "PostgreSQL", "Docker"} <= set(skills)
    projects = [p.value for p in r.parsed if p.category == "project"]
    assert any("Job Tracker API" in p for p in projects)
    assert "internship" in [p.value for p in r.parsed if p.category == "experience"]
    assert r.page_count == 1 and len(r.sha256) == 64


def test_storage_is_private_and_safe(db) -> None:  # type: ignore[no-untyped-def]
    r = store_resume(db, fixture_bytes("resume_backend.pdf"), "../../etc/my resume<script>.pdf", "x", [])
    path = resume_path(r)
    settings = get_settings()
    assert path.parent == settings.resume_dir.resolve()
    assert "static" not in str(path)
    assert r.stored_filename.endswith(".pdf") and len(r.stored_filename) == 36
    assert "/" not in r.attachment_filename and "<" not in r.attachment_filename
    r.stored_filename = "../../secret.pdf"
    with pytest.raises(ResumeError):
        resume_path(r)


@pytest.mark.parametrize(
    ("data", "name", "msg"),
    [
        (b"not a pdf at all", "resume.pdf", "not a PDF"),
        (b"%PDF-1.4 fake", "resume.docx", "Only PDF"),
        (b"", "resume.pdf", "empty"),
    ],
)
def test_upload_validation(db, data: bytes, name: str, msg: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ResumeError, match=msg):
        store_resume(db, data, name, "x", [])


def test_upload_size_limit(db) -> None:  # type: ignore[no-untyped-def]
    big = b"%PDF-1.4" + b"0" * (get_settings().max_resume_mb * 1024 * 1024 + 1)
    with pytest.raises(ResumeError, match="exceeds"):
        store_resume(db, big, "big.pdf", "x", [])


def test_safe_filename() -> None:
    assert safe_filename("../../a b/c\\d.pdf", "x", "pdf") == "d.pdf"
    assert safe_filename("Résumé (final).PDF", "Resume", "pdf") == "Resume_final.pdf"
    assert safe_filename("", "Resume", "pdf") == "Resume.pdf"


def test_matching_recommends_correct_resume(db) -> None:  # type: ignore[no-untyped-def]
    be = store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer", "python developer"])
    fe = store_resume_fixture(db, "resume_frontend.pdf", "Frontend", ["frontend developer"])
    rec = recommend_resume([be, fe], "Python Backend Developer", ["Python", "Django", "PostgreSQL", "Docker"], "")
    assert rec.recommended_id == be.id and not rec.requires_choice
    top = rec.matches[0]
    assert "Python" in top.matched_skills and top.explanation
    rec2 = recommend_resume([be, fe], "Frontend Developer", ["React", "TypeScript", "CSS"], "")
    assert rec2.recommended_id == fe.id
    assert "React" in rec2.matches[-1].missing_skills


def test_low_confidence_or_close_requires_choice(db) -> None:  # type: ignore[no-untyped-def]
    be = store_resume_fixture(db, "resume_backend.pdf", "Backend", [])
    fe = store_resume_fixture(db, "resume_frontend.pdf", "Frontend", [])
    rec = recommend_resume([be, fe], "Embedded Firmware Engineer", ["C", "Rust"], "")
    assert rec.requires_choice and "Low confidence" in rec.reason
    rec2 = recommend_resume([be, fe], "Software Developer", ["Git"], "")
    assert rec2.requires_choice  # both have Git -> close scores
    assert recommend_resume([], "x", [], "").requires_choice
