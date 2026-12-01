"""Transparent, deterministic matching of your profile + resumes against job openings.

Components (each 0–100 %, shown with the reason):

=================  ======  ===========================================================================================
Component          Weight  Rule
=================  ======  ===========================================================================================
Skills match       40      job skills found in your profile or any resume ÷ job skills (max 10 counted)
Experience match   20      internship/fresher stated → 100; required years ≤ your max → 100 − 15 × years;
                           not listed → 70; more than your max → 20
Project relevance  15      job skills that appear in the PROJECTS / EXPERIENCE sections of your resumes ÷ job skills
Location match     15      the same location / work-mode rules as job scoring (points ÷ 15)
Role match         10      title matches one of your target roles → 100; other technical title → 50; else 0
=================  ======  ===========================================================================================

Overall = weighted average of the components that have data (a component with no data — e.g. a job that lists no
recognised skills — is left out instead of being guessed). Nothing here invents qualifications: it only compares
text that exists in the job and in your own profile/resumes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.models import JobPosting, Resume, UserProfile
from app.services.resumes import Recommendation, recommend_resume, resume_skills
from app.services.scoring import JobFacts, Preferences, _location
from app.services.skills import canonical_skill, extract_skills, is_technical_title, match_roles, skill_in_text

WEIGHTS = {"skills": 40, "experience": 20, "projects": 15, "location": 15, "role": 10}
LABELS = {
    "skills": "Skills match",
    "experience": "Experience match",
    "projects": "Project relevance",
    "location": "Location match",
    "role": "Role match",
}
_PROJECT_HEAD = re.compile(
    r"^\s*(projects?|academic projects|personal projects|key projects|experience|work experience|internships?|"
    r"professional experience)\s*:?\s*$",
    re.I,
)
_ANY_HEAD = re.compile(
    r"^\s*(projects?|academic projects|personal projects|key projects|experience|work experience|internships?|professional experience|"
    r"education|skills|technical skills|certifications?|achievements|summary|objective|profile|publications|activities|languages|"
    r"hobbies|interests|declaration|references)\s*:?\s*$",
    re.I,
)


@dataclass
class Component:
    key: str
    percent: int | None
    detail: str

    @property
    def label(self) -> str:
        return LABELS[self.key]

    @property
    def weight(self) -> int:
        return WEIGHTS[self.key]


@dataclass
class RoleMatch:
    title: str
    overall: int
    components: list[Component]
    job_id: int | None = None
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    resume: dict[str, Any] = field(default_factory=dict)
    rank: str = ""

    @property
    def limited(self) -> bool:
        """Only the role component had data (e.g. a typed title with no description): no meaningful overall score."""
        return all(c.percent is None for c in self.components if c.key != "role")

    def as_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "overall": self.overall,
            "job_id": self.job_id,
            "components": [
                {"key": c.key, "label": c.label, "percent": c.percent, "weight": c.weight, "detail": c.detail} for c in self.components
            ],
            "matched_skills": self.matched_skills,
            "missing_skills": self.missing_skills,
            "resume": self.resume,
            "rank": self.rank,
            "limited": self.limited,
        }

    def explanation(self) -> str:
        parts = [f"{c.label} {c.percent}%" for c in self.components if c.percent is not None]
        return "; ".join(parts)


def project_text(resume: Resume) -> str:
    """Text of the projects / experience / internship sections of a resume (headings detected line by line)."""
    out: list[str] = []
    capturing = False
    for line in (resume.extracted_text or "").splitlines():
        stripped = line.strip(" •-–*\t")
        if _ANY_HEAD.match(stripped):
            capturing = bool(_PROJECT_HEAD.match(stripped))
            continue
        if capturing and stripped:
            out.append(stripped)
    return "\n".join(out)


def candidate_skills(profile: UserProfile, resumes: list[Resume]) -> list[str]:
    skills = [canonical_skill(s) for s in profile.skills or [] if s.strip()]
    for r in resumes:
        skills.extend(resume_skills(r))
    return list(dict.fromkeys(skills))


def _experience(job: JobPosting | None, facts: JobFacts | None, profile: UserProfile) -> Component:
    if facts is None:
        return Component("experience", None, "No job description to compare against")
    exp = facts.experience
    levels = list(profile.experience_levels or [])
    max_years = int(profile.max_experience_years or 0)
    if exp.internship:
        ok = "internship" in levels
        return Component("experience", 100 if ok else 40, "Internship" + ("" if ok else " (internships are not in your experience levels)"))
    if exp.fresher_signal or exp.min_years == 0:
        return Component("experience", 100, "Open to freshers / entry level" + (f": {exp.text}" if exp.text else ""))
    if exp.min_years is None:
        return Component("experience", 70, "Experience requirement not listed")
    if exp.min_years <= max_years:
        pct = max(40, round(100 - 15 * exp.min_years))
        return Component("experience", pct, f"Requires {exp.min_years:g} year(s); within your maximum of {max_years}")
    return Component("experience", 20, f"Requires {exp.min_years:g} year(s); more than your maximum of {max_years}")


def match_job(
    profile: UserProfile,
    resumes: list[Resume],
    title: str,
    job: JobPosting | None = None,
) -> RoleMatch:
    """Score one opening (a discovered job, or just a position title you entered)."""
    active = [r for r in resumes if r.is_active]
    description = job.description if job is not None else ""
    job_skills = list(job.skills or []) if job is not None and job.skills else extract_skills(title)
    facts = None
    if job is not None:
        facts = JobFacts(
            title=job.title,
            company=job.company,
            location=job.location,
            description=description,
            posted_at=job.posted_at,
            closes_at=job.closes_at,
            work_mode=job.work_mode,
        )
    cand = candidate_skills(profile, active)
    cand_text = "\n".join(r.extracted_text or "" for r in active)
    wanted = job_skills[:10]
    matched = [s for s in wanted if s in cand or skill_in_text(s, cand_text)]
    missing = [s for s in wanted if s not in matched]
    comps: list[Component] = []
    if wanted:
        comps.append(
            Component(
                "skills",
                round(100 * len(matched) / len(wanted)),
                f"{len(matched)} of {len(wanted)} required skills: {', '.join(matched) or 'none'}",
            )
        )
    else:
        comps.append(Component("skills", None, "The opening lists no recognised skills"))
    comps.append(_experience(job, facts, profile))
    projects = "\n".join(project_text(r) for r in active)
    if wanted and projects.strip():
        hits = [s for s in wanted if skill_in_text(s, projects)]
        comps.append(
            Component(
                "projects",
                round(100 * len(hits) / len(wanted)),
                f"Your projects/experience use {', '.join(hits) or 'none of the required skills'}",
            )
        )
    else:
        comps.append(
            Component("projects", None, "No project section found in your resumes" if wanted else "No skills to compare with your projects")
        )
    if facts is not None:
        pts, detail, excluded = _location(facts, Preferences.from_profile(profile))
        comps.append(Component("location", 0 if excluded else round(100 * pts / 15), detail))
    else:
        comps.append(Component("location", None, "Location not known for this position"))
    roles = match_roles(title, list(profile.target_roles or []) or None)
    if roles:
        comps.append(Component("role", 100, f"Matches your target role: {', '.join(roles)}"))
    elif is_technical_title(title):
        comps.append(Component("role", 50, "Technical role outside your target roles"))
    else:
        comps.append(Component("role", 0, "Not a technical role"))
    scored = [c for c in comps if c.percent is not None]
    total_w = sum(c.weight for c in scored)
    overall = round(sum(c.percent * c.weight for c in scored if c.percent is not None) / total_w) if total_w else 0
    rec: Recommendation = recommend_resume(active, title, job_skills, f"{title}\n{description}")
    return RoleMatch(
        title=title,
        overall=overall,
        components=comps,
        job_id=job.id if job is not None else None,
        matched_skills=matched,
        missing_skills=missing,
        resume=rec.as_dict(),
    )


def rank(matches: list[RoleMatch]) -> list[RoleMatch]:
    ordered = sorted(matches, key=lambda m: (-m.overall, m.title))
    for i, m in enumerate(ordered):
        m.rank = (
            "Best match"
            if i == 0 and m.overall >= 50
            else "Second best"
            if i == 1 and m.overall >= 50
            else ("Relevant" if m.overall >= 50 else "Weak match")
        )
    return ordered


def find_job_for_title(jobs: list[JobPosting], title: str) -> JobPosting | None:
    """Link a typed position to a discovered opening with (almost) the same title."""
    from rapidfuzz import fuzz

    best: tuple[float, JobPosting | None] = (0.0, None)
    low = title.lower().strip()
    for j in jobs:
        score = fuzz.token_set_ratio(low, j.title.lower())
        if score > best[0]:
            best = (score, j)
    return best[1] if best[0] >= 90 else None
