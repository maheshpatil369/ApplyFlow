"""Built-in compliant source adapters.

Only documented public job-board APIs, public RSS/Atom feeds, and schema.org JobPosting
data on career pages (robots.txt enforced) are supported. Sites that forbid automated
access (LinkedIn, Indeed, Naukri, Glassdoor, ...) are intentionally not implemented —
use manual URL import or CSV/XLSX import for those.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urljoin

import feedparser

from app.services.normalize import collapse_ws, html_to_text, is_http_url
from app.sources.base import (
    ConfigField,
    ParseError,
    PoliteHttp,
    RawJob,
    SourceAdapter,
    parse_iso,
    register,
)


def _loads(payload: str) -> Any:
    try:
        return json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ParseError(f"Invalid JSON: {exc.msg}") from exc


def _slug(value: str) -> str:
    return quote(str(value).strip().strip("/"), safe="-_.")


# ---------------------------------------------------------------- Greenhouse


@register
class GreenhouseAdapter(SourceAdapter):
    adapter_type = "greenhouse"
    label = "Greenhouse job board (official public API)"
    kind = "official_api"
    complete_listing = True
    default_rate_limit = 2.0
    terms_notes = (
        "Greenhouse Job Board API (boards-api.greenhouse.io) is a documented public, unauthenticated API "
        "intended for displaying a company's open jobs. Use the company's board token from its careers URL "
        "(boards.greenhouse.io/<token>). One request per run."
    )
    config_fields = [
        ConfigField("board_token", "Board token", help="e.g. the 'acme' in boards.greenhouse.io/acme", placeholder="acme"),
        ConfigField("company_name", "Company display name", required=False),
    ]

    def build_url(self, config: dict[str, Any]) -> str:
        return f"https://boards-api.greenhouse.io/v1/boards/{_slug(config['board_token'])}/jobs?content=true"

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        data = _loads(payload)
        if not isinstance(data, dict) or "jobs" not in data:
            raise ParseError("Greenhouse response missing 'jobs'")
        default_company = config.get("company_name") or str(config.get("board_token", "")).replace("-", " ").title()
        jobs = []
        for item in data["jobs"]:
            url = item.get("absolute_url") or ""
            if not url or not item.get("title"):
                continue
            jobs.append(
                RawJob(
                    external_id=str(item.get("id", "")),
                    title=collapse_ws(item["title"]),
                    company=item.get("company_name") or default_company,
                    location=collapse_ws((item.get("location") or {}).get("name", "")),
                    description=html_to_text(item.get("content", "")),
                    job_url=url,
                    apply_url=url,
                    posted_at=parse_iso(item.get("first_published")),
                    listing_url=listing_url,
                    extra={"department": ", ".join(d.get("name", "") for d in item.get("departments") or [] if isinstance(d, dict))},
                )
            )
        return jobs


# ---------------------------------------------------------------- Lever


@register
class LeverAdapter(SourceAdapter):
    adapter_type = "lever"
    label = "Lever postings (official public API)"
    kind = "official_api"
    complete_listing = True
    terms_notes = (
        "Lever Postings API (api.lever.co/v0/postings/<company>) is a documented public endpoint for a "
        "company's published postings. EU-hosted companies use api.eu.lever.co."
    )
    config_fields = [
        ConfigField("company", "Lever company slug", help="e.g. the 'acme' in jobs.lever.co/acme", placeholder="acme"),
        ConfigField("company_name", "Company display name", required=False),
        ConfigField("region", "Region (us or eu)", required=False, placeholder="us"),
    ]

    def build_url(self, config: dict[str, Any]) -> str:
        host = "api.eu.lever.co" if str(config.get("region", "")).lower() == "eu" else "api.lever.co"
        return f"https://{host}/v0/postings/{_slug(config['company'])}?mode=json"

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        data = _loads(payload)
        if not isinstance(data, list):
            raise ParseError("Lever response is not a list")
        company = config.get("company_name") or str(config.get("company", "")).replace("-", " ").title()
        out = []
        for item in data:
            if not item.get("text") or not item.get("hostedUrl"):
                continue
            cats = item.get("categories") or {}
            parts = [item.get("descriptionPlain") or html_to_text(item.get("description", ""))]
            for block in item.get("lists") or []:
                parts.append(block.get("text", ""))
                parts.append(html_to_text(block.get("content", "")))
            parts.append(item.get("additionalPlain") or "")
            wp = (item.get("workplaceType") or "").lower()
            mode = {"remote": "remote", "hybrid": "hybrid", "on-site": "onsite", "onsite": "onsite"}.get(wp, "")
            salary = ""
            sr = item.get("salaryRange") or {}
            if sr.get("min") or sr.get("max"):
                salary = f"{sr.get('currency', '')} {sr.get('min', '')}–{sr.get('max', '')} {sr.get('interval', '')}".strip()
            out.append(
                RawJob(
                    external_id=str(item.get("id", "")),
                    title=collapse_ws(item["text"]),
                    company=company,
                    location=collapse_ws(cats.get("location", "")),
                    description="\n".join(p for p in parts if p).strip(),
                    job_url=item["hostedUrl"],
                    apply_url=item.get("applyUrl") or item["hostedUrl"],
                    posted_at=parse_iso(item.get("createdAt")),
                    work_mode=mode,
                    salary=salary,
                    listing_url=listing_url,
                    extra={"department": cats.get("department") or cats.get("team") or ""},
                )
            )
        return out


# ---------------------------------------------------------------- Ashby


@register
class AshbyAdapter(SourceAdapter):
    adapter_type = "ashby"
    label = "Ashby job board (official public API)"
    kind = "official_api"
    complete_listing = True
    terms_notes = "Ashby public Job Postings API (api.ashbyhq.com/posting-api/job-board/<board>) — documented, public."
    config_fields = [
        ConfigField("board", "Ashby board name", help="e.g. the 'acme' in jobs.ashbyhq.com/acme", placeholder="acme"),
        ConfigField("company_name", "Company display name", required=False),
    ]

    def build_url(self, config: dict[str, Any]) -> str:
        return f"https://api.ashbyhq.com/posting-api/job-board/{_slug(config['board'])}?includeCompensation=true"

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        data = _loads(payload)
        if not isinstance(data, dict) or "jobs" not in data:
            raise ParseError("Ashby response missing 'jobs'")
        company = config.get("company_name") or str(config.get("board", "")).replace("-", " ").title()
        out = []
        for item in data["jobs"]:
            if item.get("isListed") is False or not item.get("title") or not item.get("jobUrl"):
                continue
            locs = [item.get("location") or ""] + [
                (s.get("location") if isinstance(s, dict) else str(s)) or "" for s in item.get("secondaryLocations") or []
            ]
            wp = (item.get("workplaceType") or "").lower()
            mode = "remote" if item.get("isRemote") or wp == "remote" else {"hybrid": "hybrid", "onsite": "onsite"}.get(wp, "")
            comp = (item.get("compensation") or {}).get("compensationTierSummary") or ""
            out.append(
                RawJob(
                    external_id=str(item.get("id", "")),
                    title=collapse_ws(item["title"]),
                    company=company,
                    location=collapse_ws("; ".join(dict.fromkeys(x for x in locs if x))),
                    description=item.get("descriptionPlain") or html_to_text(item.get("descriptionHtml", "")),
                    job_url=item["jobUrl"],
                    apply_url=item.get("applyUrl") or item["jobUrl"],
                    posted_at=parse_iso(item.get("publishedAt")),
                    work_mode=mode,
                    salary=comp,
                    listing_url=listing_url,
                    extra={"department": item.get("department") or item.get("team") or ""},
                )
            )
        return out


# ---------------------------------------------------------------- SmartRecruiters


@register
class SmartRecruitersAdapter(SourceAdapter):
    adapter_type = "smartrecruiters"
    label = "SmartRecruiters postings (official public API)"
    kind = "official_api"
    complete_listing = False  # paginated; only first page fetched
    supports_detail = True
    terms_notes = (
        "SmartRecruiters Posting API (api.smartrecruiters.com/v1/companies/<id>/postings) is public. "
        "Descriptions require one extra request per posting, so details are fetched only for postings that "
        "pass the title filters, capped per run."
    )
    config_fields = [
        ConfigField("company_id", "Company identifier", help="e.g. the 'Acme' in jobs.smartrecruiters.com/Acme"),
        ConfigField("max_details", "Max detail requests per run", required=False, placeholder="20"),
    ]

    def build_url(self, config: dict[str, Any]) -> str:
        return f"https://api.smartrecruiters.com/v1/companies/{_slug(config['company_id'])}/postings?limit=100"

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        data = _loads(payload)
        if not isinstance(data, dict) or "content" not in data:
            raise ParseError("SmartRecruiters response missing 'content'")
        cid = str(config.get("company_id", ""))
        out = []
        for item in data["content"]:
            if not item.get("name") or not item.get("id"):
                continue
            loc = item.get("location") or {}
            location = loc.get("fullLocation") or ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
            mode = "remote" if loc.get("remote") else "hybrid" if loc.get("hybrid") else ""
            url = f"https://jobs.smartrecruiters.com/{_slug(cid)}/{_slug(item['id'])}"
            out.append(
                RawJob(
                    external_id=str(item["id"]),
                    title=collapse_ws(item["name"]),
                    company=(item.get("company") or {}).get("name") or cid,
                    location=collapse_ws(location),
                    job_url=url,
                    apply_url=url,
                    posted_at=parse_iso(item.get("releasedDate")),
                    work_mode=mode,
                    experience_text=(item.get("experienceLevel") or {}).get("label", ""),
                    listing_url=listing_url,
                    detail_ref=item.get("ref") or "",
                    extra={
                        "department": (item.get("department") or {}).get("label", "") if isinstance(item.get("department"), dict) else ""
                    },
                )
            )
        return out

    def fetch_detail(self, http: PoliteHttp, job: RawJob, config: dict[str, Any]) -> RawJob:
        if not job.detail_ref.startswith("https://api.smartrecruiters.com/"):
            return job
        data = _loads(http.get(job.detail_ref, check_robots=False).text)
        sections = ((data.get("jobAd") or {}).get("sections")) or {}
        parts = [
            html_to_text((sections.get(k) or {}).get("text", "")) for k in ("jobDescription", "qualifications", "additionalInformation")
        ]
        job.description = "\n\n".join(p for p in parts if p)
        if data.get("applyUrl"):
            job.apply_url = data["applyUrl"]
        return job


# ---------------------------------------------------------------- Remotive


@register
class RemotiveAdapter(SourceAdapter):
    adapter_type = "remotive"
    label = "Remotive remote jobs (public API)"
    kind = "official_api"
    complete_listing = False
    default_rate_limit = 5.0
    terms_notes = (
        "Remotive public API (remotive.com/api/remote-jobs). Its documentation asks integrators to link back to "
        "Remotive as the source and to keep request volume low — ApplyFlow fetches at most once per scheduled run "
        "and always shows the Remotive listing URL. Many listings are restricted to specific regions; "
        "ApplyFlow filters those unless India/your time zone is explicitly eligible. Re-check the current terms."
    )
    config_fields = [
        ConfigField("category", "Category slug", required=False, placeholder="software-dev"),
        ConfigField("search", "Search term", required=False, placeholder="python"),
    ]

    def build_url(self, config: dict[str, Any]) -> str:
        cat = _slug(config.get("category") or "software-dev")
        url = f"https://remotive.com/api/remote-jobs?category={cat}&limit=100"
        if config.get("search"):
            url += "&search=" + quote(str(config["search"]))
        return url

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        data = _loads(payload)
        if not isinstance(data, dict) or "jobs" not in data:
            raise ParseError("Remotive response missing 'jobs'")
        out = []
        for item in data["jobs"]:
            if not item.get("title") or not item.get("url"):
                continue
            region = item.get("candidate_required_location") or ""
            out.append(
                RawJob(
                    external_id=str(item.get("id", "")),
                    title=collapse_ws(item["title"]),
                    company=item.get("company_name") or "Not listed",
                    location=f"Remote ({region})" if region else "Remote",
                    description=html_to_text(item.get("description", "")),
                    job_url=item["url"],
                    apply_url=item["url"],
                    posted_at=parse_iso(item.get("publication_date")),
                    salary=item.get("salary") or "",
                    work_mode="remote",
                    listing_url="https://remotive.com",
                )
            )
        return out


# ---------------------------------------------------------------- RSS / Atom


@register
class RssAdapter(SourceAdapter):
    adapter_type = "rss"
    label = "RSS / Atom job feed"
    kind = "feed"
    requires_robots = True
    complete_listing = False
    default_rate_limit = 5.0
    terms_notes = (
        "Generic RSS/Atom reader for feeds the publisher offers for syndication. robots.txt is checked for the "
        "feed URL. Confirm the publisher's terms allow personal automated reading before adding a feed."
    )
    config_fields = [
        ConfigField("feed_url", "Feed URL", placeholder="https://example.com/jobs.rss"),
        ConfigField("company_name", "Company name (if the feed is one company)", required=False),
        ConfigField(
            "title_format",
            "Title format",
            required=False,
            help="'company_colon_title' when items look like 'Company: Job title'",
            placeholder="plain",
        ),
        ConfigField("default_location", "Default location", required=False),
    ]

    def build_url(self, config: dict[str, Any]) -> str:
        return str(config["feed_url"]).strip()

    def validate_config(self, config: dict[str, Any]) -> list[str]:
        errors = super().validate_config(config)
        if config.get("feed_url") and not is_http_url(str(config["feed_url"])):
            errors.append("Feed URL must be an http(s) URL")
        return errors

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        feed = feedparser.parse(payload)
        if feed.bozo and not feed.entries:
            raise ParseError(f"Feed could not be parsed: {feed.get('bozo_exception', 'unknown error')}")
        out = []
        for e in feed.entries:
            link = e.get("link") or ""
            title = collapse_ws(e.get("title", ""))
            if not link or not title:
                continue
            company = config.get("company_name") or ""
            if config.get("title_format") == "company_colon_title" and ":" in title:
                company, _, title = (s.strip() for s in title.partition(":"))
            company = company or e.get("author") or "Not listed"
            published = None
            for key in ("published", "updated"):
                if e.get(key):
                    try:
                        published = parsedate_to_datetime(e[key]).astimezone(UTC).replace(tzinfo=None)
                    except (TypeError, ValueError):
                        published = parse_iso(e[key])
                    if published:
                        break
            summary = e.get("summary") or ""
            if e.get("content"):
                summary = e["content"][0].get("value", summary)
            location = config.get("default_location") or e.get("location", "") or e.get("region", "")
            out.append(
                RawJob(
                    external_id=e.get("id") or link,
                    title=title,
                    company=company,
                    location=collapse_ws(str(location)),
                    description=html_to_text(summary),
                    job_url=link,
                    apply_url=link,
                    posted_at=published,
                    listing_url=listing_url,
                )
            )
        return out


# ---------------------------------------------------------------- Careers page (schema.org JobPosting)

_LD_RX = re.compile(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.S | re.I)


def _iter_jobpostings(node: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, list):
        for n in node:
            found.extend(_iter_jobpostings(n))
    elif isinstance(node, dict):
        t = node.get("@type")
        types = t if isinstance(t, list) else [t]
        if "JobPosting" in types:
            found.append(node)
        for key in ("@graph", "itemListElement", "item", "mainEntity"):
            if key in node:
                found.extend(_iter_jobpostings(node[key]))
    return found


def _ld_location(posting: dict[str, Any]) -> str:
    locs = posting.get("jobLocation") or []
    if isinstance(locs, dict):
        locs = [locs]
    names = []
    for loc in locs:
        addr = (loc or {}).get("address") or {}
        if isinstance(addr, str):
            names.append(addr)
            continue
        country = addr.get("addressCountry")
        if isinstance(country, dict):
            country = country.get("name")
        names.append(", ".join(str(x) for x in (addr.get("addressLocality"), addr.get("addressRegion"), country) if x))
    req = posting.get("applicantLocationRequirements")
    if req:
        reqs = req if isinstance(req, list) else [req]
        names.append("Eligible: " + ", ".join(str(r.get("name", "")) if isinstance(r, dict) else str(r) for r in reqs))
    return "; ".join(n for n in names if n)


def jobpostings_from_html(html_text: str, page_url: str, default_company: str = "") -> list[RawJob]:
    out: list[RawJob] = []
    for block in _LD_RX.findall(html_text or ""):
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        for p in _iter_jobpostings(data):
            title = collapse_ws(str(p.get("title") or ""))
            if not title:
                continue
            org = p.get("hiringOrganization") or {}
            company = (org.get("name") if isinstance(org, dict) else str(org)) or default_company or "Not listed"
            url = p.get("url") or page_url
            url = urljoin(page_url, str(url))
            mode = "remote" if str(p.get("jobLocationType", "")).upper() == "TELECOMMUTE" else ""
            exp = p.get("experienceRequirements")
            exp_text = ""
            if isinstance(exp, dict) and exp.get("monthsOfExperience") is not None:
                try:
                    exp_text = f"{float(exp['monthsOfExperience']) / 12:g} years experience"
                except (TypeError, ValueError):
                    exp_text = ""
            elif isinstance(exp, str):
                exp_text = exp
            salary = ""
            bs = p.get("baseSalary")
            if isinstance(bs, dict):
                val = bs.get("value") or {}
                if isinstance(val, dict):
                    lo, hi = val.get("minValue"), val.get("maxValue")
                    amount = f"{lo}–{hi}" if lo and hi else str(val.get("value") or lo or hi or "")
                    salary = f"{bs.get('currency', '')} {amount} {val.get('unitText', '')}".strip()
            ident = p.get("identifier")
            ext_id = ident.get("value") if isinstance(ident, dict) else (ident or url)
            out.append(
                RawJob(
                    external_id=str(ext_id),
                    title=title,
                    company=str(company),
                    location=collapse_ws(_ld_location(p)),
                    description=html_to_text(str(p.get("description") or "")),
                    job_url=url,
                    apply_url=url,
                    posted_at=parse_iso(p.get("datePosted")),
                    closes_at=parse_iso(p.get("validThrough")),
                    salary=salary,
                    work_mode=mode,
                    experience_text=exp_text,
                    listing_url=page_url,
                )
            )
    return out


@register
class CareersPageAdapter(SourceAdapter):
    adapter_type = "careers_page"
    label = "Company careers page (schema.org JobPosting data)"
    kind = "careers_page"
    requires_robots = True
    complete_listing = False
    default_rate_limit = 5.0
    terms_notes = (
        "Reads structured schema.org JobPosting JSON-LD that employers publish on their own career pages. "
        "robots.txt is enforced; one page per run; no crawling, no login, no JavaScript execution. "
        "If the page has no structured data, use manual URL import instead."
    )
    config_fields = [
        ConfigField("page_url", "Careers page URL", placeholder="https://company.com/careers"),
        ConfigField("company_name", "Company name", required=False),
    ]

    def build_url(self, config: dict[str, Any]) -> str:
        return str(config["page_url"]).strip()

    def validate_config(self, config: dict[str, Any]) -> list[str]:
        errors = super().validate_config(config)
        if config.get("page_url") and not is_http_url(str(config["page_url"])):
            errors.append("Careers page URL must be an http(s) URL")
        return errors

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        jobs = jobpostings_from_html(payload, listing_url, config.get("company_name", ""))
        if not jobs:
            raise ParseError("No schema.org JobPosting data found on this page. Use manual import for these jobs.")
        return jobs


# ---------------------------------------------------------------- Manual (imports / pasted URLs)


@register
class ManualAdapter(SourceAdapter):
    adapter_type = "manual"
    label = "Manual entry / CSV / XLSX import"
    kind = "manual"
    terms_notes = "Jobs you add yourself. Nothing is fetched automatically."

    def build_url(self, config: dict[str, Any]) -> str:
        return "manual://local"

    def fetch(self, http: PoliteHttp, config: dict[str, Any]) -> list[RawJob]:
        return []

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        return []


def now_utc() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# Large-company career sites ported from Job Alert (Workday, Oracle, Amazon, Google).
from app.sources import enterprise  # noqa: E402,F401  (registers adapters)
