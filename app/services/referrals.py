"""Referral Finder: LinkedIn people-search links (ported and extended from Job Alert's ``people_links``).

ApplyFlow never fetches LinkedIn. It only builds search URLs that the user opens in their own signed-in
browser, then the user saves the people they choose as contacts by hand.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from app.models import UserProfile

LINKEDIN_PEOPLE = "https://www.linkedin.com/search/results/people/?keywords="


@dataclass(frozen=True)
class ReferralLink:
    key: str
    label: str
    hint: str
    url: str


def people_search_url(*terms: str) -> str:
    q = " ".join(t.strip() for t in terms if t and t.strip())
    return LINKEDIN_PEOPLE + quote(q)


def college_of(profile: UserProfile | None) -> str:
    """The college part of the profile's education ("B.E. Computer, XYZ College" -> "XYZ College")."""
    edu = (profile.education if profile else "") or ""
    if "," in edu:
        parts = [p.strip() for p in edu.split(",") if p.strip()]
        colleges = [p for p in parts if any(w in p.lower() for w in ("college", "university", "institute", "iit", "nit", "iiit", "school"))]
        return (colleges or parts[-1:])[0]
    return edu.strip()


def role_label(role: str) -> str:
    return " ".join(w.upper() if len(w) <= 3 and w not in ("and", "of", "for") else w.capitalize() for w in role.split())


def referral_links(company: str, role: str = "", profile: UserProfile | None = None) -> list[ReferralLink]:
    company = (company or "").strip()
    if not company:
        return []
    role = (role or (profile.target_roles[0] if profile and profile.target_roles else "") or "software engineer").strip()
    region = (profile.country if profile else "") or ""
    college = college_of(profile)
    links: list[ReferralLink] = []
    if college:
        links.append(
            ReferralLink(
                "alumni", f"{college} alumni at {company}", "Warmest intro: people from your college", people_search_url(company, college)
            )
        )
    links += [
        ReferralLink(
            "role", f"{role_label(role)}s at {company}", "People doing the job you want", people_search_url(company, role, region)
        ),
        ReferralLink(
            "senior",
            f"Team leads & managers at {company}",
            "Hiring managers and senior engineers",
            people_search_url(company, f"{role} manager OR lead", region),
        ),
        ReferralLink(
            "recruiter", f"Recruiters at {company}", "Technical / campus recruiters", people_search_url(company, "recruiter", region)
        ),
        ReferralLink(
            "hr",
            f"HR & talent acquisition at {company}",
            "Talent acquisition and HR partners",
            people_search_url(company, "talent acquisition OR HR", region),
        ),
    ]
    return links
