"""Deterministic experience / seniority parsing."""

from __future__ import annotations

import re
from dataclasses import dataclass

SENIOR_TITLE = re.compile(
    r"\b(?:senior|sr|lead|principal|staff|manager|director|head|architect|vp|vice president|chief|cto|"
    r"distinguished|expert|specialist ii+|iii|iv|level\s*[3-9]|l[4-9])\b"
)
INTERN_RX = re.compile(r"\bintern(?:ship)?s?\b|\bapprentice(?:ship)?\b")
FRESHER_RX = re.compile(
    r"\bfreshers?\b|\bentry[\s-]level\b|\bnew grad(?:uate)?s?\b|\brecent graduates?\b|\bcampus\b|\bgraduate program\b|"
    r"\bgraduate engineer\b|\btrainee\b|\bjunior\b|\bjr\b|\b0\s*(?:-|–|to)\s*[12]\s*(?:years?|yrs?)\b|\bno (?:prior )?experience\b|"
    r"\b20(?:2[3-9]) (?:batch|graduates?|pass[\s-]?outs?)\b"
)
_NUM = r"(\d{1,2}(?:\.\d)?)"
YEARS_RX = re.compile(
    rf"(?:(?:minimum|min\.?|at least|atleast|over|more than)\s+(?:of\s+)?)?{_NUM}\s*(?:\+|plus)?\s*"
    rf"(?:(?:-|–|to)\s*{_NUM}\s*\+?\s*)?(?:years?|yrs?)",
    re.I,
)
EXPERIENCE_CONTEXT = re.compile(r"experience|exp\b|work(?:ing)? in|hands[\s-]on|industry", re.I)


@dataclass(frozen=True)
class ExperienceInfo:
    min_years: float | None
    text: str
    fresher_signal: bool
    internship: bool
    senior_title: bool

    @property
    def fresher_eligible(self) -> bool | None:
        if self.senior_title:
            return False
        if self.fresher_signal or self.internship or self.min_years == 0:
            return True
        if self.min_years is not None and self.min_years > 2:
            return False
        return None


def parse_experience(title: str, description: str, explicit: str = "") -> ExperienceInfo:
    title_low = (title or "").lower()
    body = f"{explicit}\n{description or ''}"
    senior = bool(SENIOR_TITLE.search(title_low)) and not re.search(r"\bjunior\b|\bassociate\b", title_low)
    internship = bool(INTERN_RX.search(title_low))
    fresher = bool(FRESHER_RX.search(title_low) or FRESHER_RX.search(body.lower()))

    mins: list[float] = []
    snippets: list[str] = []
    for m in YEARS_RX.finditer(body):
        start, end = max(0, m.start() - 70), min(len(body), m.end() + 70)
        window = body[start:end]
        if not EXPERIENCE_CONTEXT.search(window):
            continue
        low_val = float(m.group(1))
        if low_val > 30:  # e.g. "founded 50 years ago"
            continue
        mins.append(low_val)
        snippets.append(m.group(0).strip())
    min_years = max(mins) if mins else None
    if explicit and min_years is None:
        text = explicit
    elif snippets:
        text = ", ".join(dict.fromkeys(snippets))[:200]
    elif internship:
        text = "Internship"
    elif fresher:
        text = "Fresher / entry-level (stated)"
    else:
        text = ""
    return ExperienceInfo(min_years=min_years, text=text, fresher_signal=fresher, internship=internship, senior_title=senior)
