"""Turn any careers / job link into a source adapter + config, and read the built-in company directory.

The directory is ``companies.json`` at the project root, shared with the standalone Job Alert script
(``job_alert.py``), so both read the same list of ~145 companies and their job boards.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qs, urlsplit

from app.config import BASE_DIR

DIRECTORY_PATH = BASE_DIR / "companies.json"

SUPPORTED_HINT = (
    "Supported links contain greenhouse.io, lever.co, ashbyhq.com, smartrecruiters.com, myworkdayjobs.com, "
    "oraclecloud.com, amazon.jobs or google.com/about/careers. For other sites use a Careers page source "
    "(schema.org JobPosting) or add jobs manually."
)


def detect_source(url: str, company_name: str = "") -> tuple[str, dict[str, Any]]:
    """Return ``(adapter_type, config)`` for a careers/job link. Raises ValueError when unsupported."""
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    parts = [p for p in u.path.split("/") if p]
    query = parse_qs(u.query)
    name = {"company_name": company_name} if company_name else {}

    if host.endswith(".myworkdayjobs.com") or host.endswith(".myworkdaysite.com"):
        from app.sources.enterprise import parse_workday_url

        loc = parse_workday_url(url)  # raises ValueError with a helpful message
        return "workday", {"careers_url": loc["web"], **name}
    if host.endswith("greenhouse.io"):
        slug = (query.get("for") or [""])[0] or (parts[0] if parts and parts[0] != "embed" else None)
        if slug:
            return "greenhouse", {"board_token": slug, **name}
    if host in ("jobs.lever.co", "jobs.eu.lever.co") and parts:
        return "lever", {"company": parts[0], "region": "eu" if ".eu." in host else "", **name}
    if host == "jobs.ashbyhq.com" and parts:
        return "ashby", {"board": parts[0], **name}
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com") and parts:
        return "smartrecruiters", {"company_id": parts[0]}
    if host.endswith("oraclecloud.com") and "sites" in parts and parts.index("sites") + 1 < len(parts):
        site = parts[parts.index("sites") + 1]
        return "oracle", {"careers_url": f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}", **name}
    if host.endswith("amazon.jobs"):
        return "amazon", {"country": "IND"}
    if host == "careers.google.com" or (host.endswith("google.com") and "careers" in u.path):
        return "google", {"location": "India"}
    raise ValueError("This careers site isn't supported yet. " + SUPPORTED_HINT)


@dataclass
class DirectoryCompany:
    name: str
    aliases: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    careers: str = ""

    @property
    def readable(self) -> bool:
        return bool(self.urls)

    def sources(self) -> list[tuple[str, dict[str, Any]]]:
        out = []
        for url in self.urls:
            try:
                out.append(detect_source(url, self.name))
            except ValueError:
                continue
        return out

    @property
    def platforms(self) -> list[str]:
        return sorted({t for t, _ in self.sources()})

    @property
    def careers_url(self) -> str:
        if self.careers:
            return self.careers
        return self.urls[0] if self.urls else ""


_SUFFIXES = re.compile(r"\b(inc|incorporated|ltd|limited|llc|llp|pvt|private|corp|corporation|co|company|plc|the|india)\b")


def norm_name(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower().replace("&", " and "))
    return " ".join(_SUFFIXES.sub(" ", s).split())


@lru_cache(maxsize=1)
def load_directory() -> tuple[DirectoryCompany, ...]:
    try:
        data = json.loads(DIRECTORY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    out = []
    for c in data.get("companies") or []:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        urls = list(c.get("urls") or ([c["url"]] if c.get("url") else []))
        out.append(DirectoryCompany(name=c["name"], aliases=list(c.get("aliases") or []), urls=urls, careers=c.get("careers") or ""))
    return tuple(sorted(out, key=lambda x: x.name.lower()))


def find_in_directory(name: str) -> DirectoryCompany | None:
    key = norm_name(name)
    if not key:
        return None
    for c in load_directory():
        if key in {norm_name(n) for n in [c.name, *c.aliases]}:
            return c
    return None


def search_directory(q: str) -> list[DirectoryCompany]:
    key = norm_name(q)
    if not key:
        return list(load_directory())
    return [c for c in load_directory() if any(key in norm_name(n) for n in [c.name, *c.aliases])]
