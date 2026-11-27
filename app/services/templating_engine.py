"""Rule-based email template rendering. No AI.

Rules:
* ``{variable}`` placeholders are replaced with known, non-empty values.
* A sentence containing a missing/unknown variable is omitted (never rendered with raw braces).
* In the subject, segments separated by " — ", " - ", " | " or ": " that contain a missing
  variable are dropped; if nothing is left the subject is reported as an error.
* Skill lists only contain skills that appear in BOTH the job and the candidate's resume/profile.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.services.skills import canonical_skill, human_join

VAR_RX = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
SUBJECT_SEP = re.compile(r"(\s+[—–-]\s+|\s+\|\s+|:\s+)")

KNOWN_VARIABLES: dict[str, str] = {
    "candidate_name": "Your full name (profile)",
    "recruiter_name": "Contact's name, if known",
    "recruiter_name_or_team": "Contact's first name, or '<Company> Hiring Team'",
    "company": "Company name",
    "job_title": "Job title",
    "skills": "Up to 4 skills from your profile",
    "relevant_skills": "Skills present in both the job and your selected resume/profile",
    "portfolio_url": "Portfolio URL (profile)",
    "github_url": "GitHub URL (profile)",
    "linkedin_url": "LinkedIn URL (profile)",
    "portfolio_or_github_if_available": "Portfolio and/or GitHub links, if set",
    "education": "Education (profile)",
    "graduation_year": "Graduation year (profile)",
    "original_subject": "Subject of the original email (follow-ups)",
    "original_sent_date": "Date the original email was sent (follow-ups)",
}


@dataclass
class RenderResult:
    subject: str
    body: str
    missing: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def warnings(self) -> list[str]:
        out = []
        if self.unknown:
            out.append("Unknown variables (check spelling): " + ", ".join("{" + u + "}" for u in self.unknown))
        if self.dropped:
            out.append(f"{len(self.dropped)} sentence(s) omitted because data was missing: " + ", ".join(self.missing))
        return out


def _resolve(name: str, values: dict[str, str], missing: list[str], unknown: list[str]) -> str | None:
    if name not in KNOWN_VARIABLES:
        if name not in unknown:
            unknown.append(name)
        return None
    val = (values.get(name) or "").strip()
    if not val:
        if name not in missing:
            missing.append(name)
        return None
    return val


def _substitute(fragment: str, values: dict[str, str], missing: list[str], unknown: list[str]) -> str | None:
    ok = True

    def repl(m: re.Match[str]) -> str:
        nonlocal ok
        v = _resolve(m.group(1), values, missing, unknown)
        if v is None:
            ok = False
            return ""
        return v

    out = VAR_RX.sub(repl, fragment)
    return out if ok else None


def render_body(body: str, values: dict[str, str]) -> RenderResult:
    missing: list[str] = []
    unknown: list[str] = []
    dropped: list[str] = []
    out_lines: list[str] = []
    for line in body.replace("\r\n", "\n").split("\n"):
        if not VAR_RX.search(line):
            out_lines.append(line)
            continue
        kept = []
        for sentence in SENTENCE_SPLIT.split(line):
            rendered = _substitute(sentence, values, missing, unknown)
            if rendered is None:
                dropped.append(sentence.strip())
            else:
                kept.append(rendered)
        if kept:
            out_lines.append(" ".join(kept).rstrip())
    text = "\n".join(out_lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return RenderResult(subject="", body=text, missing=missing, unknown=unknown, dropped=dropped)


def render_subject(subject: str, values: dict[str, str]) -> tuple[str, list[str], list[str]]:
    missing: list[str] = []
    unknown: list[str] = []
    parts = SUBJECT_SEP.split(subject.strip())
    segments = parts[0::2]
    seps = parts[1::2]
    kept: list[tuple[str, str]] = []
    for i, seg in enumerate(segments):
        rendered = _substitute(seg, values, missing, unknown)
        if rendered is not None and rendered.strip():
            kept.append((seps[i - 1] if i > 0 else "", rendered.strip()))
    if not kept:
        return "", missing, unknown
    text = kept[0][1] + "".join(sep + seg for sep, seg in kept[1:])
    return text.strip(), missing, unknown


def render(subject: str, body: str, values: dict[str, str]) -> RenderResult:
    res = render_body(body, values)
    subj, s_missing, s_unknown = render_subject(subject, values)
    res.subject = subj
    for m in s_missing:
        if m not in res.missing:
            res.missing.append(m)
    for u in s_unknown:
        if u not in res.unknown:
            res.unknown.append(u)
    if not subj:
        res.errors.append("Subject is empty after rendering; fill in: " + ", ".join(s_missing or ["subject"]))
    if not res.body.strip():
        res.errors.append("Body is empty after rendering.")
    leftover = VAR_RX.findall(res.subject + res.body)
    if leftover:  # defensive: should be impossible
        res.errors.append("Unresolved variables: " + ", ".join(leftover))
    return res


def relevant_skills(job_skills: list[str], candidate_skills: list[str], limit: int = 4) -> list[str]:
    cand = {canonical_skill(s).lower() for s in candidate_skills if s.strip()}
    return [s for s in job_skills if canonical_skill(s).lower() in cand][:limit]


def build_values(
    *,
    profile: Any,
    company: str,
    job_title: str,
    contact_name: str = "",
    job_skills: list[str] | None = None,
    resume_skill_list: list[str] | None = None,
    original_subject: str = "",
    original_sent_date: date | None = None,
) -> dict[str, str]:
    company = company if company and company != "Not listed" else ""
    first = contact_name.strip().split()[0] if contact_name.strip() else ""
    if first.lower() in {"hr", "team", "careers", "recruiter", "hiring"}:
        first = ""
    candidate_skills = list(profile.skills or []) + list(resume_skill_list or [])
    rel = relevant_skills(job_skills or [], candidate_skills)
    links = []
    if profile.portfolio_url:
        links.append(f"Portfolio: {profile.portfolio_url}")
    if profile.github_url:
        links.append(f"GitHub: {profile.github_url}")
    return {
        "candidate_name": profile.full_name or "",
        "recruiter_name": contact_name.strip(),
        "recruiter_name_or_team": first or (f"{company} Hiring Team" if company else "Hiring Team"),
        "company": company,
        "job_title": job_title or "",
        "skills": human_join([canonical_skill(s) for s in (profile.skills or [])][:4]),
        "relevant_skills": human_join(rel),
        "portfolio_url": profile.portfolio_url or "",
        "github_url": profile.github_url or "",
        "linkedin_url": profile.linkedin_url or "",
        "portfolio_or_github_if_available": " | ".join(links),
        "education": profile.education or "",
        "graduation_year": str(profile.graduation_year or ""),
        "original_subject": original_subject,
        "original_sent_date": original_sent_date.strftime("%d %b %Y") if original_sent_date else "",
    }


DEFAULT_TEMPLATES: list[dict[str, str]] = [
    {
        "name": "Fresher application",
        "kind": "application",
        "subject": "Application for {job_title} — {candidate_name}",
        "body": (
            "Hello {recruiter_name_or_team},\n\n"
            "I came across the {job_title} opening at {company} and would like to apply. "
            "I have hands-on experience with {relevant_skills} through academic and personal projects, "
            "and I'm interested in contributing to your team.\n\n"
            "I've attached my resume for your consideration. "
            "I would appreciate the opportunity to discuss whether my skills could be a fit.\n\n"
            "Thank you for your time.\n\n"
            "Regards,\n{candidate_name}\n{portfolio_or_github_if_available}"
        ),
    },
    {
        "name": "Internship application",
        "kind": "internship",
        "subject": "Internship application: {job_title} — {candidate_name}",
        "body": (
            "Hello {recruiter_name_or_team},\n\n"
            "I'm writing to apply for the {job_title} internship at {company}. "
            "I'm completing {education} (graduating {graduation_year}) and have worked with {relevant_skills} in my projects.\n\n"
            "My resume is attached. I'd be glad to learn from your team and contribute where I can, "
            "and I'm happy to share more details about my work if useful.\n\n"
            "Thank you for considering my application.\n\n"
            "Regards,\n{candidate_name}\n{portfolio_or_github_if_available}"
        ),
    },
    {
        "name": "Referral / guidance request",
        "kind": "referral",
        "subject": "Question about the {job_title} role at {company}",
        "body": (
            "Hello {recruiter_name_or_team},\n\n"
            "I noticed the {job_title} opening at {company} and have applied through the official careers page. "
            "I have been building projects with {relevant_skills}.\n\n"
            "If you are open to it, I would appreciate any guidance on what the team looks for in entry-level candidates, "
            "or a referral if you feel my background is a reasonable fit. I've attached my resume for context.\n\n"
            "Thank you for your time either way.\n\n"
            "Regards,\n{candidate_name}\n{portfolio_or_github_if_available}"
        ),
    },
    {
        "name": "Polite follow-up",
        "kind": "followup",
        "subject": "Re: {original_subject}",
        "body": (
            "Hello {recruiter_name_or_team},\n\n"
            "I wanted to follow up on my application for the {job_title} role at {company}, which I sent on {original_sent_date}. "
            "I remain interested in the opportunity and would be glad to share anything else that would help.\n\n"
            "Thank you for your time.\n\n"
            "Regards,\n{candidate_name}"
        ),
    },
]

OPT_OUT_LINE = "If you'd prefer not to receive further emails from me, just reply and let me know."
