"""Resume storage, PDF text extraction (PyMuPDF), parsing and deterministic matching."""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Resume, ResumeSkill
from app.security import safe_filename
from app.services.skills import ROLE_PATTERNS, count_skills, match_roles, skill_in_text

PDF_MAGIC = b"%PDF-"
MAX_PAGES = 10

SECTION_HEADINGS = re.compile(
    r"^\s*(projects?|academic projects|personal projects|experience|work experience|internships?|education|skills|"
    r"technical skills|certifications?|achievements|summary|objective|profile|publications|activities|languages)\s*:?\s*$",
    re.I,
)
EXPERIENCE_KEYWORDS = re.compile(
    r"\b(intern(?:ship)?|trainee|freelance|open[\s-]source|hackathon|research assistant|teaching assistant|"
    r"part[\s-]time|full[\s-]time|contract)\b",
    re.I,
)


class ResumeError(ValueError):
    pass


@dataclass
class ParsedResume:
    text: str
    page_count: int
    skills: dict[str, int]
    projects: list[str]
    experience: list[str]
    suggested_tags: list[str]


def validate_pdf(data: bytes, filename: str) -> None:
    settings = get_settings()
    if not filename.lower().endswith(".pdf"):
        raise ResumeError("Only PDF resumes are accepted.")
    if len(data) == 0:
        raise ResumeError("The uploaded file is empty.")
    if len(data) > settings.max_resume_mb * 1024 * 1024:
        raise ResumeError(f"Resume exceeds {settings.max_resume_mb} MB.")
    if not data.startswith(PDF_MAGIC):
        raise ResumeError("File content is not a PDF.")


def extract_pdf_text(data: bytes) -> tuple[str, int]:
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # pymupdf raises various internal errors
        raise ResumeError("PDF could not be opened (corrupt or unsupported).") from exc
    try:
        if doc.needs_pass:
            raise ResumeError("Password-protected PDFs are not supported.")
        if doc.page_count > MAX_PAGES:
            raise ResumeError(f"Resume has {doc.page_count} pages; maximum is {MAX_PAGES}.")
        text = "\n".join(page.get_text("text") for page in doc)
        return text, doc.page_count
    finally:
        doc.close()


def parse_resume_text(text: str) -> ParsedResume:
    skills = count_skills(text)
    projects: list[str] = []
    experience: list[str] = []
    section = ""
    for line in text.splitlines():
        stripped = line.strip(" •-–*\t")
        if not stripped:
            continue
        m = SECTION_HEADINGS.match(stripped)
        if m:
            section = m.group(1).lower()
            continue
        in_projects = "project" in section and len(projects) < 15 and 3 <= len(stripped) <= 140
        if in_projects and (not stripped.endswith((".", ",")) or len(stripped) < 60):
            projects.append(stripped)
        for kw in EXPERIENCE_KEYWORDS.findall(stripped):
            k = kw.lower()
            if k not in experience:
                experience.append(k)
    tags = suggest_role_tags(text, skills)
    return ParsedResume(text=text, page_count=0, skills=skills, projects=projects, experience=experience, suggested_tags=tags)


def suggest_role_tags(text: str, skills: dict[str, int]) -> list[str]:
    tags = match_roles(text[:3000])
    s = set(skills)
    if {"React", "Angular", "Vue.js", "HTML", "CSS"} & s and "frontend developer" not in tags:
        tags.append("frontend developer")
    if {"Django", "Flask", "FastAPI", "Node.js", "Spring Boot", "PostgreSQL"} & s and "backend developer" not in tags:
        tags.append("backend developer")
    if "Python" in s and "python developer" not in tags:
        tags.append("python developer")
    return [t for t in tags if t in ROLE_PATTERNS][:5]


def _prepare_pdf(data: bytes, filename: str) -> tuple[str, int, ParsedResume]:
    validate_pdf(data, filename)
    text, pages = extract_pdf_text(data)
    if len(text.strip()) < 50:
        raise ResumeError("Very little text could be extracted (scanned image PDF?). Export a text-based PDF.")
    return text, pages, parse_resume_text(text)


def _write_file(stored: str, data: bytes) -> None:
    """Best-effort disk copy; the database copy (file_data) is the durable one."""
    settings = get_settings()
    try:
        settings.resume_dir.mkdir(parents=True, exist_ok=True)
        target = settings.resume_dir / stored
        target.write_bytes(data)
        target.chmod(0o600)
    except OSError:  # read-only or full disk: the database copy still works
        pass


def store_resume(db: Session, data: bytes, filename: str, label: str, tags: list[str]) -> Resume:
    text, pages, parsed = _prepare_pdf(data, filename)
    stored = f"{uuid.uuid4().hex}.pdf"
    _write_file(stored, data)
    resume = Resume(
        label=(label or Path(filename).stem)[:200],
        original_filename=safe_filename(filename, "resume", "pdf", 200),
        attachment_filename=safe_filename(filename, "Resume", "pdf"),
        stored_filename=stored,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        page_count=pages,
        role_tags=tags or parsed.suggested_tags,
        extracted_text=text[:100_000],
        file_data=data,
    )
    db.add(resume)
    db.flush()
    _replace_parsed(db, resume, parsed)
    return resume


def replace_resume_file(db: Session, resume: Resume, data: bytes, filename: str) -> Resume:
    """Upload a new PDF for an existing resume. Keeps its id, label, tags and links to drafts/campaigns."""
    text, pages, parsed = _prepare_pdf(data, filename)
    old_path = None
    try:
        old_path = resume_path(resume)
    except ResumeError:
        pass
    stored = f"{uuid.uuid4().hex}.pdf"
    _write_file(stored, data)
    resume.stored_filename = stored
    resume.original_filename = safe_filename(filename, "resume", "pdf", 200)
    resume.size_bytes = len(data)
    resume.sha256 = hashlib.sha256(data).hexdigest()
    resume.page_count = pages
    resume.extracted_text = text[:100_000]
    resume.file_data = data
    _replace_parsed(db, resume, parsed)
    if old_path is not None:
        old_path.unlink(missing_ok=True)
    return resume


def _replace_parsed(db: Session, resume: Resume, parsed: ParsedResume) -> None:
    resume.parsed.clear()
    db.flush()
    for skill, n in parsed.skills.items():
        resume.parsed.append(ResumeSkill(category="skill", value=skill, occurrences=n))
    for p in dict.fromkeys(parsed.projects):
        resume.parsed.append(ResumeSkill(category="project", value=p[:300]))
    for e in parsed.experience:
        resume.parsed.append(ResumeSkill(category="experience", value=e))


def resume_path(resume: Resume) -> Path:
    settings = get_settings()
    if not re.fullmatch(r"[0-9a-f]{32}\.pdf", resume.stored_filename):
        raise ResumeError("Invalid stored filename")
    path = (settings.resume_dir / resume.stored_filename).resolve()
    if settings.resume_dir.resolve() not in path.parents:
        raise ResumeError("Resume path escapes storage directory")
    return path


def read_resume_bytes(resume: Resume) -> bytes:
    """The exact PDF that was uploaded (SHA-256 verified): from disk, else from the database copy (and re-cache it)."""
    path = resume_path(resume)
    if path.is_file():
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() == resume.sha256:
            return data
    stored = resume.file_data
    if stored and hashlib.sha256(stored).hexdigest() == resume.sha256:
        _write_file(resume.stored_filename, stored)
        return bytes(stored)
    raise ResumeError(
        f"The PDF for resume '{resume.label}' is missing (uploaded before it was also stored in the database, and the server's "
        "disk was reset). Open Resumes → this resume → Replace PDF to upload it again; its campaigns stay linked."
    )


def resume_available(resume: Resume) -> bool:
    """True when the exact PDF can be attached (disk file or database copy)."""
    try:
        if resume_path(resume).is_file():
            return True
    except ResumeError:
        return False
    return bool(resume.file_data)


def delete_resume(db: Session, resume: Resume) -> None:
    try:
        resume_path(resume).unlink(missing_ok=True)
    except ResumeError:
        pass
    db.delete(resume)


def resume_skills(resume: Resume) -> list[str]:
    return [p.value for p in resume.parsed if p.category == "skill"]


# ---------------------------------------------------------------- matching

LOW_CONFIDENCE_SCORE = 40
CLOSE_MARGIN = 6


@dataclass
class ResumeMatch:
    resume_id: int
    label: str
    score: int
    matched_skills: list[str]
    missing_skills: list[str]
    role_tags_matched: list[str]
    explanation: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class Recommendation:
    matches: list[ResumeMatch]
    recommended_id: int | None
    requires_choice: bool
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "matches": [m.as_dict() for m in self.matches],
            "recommended_id": self.recommended_id,
            "requires_choice": self.requires_choice,
            "reason": self.reason,
        }


def score_resume(resume: Resume, job_title: str, job_skills: list[str], job_text: str) -> ResumeMatch:
    """Weighted, transparent score: skills 60, role tags 25, title/phrase similarity 15.

    When the opening lists no recognised skills (e.g. only a position title is known), the skill points cannot be
    earned by any resume, so role tags (65) and title similarity (35) decide instead — still fully explained.
    """
    r_skills = resume_skills(resume)
    r_text = resume.extracted_text or ""
    wanted = list(dict.fromkeys(job_skills))
    matched = [s for s in wanted if s in r_skills or skill_in_text(s, r_text)]
    missing = [s for s in wanted if s not in matched]
    explanation = []
    role_max, phrase_max = (25, 15) if wanted else (65, 35)
    if wanted:
        skill_pts = round(60 * len(matched) / len(wanted))
        explanation.append(f"Skills: {len(matched)}/{len(wanted)} job skills found in resume → {skill_pts}/60")
    else:
        skill_pts = 0
        explanation.append("Skills: the opening lists no recognised skills, so role tags and title similarity decide")

    job_roles = match_roles(job_title)
    tags = [t.lower() for t in resume.role_tags or []]
    tag_hits = [r for r in job_roles if r in tags]
    role_pts = role_max if tag_hits else 0
    explanation.append(
        f"Role tags: {', '.join(tag_hits)} → {role_max}/{role_max}"
        if tag_hits
        else f"Role tags: none of {job_roles or ['(no role)']} tagged → 0/{role_max}"
    )

    headline = " ".join(tags) + " " + (resume.label or "") + " " + r_text[:600]
    sim = fuzz.token_set_ratio(job_title.lower(), headline.lower())
    phrase_pts = round(phrase_max * sim / 100)
    explanation.append(f"Title similarity: {sim:.0f}% → {phrase_pts}/{phrase_max}")
    return ResumeMatch(
        resume_id=resume.id,
        label=resume.label,
        score=min(100, skill_pts + role_pts + phrase_pts),
        matched_skills=matched,
        missing_skills=missing,
        role_tags_matched=tag_hits,
        explanation=explanation,
    )


def recommend_resume(resumes: list[Resume], job_title: str, job_skills: list[str], job_text: str) -> Recommendation:
    active = [r for r in resumes if r.is_active]
    if not active:
        return Recommendation([], None, True, "No active resumes uploaded.")
    matches = sorted((score_resume(r, job_title, job_skills, job_text) for r in active), key=lambda m: (-m.score, m.resume_id))
    best = matches[0]
    if best.score < LOW_CONFIDENCE_SCORE:
        return Recommendation(
            matches, best.resume_id, True, f"Low confidence (best score {best.score} < {LOW_CONFIDENCE_SCORE}); please choose."
        )
    if len(matches) > 1 and best.score - matches[1].score < CLOSE_MARGIN:
        return Recommendation(
            matches,
            best.resume_id,
            True,
            f"'{best.label}' ({best.score}) and '{matches[1].label}' ({matches[1].score}) are close; please choose.",
        )
    return Recommendation(matches, best.resume_id, False, f"'{best.label}' is the clear best match ({best.score}).")


def all_resumes(db: Session) -> list[Resume]:
    return list(db.scalars(select(Resume).order_by(Resume.label)).all())
