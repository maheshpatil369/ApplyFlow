"""Company research from the company's own public website, plus careers-page and ATS discovery.

What it reads (and nothing else):
1. The homepage of the domain you entered: title, meta/OpenGraph description, schema.org ``Organization`` JSON-LD,
   and links (careers, products/services, newsroom/blog).
2. The careers page linked from the homepage (or ``/careers`` / ``/jobs`` on the same site when not linked).
3. Job openings from the official public APIs of Greenhouse, Lever, Ashby and SmartRecruiters when the site links to
   a board on one of them, otherwise schema.org ``JobPosting`` data published on the careers page.

Every value stored records the URL it came from. Missing values stay empty and the UI says "Not found on official
pages" — nothing is guessed, and recruiter emails are never collected here. robots.txt is enforced for website pages
and requests go through :mod:`app.services.safe_http` (public addresses only).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Company, JobPosting, JobSource
from app.services import normalize as nz
from app.services.common import audit, get_profile
from app.services.discovery import upsert_job
from app.services.safe_http import SafeHttp, UnsafeDestination
from app.services.scoring import Preferences
from app.services.skills import extract_skills
from app.sources.adapters import jobpostings_from_html
from app.sources.base import PoliteHttp, RawJob, SourceError, get_adapter

log = logging.getLogger("applyflow.research")

SUPPORTED_ATS = {"greenhouse": "board_token", "lever": "company", "ashby": "board", "smartrecruiters": "company_id"}
ATS_LABELS = {
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "smartrecruiters": "SmartRecruiters",
    "workable": "Workable",
    "recruitee": "Recruitee",
    "zoho_recruit": "Zoho Recruit",
    "keka": "Keka",
    "darwinbox": "Darwinbox",
    "freshteam": "Freshteam",
}
_SLUG = r"([A-Za-z0-9][A-Za-z0-9_.-]{0,99})"
ATS_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("greenhouse", re.compile(r"boards-api\.greenhouse\.io/v1/boards/" + _SLUG, re.I)),
    ("greenhouse", re.compile(r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/embed/job_board(?:/js)?\?for=" + _SLUG, re.I)),
    ("greenhouse", re.compile(r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/(?!embed\b)" + _SLUG, re.I)),
    ("lever", re.compile(r"api\.(?:eu\.)?lever\.co/v0/postings/" + _SLUG, re.I)),
    ("lever", re.compile(r"jobs\.(?:eu\.)?lever\.co/" + _SLUG, re.I)),
    ("ashby", re.compile(r"api\.ashbyhq\.com/posting-api/job-board/" + _SLUG, re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/" + _SLUG, re.I)),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/" + _SLUG, re.I)),
    ("workable", re.compile(r"apply\.workable\.com/" + _SLUG, re.I)),
    ("recruitee", re.compile(r"([a-z0-9-]+)\.recruitee\.com", re.I)),
    ("zoho_recruit", re.compile(r"([a-z0-9-]+)\.zohorecruit\.(?:com|in)", re.I)),
    ("keka", re.compile(r"([a-z0-9-]+)\.keka\.com/careers", re.I)),
    ("darwinbox", re.compile(r"([a-z0-9-]+)\.darwinbox\.in", re.I)),
    ("freshteam", re.compile(r"([a-z0-9-]+)\.freshteam\.com/jobs", re.I)),
]
ATS_SLUG_STOPWORDS = {"embed", "js", "v1", "api", "jobs", "careers", "static", "assets", "cdn", "www", "app", "widget"}
CAREERS_TEXT = re.compile(
    r"\b(careers?|jobs|join (?:us|our team)|work (?:with|at) us|open (?:positions|roles)|we'?re hiring|hiring)\b", re.I
)
CAREERS_PATH = re.compile(r"/(careers?|jobs|join-us|joinus|work-with-us|open-positions|hiring)(?:[/?#.]|$)", re.I)
PRODUCT_PATH = re.compile(r"^/(products?|solutions?|services?|platform|features)(?:/|$)", re.I)
NEWS_HINT = re.compile(r"\b(news(?:room)?|press|blog|announcements?|updates)\b", re.I)
FALLBACK_CAREER_PATHS = ("/careers", "/jobs")
MAX_DESCRIPTION = 600

HttpFactory = Callable[[], SafeHttp]
AtsHttpFactory = Callable[[], PoliteHttp]


class ResearchError(ValueError):
    pass


# ---------------------------------------------------------------- input


def normalize_domain(value: str) -> str:
    """'https://www.Example.com/about' -> 'example.com'. Rejects IPs, localhost and malformed names."""
    text = (value or "").strip().lower()
    if not text:
        raise ResearchError("Enter the company website or domain.")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    host = (parts.hostname or "").rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ResearchError("That domain name is not valid.") from exc
    if not host or "." not in host or len(host) > 253:
        raise ResearchError("Enter a full domain such as example.com.")
    if re.fullmatch(r"[\d.]+", host) or ":" in host:
        raise ResearchError("Enter the company's domain name, not an IP address.")
    labels = host.split(".")
    if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", lbl) for lbl in labels) or not re.fullmatch(
        r"[a-z]{2,24}|xn--[a-z0-9-]+", labels[-1]
    ):
        raise ResearchError("That domain name is not valid.")
    if host in ("localhost",) or host.endswith((".local", ".internal", ".localhost", ".lan")):
        raise ResearchError("Local or internal host names cannot be researched.")
    return host


def _same_site(url: str, domain: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host == domain or host.endswith("." + domain)


def find_or_create_company(db: Session, name: str, domain: str | None) -> Company:
    company = None
    if domain:
        company = db.scalar(select(Company).where(Company.domain == domain))
    if company is None and name:
        company = db.scalar(select(Company).where(Company.norm_name == nz.norm_company(name), Company.domain.is_(None)))
        if company is not None and domain:
            company.domain = domain
    if company is None:
        company = Company(
            name=(name or domain or "Unknown company")[:200],
            norm_name=nz.norm_company(name or domain or ""),
            domain=domain or None,
            website_url=f"https://{domain}" if domain else "",
        )
        db.add(company)
        db.flush()
    elif name and (not company.name or company.name == company.domain):
        company.name = name[:200]
        company.norm_name = nz.norm_company(name)
    return company


# ---------------------------------------------------------------- HTML parsing


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta: dict[str, str] = {}
        self.links: list[tuple[str, str]] = []
        self.ld_json: list[str] = []
        self._in_title = False
        self._in_ld = False
        self._ld_buf: list[str] = []
        self._a_href: str | None = None
        self._a_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key and a.get("content") and key not in self.meta:
                self.meta[key] = a["content"].strip()
        elif tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._in_ld = True
            self._ld_buf = []
        elif tag == "a" and a.get("href"):
            self._a_href = a["href"]
            self._a_text = [a.get("aria-label", ""), a.get("title", "")]

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "script" and self._in_ld:
            self._in_ld = False
            self.ld_json.append("".join(self._ld_buf))
        elif tag == "a" and self._a_href is not None:
            self.links.append((self._a_href, nz.collapse_ws(" ".join(self._a_text))))
            self._a_href = None

    def handle_data(self, data: str) -> None:
        if self._in_title and len(self.title) < 300:
            self.title += data
        if self._in_ld:
            self._ld_buf.append(data)
        if self._a_href is not None and len(self._a_text) < 40:
            self._a_text.append(data)


@dataclass
class PageInfo:
    url: str
    title: str = ""
    description: str = ""
    site_name: str = ""
    organization: dict[str, Any] = field(default_factory=dict)
    links: list[tuple[str, str]] = field(default_factory=list)
    text: str = ""
    html: str = ""


def _iter_ld(node: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(node, list):
        for n in node:
            out.extend(_iter_ld(n))
    elif isinstance(node, dict):
        out.append(node)
        for key in ("@graph", "mainEntity"):
            if key in node:
                out.extend(_iter_ld(node[key]))
    return out


def parse_page(html_text: str, url: str) -> PageInfo:
    parser = _PageParser()
    try:
        parser.feed(html_text or "")
    except Exception:  # malformed HTML must not abort research
        log.info("HTML parse problem on %s", url)
    org: dict[str, Any] = {}
    for block in parser.ld_json:
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        for item in _iter_ld(data):
            types = item.get("@type")
            types = types if isinstance(types, list) else [types]
            if any(str(t) in ("Organization", "Corporation", "LocalBusiness", "OnlineBusiness", "NGO") for t in types) and not org:
                org = item
    links = [
        (urljoin(url, href.strip()), text)
        for href, text in parser.links
        if not href.strip().lower().startswith(("mailto:", "tel:", "javascript:", "#"))
    ]
    return PageInfo(
        url=url,
        title=nz.collapse_ws(parser.title),
        description=parser.meta.get("description", "") or parser.meta.get("og:description", ""),
        site_name=parser.meta.get("og:site_name", ""),
        organization=org,
        links=links,
        text=nz.html_to_text(html_text or "", max_chars=40000),
        html=html_text or "",
    )


def detect_ats(html_text: str, links: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Return [(ats_type, identifier)] found in links and embedded scripts, most specific first, de-duplicated."""
    haystack = (html_text or "") + "\n" + "\n".join(href for href, _ in links)
    found: list[tuple[str, str]] = []
    for ats, rx in ATS_PATTERNS:
        for m in rx.finditer(haystack):
            ident = m.group(1).strip(".-_")
            if not ident or ident.lower() in ATS_SLUG_STOPWORDS:
                continue
            if (ats, ident.lower()) not in {(a, i.lower()) for a, i in found}:
                found.append((ats, ident))
    return found


def find_careers_link(page: PageInfo, domain: str) -> str:
    candidates: list[tuple[int, str]] = []
    for href, text in page.links:
        host = (urlsplit(href).hostname or "").lower()
        is_ats = any(rx.search(href) for _, rx in ATS_PATTERNS)
        if not (is_ats or _same_site(href, domain)):
            continue
        score = 0
        if CAREERS_PATH.search(urlsplit(href).path or ""):
            score += 2
        if CAREERS_TEXT.search(text or ""):
            score += 2
        if host.startswith(("careers.", "jobs.")):
            score += 2
        if is_ats:
            score += 1
        if score:
            candidates.append((score, href.split("#", 1)[0]))
    candidates.sort(key=lambda c: (-c[0], len(c[1])))
    return candidates[0][1] if candidates else ""


def _org_value(org: dict[str, Any], key: str) -> str:
    v = org.get(key)
    if isinstance(v, dict):
        if key == "numberOfEmployees":
            lo, hi, val = v.get("minValue"), v.get("maxValue"), v.get("value")
            if lo and hi:
                return f"{lo}–{hi} employees"
            return f"{val or lo or hi} employees" if (val or lo or hi) else ""
        return str(v.get("name") or v.get("value") or "")
    if isinstance(v, list):
        return ", ".join(str(x.get("name") if isinstance(x, dict) else x) for x in v[:6])
    return str(v or "")


def _products(page: PageInfo, domain: str) -> list[str]:
    names: list[str] = []
    for href, text in page.links:
        path = urlsplit(href).path or ""
        if _same_site(href, domain) and PRODUCT_PATH.search(path) and text and 2 <= len(text) <= 60:
            clean = nz.collapse_ws(text)
            if clean.lower() not in (n.lower() for n in names) and clean.lower() not in ("products", "product", "solutions", "services"):
                names.append(clean)
    return names[:8]


def _news_link(page: PageInfo, domain: str) -> str:
    for href, text in page.links:
        if _same_site(href, domain) and (NEWS_HINT.search(text or "") or NEWS_HINT.search(urlsplit(href).path or "")):
            return href.split("#", 1)[0]
    return ""


def _clip(text: str, n: int = MAX_DESCRIPTION) -> str:
    text = nz.collapse_ws(text)
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


# ---------------------------------------------------------------- research run


@dataclass
class ResearchReport:
    company: Company
    pages_read: list[str] = field(default_factory=list)
    jobs_found: int = 0
    jobs_new: int = 0
    jobs_expired: int = 0
    ats: list[tuple[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)


def default_http_factory() -> SafeHttp:
    return SafeHttp()


def default_ats_http_factory() -> PoliteHttp:
    return PoliteHttp(min_interval=1.0, timeout=20)


def research_company(
    db: Session,
    company: Company,
    *,
    follow_board: bool = True,
    http_factory: HttpFactory | None = None,
    ats_http_factory: AtsHttpFactory | None = None,
    now: datetime | None = None,
    actor: str = "owner",
) -> ResearchReport:
    if not company.domain:
        raise ResearchError("Add the company's website domain to research it.")
    now = now or utcnow()
    report = ResearchReport(company=company)
    sources: dict[str, Any] = {}
    company.research_status = "running"
    db.commit()

    homepage: PageInfo | None = None
    careers: PageInfo | None = None
    with (http_factory or default_http_factory)() as http:
        for root in (f"https://{company.domain}/", f"https://www.{company.domain}/"):
            try:
                resp = http.get(root)
            except UnsafeDestination as exc:
                report.errors.append(str(exc))
                break
            except SourceError as exc:
                report.log.append(f"Homepage {root}: {exc}")
                continue
            homepage = parse_page(resp.text, resp.url)
            report.pages_read.append(resp.url)
            report.log.append(f"Read homepage {resp.url}")
            break

        if homepage is not None:
            careers_url = find_careers_link(homepage, company.domain) or company.careers_url
            if not careers_url:
                for path in FALLBACK_CAREER_PATHS:
                    try:
                        resp = http.get(f"https://{urlsplit(homepage.url).hostname}{path}")
                    except SourceError as exc:
                        report.log.append(f"No careers page at {path}: {exc}")
                        continue
                    careers = parse_page(resp.text, resp.url)
                    careers_url = resp.url
                    report.pages_read.append(resp.url)
                    report.log.append(f"Found careers page at {resp.url} (not linked from the homepage)")
                    break
            elif _same_site(careers_url, company.domain):
                try:
                    resp = http.get(careers_url)
                    careers = parse_page(resp.text, resp.url)
                    careers_url = resp.url
                    report.pages_read.append(resp.url)
                    report.log.append(f"Read careers page {resp.url}")
                except SourceError as exc:
                    report.log.append(f"Careers page {careers_url}: {exc}")
            else:
                report.log.append(f"Careers link points to a hosted job board: {careers_url}")
            if careers_url:
                company.careers_url = careers_url[:1500]
                sources["careers_url"] = homepage.url

    if homepage is not None:
        _apply_profile_fields(company, homepage, careers, sources)

    # ATS detection: homepage + careers page, or what you set manually.
    detected: list[tuple[str, str]] = []
    for page in (homepage, careers):
        if page is not None:
            for item in detect_ats(page.html, page.links):
                if item not in detected:
                    detected.append(item)
    if company.ats_type and company.ats_identifier and (company.ats_type, company.ats_identifier) not in detected:
        detected.insert(0, (company.ats_type, company.ats_identifier))
    report.ats = detected
    supported = [(a, i) for a, i in detected if a in SUPPORTED_ATS]
    if detected and not company.ats_type:
        company.ats_type, company.ats_identifier = (supported or detected)[0]
        company.ats_identifier = company.ats_identifier[:200]
    if detected:
        report.log.append("Job board detected: " + ", ".join(f"{ATS_LABELS.get(a, a)} ({i})" for a, i in detected))

    raws: list[RawJob] = []
    complete_listing = False
    if supported:
        ats, ident = supported[0]
        adapter = get_adapter(ats)
        config = {SUPPORTED_ATS[ats]: ident, "company_name": company.name}
        try:
            with (ats_http_factory or default_ats_http_factory)() as api:
                raws = adapter.fetch(api, config)
                if adapter.supports_detail:
                    for raw in raws[:10]:
                        try:
                            adapter.fetch_detail(api, raw, config)
                        except SourceError as exc:
                            report.log.append(f"Detail for '{raw.title}' unavailable: {exc}")
            complete_listing = adapter.complete_listing
            report.log.append(f"{ATS_LABELS[ats]} public API listed {len(raws)} opening(s)")
            if follow_board:
                _ensure_source(db, company, ats, config, adapter.build_url(config), adapter.label, adapter.terms_notes)
        except SourceError as exc:
            report.errors.append(f"{ATS_LABELS[ats]} board '{ident}': {exc}")
    elif careers is not None:
        raws = jobpostings_from_html(careers.html, careers.url, company.name)
        report.log.append(
            f"Careers page lists {len(raws)} opening(s) as structured schema.org data"
            if raws
            else "Careers page has no structured job data (schema.org JobPosting); openings must be checked on the page itself"
        )
    elif detected:
        report.log.append(
            f"{ATS_LABELS.get(detected[0][0], detected[0][0])} boards are not read automatically; open the careers page to see openings."
        )

    _store_jobs(db, company, raws, now, complete_listing, report)

    if homepage is None and not raws:
        company.research_status = "failed"
        company.research_error = "; ".join(report.errors or report.log[-2:]) or "The website could not be read."
    else:
        company.research_status = "done" if not report.errors else "partial"
        company.research_error = "; ".join(report.errors)[:2000]
    company.research_sources = sources
    company.research_log = (report.log + report.errors)[-40:]
    company.researched_at = now
    audit(db, "company.researched", "company", company.id, actor=actor, pages=len(report.pages_read), jobs=report.jobs_found)
    db.commit()
    return report


def _apply_profile_fields(company: Company, home: PageInfo, careers: PageInfo | None, sources: dict[str, Any]) -> None:
    org = home.organization
    name = str(org.get("name") or home.site_name or "").strip()
    if name and (not company.name or company.name == company.domain):
        company.name = name[:200]
        company.norm_name = nz.norm_company(name)
        sources["name"] = home.url
    description = str(org.get("description") or home.description or "").strip()
    if description:
        company.description = _clip(description)
        sources["description"] = home.url
    industry = _org_value(org, "industry") or _org_value(org, "knowsAbout")
    if industry:
        company.industry = industry[:200]
        sources["industry"] = home.url
    size = _org_value(org, "numberOfEmployees")
    if size:
        company.company_size = size[:100]
        sources["company_size"] = home.url
    products = _products(home, company.domain or "")
    if products:
        company.products = ", ".join(products)
        sources["products"] = home.url
    tech_text = home.text + "\n" + (careers.text if careers else "")
    tech = extract_skills(tech_text)[:12]
    if tech:
        company.tech_focus = tech
        sources["tech_focus"] = careers.url if careers else home.url
    news = _news_link(home, company.domain or "")
    if news:
        sources["news_url"] = news
    company.website_url = home.url.rstrip("/")


def _ensure_source(db: Session, company: Company, ats: str, config: dict[str, Any], url: str, label: str, terms: str) -> None:
    source = db.scalar(select(JobSource).where(JobSource.adapter_type == ats, JobSource.source_url == url))
    if source is None:
        source = JobSource(
            name=f"{company.name} ({ATS_LABELS.get(ats, ats)})"[:200],
            adapter_type=ats,
            source_url=url,
            config=config,
            terms_notes=terms,
            rate_limit_seconds=get_adapter(ats).default_rate_limit,
        )
        db.add(source)
        db.flush()
    company.source_id = source.id


def _store_jobs(db: Session, company: Company, raws: list[RawJob], now: datetime, complete: bool, report: ReportLike) -> None:
    prefs = Preferences.from_profile(get_profile(db))
    seen: set[int] = set()
    for raw in raws:
        if not raw.company or raw.company == "Not listed":
            raw.company = company.name
        result = upsert_job(db, raw, prefs, None, now, origin="research", keep_filtered=True)
        job = result.job
        if job is None:
            continue
        job.company_id = company.id
        if job.source_name in ("", "Research"):
            job.source_name = f"{company.name} careers"
        seen.add(job.id)
        report.jobs_found += 1
        if result.outcome == "new":
            report.jobs_new += 1
    if complete:
        stale = db.scalars(
            select(JobPosting).where(JobPosting.company_id == company.id, JobPosting.status.in_(("New", "Reviewed", "Saved")))
        ).all()
        for job in stale:
            if job.id not in seen:
                job.status = "Expired"
                job.notes = (job.notes + "\n" if job.notes else "") + f"No longer listed on the company's job board as of {now:%Y-%m-%d}."
                report.jobs_expired += 1
    db.flush()


ReportLike = ResearchReport


def company_jobs(db: Session, company: Company, include_closed: bool = False) -> list[JobPosting]:
    stmt = select(JobPosting).where(JobPosting.company_id == company.id)
    if not include_closed:
        stmt = stmt.where(JobPosting.status.not_in(("Expired", "Duplicate")))
    return list(db.scalars(stmt.order_by(JobPosting.relevance_score.desc(), JobPosting.title)).all())
