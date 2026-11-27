"""Transparent, rule-based job relevance scoring and hard filters.

Score components (max points): role 30, experience 20, skills 25, location/work mode 15,
recency 10, include-keyword bonus up to 10. Total is capped at 100. Every point awarded
is explained in the reason breakdown shown to the user.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.services import normalize as nz
from app.services.experience import ExperienceInfo, parse_experience
from app.services.skills import extract_skills, is_technical_title, match_roles, skill_in_text


@dataclass
class Preferences:
    target_roles: list[str] = field(default_factory=list)
    experience_levels: list[str] = field(default_factory=lambda: ["fresher", "entry-level", "0-2 years"])
    max_experience_years: int = 2
    preferred_locations: list[str] = field(default_factory=list)
    country: str = "India"
    allow_international_remote: bool = False
    work_modes: list[str] = field(default_factory=lambda: ["remote", "hybrid", "onsite"])
    skills: list[str] = field(default_factory=list)
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)

    @classmethod
    def from_profile(cls, profile: Any) -> Preferences:
        return cls(
            target_roles=list(profile.target_roles or []),
            experience_levels=list(profile.experience_levels or []),
            max_experience_years=int(profile.max_experience_years or 2),
            preferred_locations=list(profile.preferred_locations or []),
            country=profile.country or "India",
            allow_international_remote=bool(profile.allow_international_remote),
            work_modes=list(profile.work_modes or []),
            skills=list(profile.skills or []),
            include_keywords=list(profile.include_keywords or []),
            exclude_keywords=list(profile.exclude_keywords or []),
        )


@dataclass
class JobFacts:
    title: str
    company: str
    location: str
    description: str
    posted_at: datetime | None = None
    closes_at: datetime | None = None
    work_mode: str = ""
    experience_explicit: str = ""

    def __post_init__(self) -> None:
        if not self.work_mode:
            self.work_mode = nz.detect_work_mode(self.title, self.location, self.description[:3000])
        self.country = nz.detect_country(self.location)
        self.experience: ExperienceInfo = parse_experience(self.title, self.description, self.experience_explicit)
        self.skills: list[str] = extract_skills(f"{self.title}\n{self.description}")


@dataclass
class Evaluation:
    excluded: bool
    exclusion_reason: str
    score: int
    reasons: list[dict[str, Any]]


def _reason(factor: str, points: int, max_points: int, detail: str) -> dict[str, Any]:
    return {"factor": factor, "points": points, "max": max_points, "detail": detail}


def title_prefilter(title: str, prefs: Preferences) -> str:
    """Cheap checks on title only. Returns exclusion reason or ''."""
    low = title.lower()
    exp = parse_experience(title, "")
    if exp.senior_title:
        return "Senior / lead title"
    if not is_technical_title(title):
        return "Non-technical role"
    roles = prefs.target_roles or []
    if roles and not match_roles(low, roles):
        return "Role not in target roles"
    if exp.internship and "internship" not in prefs.experience_levels:
        return "Internship (not in your experience levels)"
    for kw in prefs.exclude_keywords:
        if kw.strip() and re.search(rf"\b{re.escape(kw.strip().lower())}\b", low):
            return f"Excluded keyword: {kw.strip()}"
    return ""


def evaluate(job: JobFacts, prefs: Preferences, now: datetime) -> Evaluation:
    reasons: list[dict[str, Any]] = []

    pre = title_prefilter(job.title, prefs)
    if pre:
        return Evaluation(True, pre, 0, [_reason("Excluded", 0, 0, pre)])
    if job.closes_at and job.closes_at < now:
        return Evaluation(True, "Expired (closing date passed)", 0, [_reason("Excluded", 0, 0, "Closing date passed")])
    desc_low = job.description.lower()
    for kw in prefs.exclude_keywords:
        k = kw.strip().lower()
        if k and re.search(rf"\b{re.escape(k)}\b", desc_low):
            return Evaluation(True, f"Excluded keyword: {kw.strip()}", 0, [_reason("Excluded", 0, 0, f"Contains '{kw}'")])
    exp = job.experience
    if exp.min_years is not None and exp.min_years > prefs.max_experience_years:
        msg = f"Requires {exp.min_years:g}+ years (your max is {prefs.max_experience_years})"
        return Evaluation(True, "Requires too much experience", 0, [_reason("Excluded", 0, 0, msg)])

    # --- location / work mode (hard filters first)
    loc_points, loc_detail, loc_excluded = _location(job, prefs)
    if loc_excluded:
        return Evaluation(True, loc_excluded, 0, [_reason("Excluded", 0, 0, loc_detail)])

    # --- role (30)
    matched_roles = match_roles(job.title, prefs.target_roles or None)
    if matched_roles:
        reasons.append(_reason("Role match", 30, 30, f"Title matches: {', '.join(matched_roles)}"))
    else:
        reasons.append(_reason("Role match", 10, 30, "Technical title, no target roles configured"))

    # --- experience (20)
    if exp.internship:
        reasons.append(_reason("Experience", 20, 20, "Internship"))
    elif exp.fresher_signal or exp.min_years == 0:
        reasons.append(_reason("Experience", 20, 20, f"Fresher/entry-level stated{': ' + exp.text if exp.text else ''}"))
    elif exp.min_years is not None:
        reasons.append(_reason("Experience", 15, 20, f"Requires {exp.min_years:g} year(s) — within your range"))
    else:
        reasons.append(_reason("Experience", 8, 20, "Experience requirement not listed"))

    # --- skills (25)
    profile_skills = [s for s in prefs.skills if s.strip()]
    if profile_skills:
        hay = f"{job.title}\n{job.description}"
        matched = [s for s in profile_skills if skill_in_text(s, hay)]
        if job.skills:
            denom = min(len(job.skills), 8)
            pts = round(25 * min(len(matched), denom) / denom) if denom else 0
        else:
            pts = min(25, 5 * len(matched))
        detail = f"Matched {len(matched)}: {', '.join(matched[:8])}" if matched else "None of your skills mentioned"
        if job.skills:
            detail += f" (job lists {len(job.skills)} known skills)"
        reasons.append(_reason("Skills overlap", pts, 25, detail))
    else:
        reasons.append(_reason("Skills overlap", 0, 25, "Add skills to your profile to score overlap"))

    reasons.append(_reason("Location / work mode", loc_points, 15, loc_detail))

    # --- recency (10)
    if job.posted_at:
        age = (now - job.posted_at).days
        pts = 10 if age <= 3 else 7 if age <= 7 else 4 if age <= 14 else 2 if age <= 30 else 0
        reasons.append(_reason("Recency", pts, 10, f"Posted {max(age, 0)} day(s) ago"))
    else:
        reasons.append(_reason("Recency", 3, 10, "Posted date not listed"))

    # --- include keywords (bonus up to 10)
    hits = [
        k.strip()
        for k in prefs.include_keywords
        if k.strip() and re.search(rf"\b{re.escape(k.strip().lower())}\b", f"{job.title} {job.description}".lower())
    ]
    if hits:
        reasons.append(_reason("Include keywords", min(10, 5 * len(hits)), 10, f"Found: {', '.join(hits)}"))

    score = min(100, sum(int(r["points"]) for r in reasons))
    return Evaluation(False, "", score, reasons)


def _location(job: JobFacts, prefs: Preferences) -> tuple[int, str, str]:
    """Returns (points, detail, exclusion_reason)."""
    mode = job.work_mode
    if mode and prefs.work_modes and mode not in prefs.work_modes:
        return 0, f"Work mode '{mode}' not in your preferences", "Work mode not preferred"

    text = f"{job.location}\n{job.description[:4000]}".lower()
    india_ok = bool(nz.INDIA_ELIGIBLE_REMOTE.search(text))
    home_is_india = (prefs.country or "India").lower() == "india"

    if mode == "remote" or "remote" in job.location.lower():
        if job.country == "India" or (home_is_india and "india" in text):
            return 15, "Remote, India-based or India explicitly eligible", ""
        if job.country == "Outside India" and not india_ok:
            return 0, f"Remote but restricted to '{job.location}'", "Remote role limited to other regions"
        if not prefs.allow_international_remote:
            return 0, "International remote disabled in your preferences", "International remote (disabled)"
        if india_ok:
            return 12, "International remote that explicitly allows your region/time zone", ""
        return 0, "Remote role does not state that your location is eligible", "Remote eligibility not stated"

    if job.country == "Outside India" and home_is_india:
        return 0, f"Location '{job.location}' is outside India", "Location outside preferences"

    if prefs.preferred_locations:
        hit = nz.location_matches(job.location, prefs.preferred_locations)
        if hit:
            return 15, f"Matches preferred location: {hit}", ""
        if not job.location:
            return 5, "Location not listed", ""
        return 0, f"'{job.location}' not in preferred locations", "Location outside preferences"
    if job.country == "India":
        return 12, f"India location ({job.location}); no city preference set", ""
    return 5, "Location unclear" if job.location else "Location not listed", ""
