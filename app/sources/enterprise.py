"""Adapters for large-company career sites, ported from the Job Alert script (``job_alert.py``).

These read the same JSON that each company's own careers website loads in the browser:

* Workday (NVIDIA, Salesforce, Adobe, Intel, Walmart, ...) - ``/wday/cxs/<tenant>/<site>/jobs``
* Oracle Recruiting Cloud (JPMorgan Chase, Oracle, Texas Instruments, ...)
* amazon.jobs search JSON
* Google Careers results page (embedded JSON)

They are not documented public APIs, so unlike Greenhouse/Lever they **enforce robots.txt**, run slowly
(Workday blocks clients that send requests faster than about one every 4 seconds for 30-40 minutes), and read
only the newest few pages. A 429/403 stops the run; nothing is retried aggressively.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

from app.services.normalize import collapse_ws, html_to_text
from app.sources.base import ConfigField, FetchError, ParseError, PoliteHttp, RawJob, SourceAdapter, register

# Same values as job_alert.py. Do not lower WORKDAY_GAP: Workday blocks fast clients.
WORKDAY_GAP = 4.0
WORKDAY_MAX_PAGES = 5  # 20 jobs a page, newest first
ORACLE_MAX_PAGES = 5  # 100 jobs a page
AMAZON_MAX_PAGES = 3  # 100 jobs a page
GOOGLE_MAX_PAGES = 1  # google.com/robots.txt disallows the page= parameter, so only the first 20 (newest) jobs
DEFAULT_MAX_AGE_DAYS = 14  # stop paging once a page only has jobs older than this

LOCALE_RE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2})?$")


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _max_age(config: dict[str, Any]) -> int:
    try:
        return max(1, min(60, int(str(config.get("max_age_days") or DEFAULT_MAX_AGE_DAYS))))
    except ValueError:
        return DEFAULT_MAX_AGE_DAYS


def _loads(text: str, what: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as exc:
        raise ParseError(f"{what} did not return JSON") from exc


def _slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def workday_days(s: str | None) -> int | None:
    """'Posted Today' -> 0, 'Posted Yesterday' -> 1, 'Posted 30+ Days Ago' -> 30."""
    s = (s or "").lower()
    if "today" in s:
        return 0
    if "yesterday" in s:
        return 1
    m = re.search(r"(\d+)\+?\s*day", s)
    return int(m.group(1)) if m else None


def _newest_first(ages: list[int]) -> bool:
    # One out-of-order job is allowed: some sites pin an old "featured" job on top.
    return sum(1 for a, b in zip(ages, ages[1:], strict=False) if b < a - 1) <= 1


def parse_workday_url(url: str) -> dict[str, str]:
    """``https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite`` -> api/web base URLs."""
    u = urlsplit(url if "://" in url else "https://" + url)
    host = (u.hostname or "").lower()
    parts = [p for p in u.path.split("/") if p]
    if parts and LOCALE_RE.match(parts[0]):
        parts = parts[1:]
    if host.endswith(".myworkdaysite.com"):
        if len(parts) < 3 or parts[0] != "recruiting":
            raise ValueError("Workday link should look like https://wd1.myworkdaysite.com/recruiting/<company>/<site>")
        tenant, site = parts[1], parts[2]
        web = f"https://{host}/recruiting/{tenant}/{site}"
    elif host.endswith(".myworkdayjobs.com"):
        if not parts:
            raise ValueError("Workday link is missing the site name, e.g. https://company.wd1.myworkdayjobs.com/External")
        tenant, site = host.split(".")[0], parts[0]
        web = f"https://{host}/{site}"
    else:
        raise ValueError("Not a Workday careers link (myworkdayjobs.com / myworkdaysite.com)")
    return {"api": f"https://{host}/wday/cxs/{tenant}/{site}", "web": web, "tenant": tenant, "site": site}


# ---------------------------------------------------------------- Workday


@register
class WorkdayAdapter(SourceAdapter):
    adapter_type = "workday"
    label = "Workday careers site (NVIDIA, Salesforce, Adobe, Intel, Walmart...)"
    kind = "careers_page"
    requires_robots = True
    supports_detail = True
    default_rate_limit = WORKDAY_GAP
    terms_notes = (
        "Reads the job list the company's Workday careers site loads in your browser. Not a documented public API: "
        "robots.txt is enforced, requests are at least 4 seconds apart, and only the newest pages are read. "
        "Workday blocks clients that go faster for 30-40 minutes; if that happens the source pauses and retries later."
    )
    config_fields = [
        ConfigField("careers_url", "Workday careers URL", placeholder="https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"),
        ConfigField("company_name", "Company display name", required=False),
        ConfigField("search_text", "Search text", required=False, help="Optional, e.g. 'software' to only list matching jobs"),
        ConfigField("max_details", "Max description requests per run", required=False, placeholder="12"),
        ConfigField("max_age_days", "Stop after jobs older than (days)", required=False, placeholder="14"),
    ]

    def build_url(self, config: dict[str, Any]) -> str:
        return parse_workday_url(str(config.get("careers_url", ""))).get("web", "")

    def validate_config(self, config: dict[str, Any]) -> list[str]:
        errors = super().validate_config(config)
        if not errors:
            try:
                parse_workday_url(str(config["careers_url"]))
            except ValueError as exc:
                errors.append(str(exc))
        return errors

    def fetch(self, http: PoliteHttp, config: dict[str, Any]) -> list[RawJob]:
        http.min_interval = max(http.min_interval, WORKDAY_GAP)
        loc = parse_workday_url(str(config["careers_url"]))
        out: list[RawJob] = []
        listing = loc["api"] + "/jobs"
        for page in range(WORKDAY_MAX_PAGES):
            body = {"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": str(config.get("search_text") or "")}
            resp = http.post_json(listing, body, check_robots=self.requires_robots)
            jobs, ages, count = self.parse_page(resp.text, config, loc, loc["web"])
            out.extend(jobs)
            if count < 20 or (ages and _newest_first(ages) and max(ages) > _max_age(config)):
                break
        return out

    def parse_page(
        self, payload: str, config: dict[str, Any], loc: dict[str, str], listing_url: str
    ) -> tuple[list[RawJob], list[int], int]:
        data = _loads(payload, "Workday")
        if not isinstance(data, dict) or "jobPostings" not in data:
            raise ParseError("Workday response missing 'jobPostings'")
        company = config.get("company_name") or loc["tenant"].title()
        now = _now()
        jobs, ages = [], []
        posts = data.get("jobPostings") or []
        for p in posts:
            path = p.get("externalPath") or ""
            if not path or not p.get("title"):
                continue
            days = workday_days(p.get("postedOn"))
            ages.append(99 if days is None else days)
            url = loc["web"] + path
            jobs.append(
                RawJob(
                    external_id=path,
                    title=collapse_ws(p["title"]),
                    company=company,
                    location=collapse_ws(p.get("locationsText") or ""),
                    job_url=url,
                    apply_url=url,
                    posted_at=(now - timedelta(days=days)) if days is not None else None,
                    listing_url=listing_url,
                    detail_ref=loc["api"] + path,
                )
            )
        return jobs, ages, len(posts)

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        loc = parse_workday_url(str(config["careers_url"]))
        return self.parse_page(payload, config, loc, listing_url)[0]

    def fetch_detail(self, http: PoliteHttp, job: RawJob, config: dict[str, Any]) -> RawJob:
        if not job.detail_ref:
            return job
        http.min_interval = max(http.min_interval, WORKDAY_GAP)
        data = _loads(http.get(job.detail_ref, check_robots=self.requires_robots).text, "Workday job")
        info = data.get("jobPostingInfo") or {}
        job.description = html_to_text(info.get("jobDescription") or "")
        locs = [info.get("location") or ""] + list(info.get("additionalLocations") or [])
        if any(locs):
            job.location = " | ".join(x for x in locs if x)
        if info.get("startDate") and job.posted_at is None:
            from app.sources.base import parse_iso

            job.posted_at = parse_iso(info["startDate"])
        return job


# ---------------------------------------------------------------- Oracle Recruiting Cloud


@register
class OracleRecruitingAdapter(SourceAdapter):
    adapter_type = "oracle"
    label = "Oracle Recruiting Cloud (JPMorgan Chase, Oracle, Texas Instruments...)"
    kind = "careers_page"
    requires_robots = True
    default_rate_limit = 2.0
    terms_notes = (
        "Reads the requisition list the company's Oracle Recruiting careers site loads in your browser, newest first. "
        "robots.txt is enforced and at most 5 pages are read per run."
    )
    config_fields = [
        ConfigField(
            "careers_url", "Oracle careers URL", placeholder="https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001"
        ),
        ConfigField("company_name", "Company display name", required=False),
        ConfigField("max_age_days", "Stop after jobs older than (days)", required=False, placeholder="14"),
    ]

    @staticmethod
    def _site(config: dict[str, Any]) -> tuple[str, str]:
        u = urlsplit(str(config.get("careers_url", "")))
        parts = [p for p in u.path.split("/") if p]
        host = (u.hostname or "").lower()
        if not host.endswith("oraclecloud.com") or "sites" not in parts or parts.index("sites") + 1 >= len(parts):
            raise ValueError("Oracle link should look like https://<host>.oraclecloud.com/hcmUI/CandidateExperience/en/sites/<SITE>")
        return host, parts[parts.index("sites") + 1]

    def validate_config(self, config: dict[str, Any]) -> list[str]:
        errors = super().validate_config(config)
        if not errors:
            try:
                self._site(config)
            except ValueError as exc:
                errors.append(str(exc))
        return errors

    def build_url(self, config: dict[str, Any]) -> str:
        host, site = self._site(config)
        return f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}"

    def _api(self, config: dict[str, Any], offset: int) -> str:
        host, site = self._site(config)
        return (
            f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
            f"?onlyData=true&expand=requisitionList.secondaryLocations&finder=findReqs;"
            f"siteNumber={site},sortBy=POSTING_DATES_DESC,limit=100,offset={offset}"
        )

    def fetch(self, http: PoliteHttp, config: dict[str, Any]) -> list[RawJob]:
        out: list[RawJob] = []
        seen: set[str] = set()
        for page in range(ORACLE_MAX_PAGES):
            url = self._api(config, page * 100)
            jobs = [
                j
                for j in self.parse(http.get(url, check_robots=self.requires_robots).text, config, self.build_url(config))
                if j.external_id not in seen
            ]
            seen.update(j.external_id for j in jobs)
            out.extend(jobs)
            ages = [(_now() - j.posted_at).days if j.posted_at else 99 for j in jobs]
            if len(jobs) < 100 or (ages and max(ages) > _max_age(config)):
                break
        return out

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        data = _loads(payload, "Oracle Recruiting")
        if not isinstance(data, dict) or "items" not in data:
            raise ParseError("Oracle response missing 'items'")
        host, site = self._site(config)
        company = config.get("company_name") or host.split(".")[0].upper()
        items = data.get("items") or [{}]
        out = []
        for j in (items[0] or {}).get("requisitionList") or []:
            jid = str(j.get("Id") or "")
            if not jid or not j.get("Title"):
                continue
            try:
                posted: datetime | None = datetime.strptime((j.get("PostedDate") or "")[:10], "%Y-%m-%d")
            except ValueError:
                posted = None
            locs = [j.get("PrimaryLocation") or ""] + [s.get("Name") or "" for s in j.get("secondaryLocations") or []]
            url = f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{jid}"
            out.append(
                RawJob(
                    external_id=jid,
                    title=collapse_ws(j["Title"]),
                    company=company,
                    location=" | ".join(dict.fromkeys(x for x in locs if x)),
                    description=collapse_ws(f"{j.get('ShortDescriptionStr') or ''} {j.get('ExternalQualificationsStr') or ''}"),
                    job_url=url,
                    apply_url=url,
                    posted_at=posted,
                    listing_url=listing_url,
                )
            )
        return out


# ---------------------------------------------------------------- Amazon


@register
class AmazonJobsAdapter(SourceAdapter):
    adapter_type = "amazon"
    label = "amazon.jobs (Amazon / AWS)"
    kind = "careers_page"
    requires_robots = True
    default_rate_limit = 2.0
    terms_notes = "Reads amazon.jobs search results (newest first, up to 300 jobs). robots.txt is enforced."
    config_fields = [
        ConfigField(
            "country", "Country code", required=False, placeholder="IND", help="ISO-3 country code, e.g. IND or USA. Empty = worldwide"
        ),
        ConfigField("search", "Search text", required=False, placeholder="software"),
        ConfigField("max_age_days", "Stop after jobs older than (days)", required=False, placeholder="14"),
    ]

    def build_url(self, config: dict[str, Any], offset: int = 0) -> str:
        params: dict[str, Any] = {"base_query": str(config.get("search") or ""), "sort": "recent", "result_limit": 100, "offset": offset}
        if config.get("country"):
            params["country"] = str(config["country"]).upper()[:3]
        return "https://www.amazon.jobs/en/search.json?" + urlencode(params)

    def fetch(self, http: PoliteHttp, config: dict[str, Any]) -> list[RawJob]:
        out: list[RawJob] = []
        for page in range(AMAZON_MAX_PAGES):
            url = self.build_url(config, page * 100)
            jobs = self.parse(http.get(url, check_robots=self.requires_robots).text, config, url)
            out.extend(jobs)
            ages = [(_now() - j.posted_at).days if j.posted_at else 99 for j in jobs]
            if len(jobs) < 100 or (ages and min(ages) > _max_age(config)):
                break
        return out

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        data = _loads(payload, "amazon.jobs")
        if not isinstance(data, dict) or "jobs" not in data:
            raise ParseError("amazon.jobs response missing 'jobs'")
        out = []
        for j in data.get("jobs") or []:
            jid = str(j.get("id_icims") or j.get("id") or "")
            if not jid or not j.get("title"):
                continue
            try:
                posted: datetime | None = datetime.strptime(re.sub(r"\s+", " ", j.get("posted_date") or ""), "%B %d, %Y")
            except ValueError:
                posted = None
            url = "https://www.amazon.jobs" + (j.get("job_path") or f"/en/jobs/{jid}")
            desc = " ".join(html_to_text(j.get(k) or "") for k in ("description", "basic_qualifications", "preferred_qualifications"))
            out.append(
                RawJob(
                    external_id=jid,
                    title=collapse_ws(j["title"]),
                    company=j.get("company_name") or "Amazon",
                    location=collapse_ws(j.get("normalized_location") or j.get("location") or ""),
                    description=collapse_ws(desc),
                    job_url=url,
                    apply_url=url,
                    posted_at=posted,
                    listing_url=listing_url,
                )
            )
        return out


# ---------------------------------------------------------------- Google


def _at(row: Any, *idx: int) -> Any:
    for i in idx:
        if not isinstance(row, list) or i >= len(row):
            return None
        row = row[i]
    return row


GOOGLE_DATA_RE = re.compile(r"AF_initDataCallback\(\{key: 'ds:1'.*?data:(.*?), sideChannel: \{\}\}\);</script>", re.S)


@register
class GoogleCareersAdapter(SourceAdapter):
    adapter_type = "google"
    label = "Google Careers"
    kind = "careers_page"
    requires_robots = True
    default_rate_limit = 3.0
    terms_notes = (
        "Reads the job data embedded in Google's careers results page: the newest 20 jobs only, because Google's "
        "robots.txt disallows paging (page=). Narrow it with Search text / Location. robots.txt is "
        "enforced. If Google changes its page format the source fails with a clear error instead of guessing."
    )
    config_fields = [
        ConfigField("location", "Location", required=False, placeholder="India"),
        ConfigField("search", "Search text", required=False, placeholder="software engineer"),
        ConfigField("max_age_days", "Stop after jobs older than (days)", required=False, placeholder="14"),
    ]

    def build_url(self, config: dict[str, Any], page: int = 1) -> str:
        params: dict[str, Any] = {"sort_by": "date"}
        if page > 1:  # never used while GOOGLE_MAX_PAGES == 1 (robots.txt disallows page=)
            params["page"] = page
        if config.get("location"):
            params["location"] = str(config["location"])
        if config.get("search"):
            params["q"] = str(config["search"])
        return "https://www.google.com/about/careers/applications/jobs/results?" + urlencode(params)

    def fetch(self, http: PoliteHttp, config: dict[str, Any]) -> list[RawJob]:
        out: list[RawJob] = []
        seen: set[str] = set()
        for page in range(1, GOOGLE_MAX_PAGES + 1):
            url = self.build_url(config, page)
            jobs = [j for j in self.parse(http.get(url, check_robots=self.requires_robots).text, config, url) if j.external_id not in seen]
            seen.update(j.external_id for j in jobs)
            out.extend(jobs)
            ages = [(_now() - j.posted_at).days if j.posted_at else 99 for j in jobs]
            if len(jobs) < 20 or (ages and max(ages) > _max_age(config)):
                break
        return out

    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]:
        m = GOOGLE_DATA_RE.search(payload)
        try:
            rows = json.loads(m.group(1))[0] or [] if m else None
        except (ValueError, IndexError, TypeError):
            rows = None
        if rows is None:
            raise FetchError("Google changed its careers page format; this adapter needs an update")
        out = []
        for r in rows:
            jid, title = _at(r, 0), _at(r, 1)
            if not jid or not title:
                continue
            ts = _at(r, 13, 0) or _at(r, 12, 0)
            posted = datetime.fromtimestamp(ts, UTC).replace(tzinfo=None) if isinstance(ts, int | float) else None
            locs = [loc[0] for loc in (_at(r, 9) or []) if isinstance(loc, list) and loc and loc[0]]
            quals = " ".join(x for x in (_at(r, 3, 1), _at(r, 4, 1), _at(r, 19, 1)) if isinstance(x, str))
            url = f"https://www.google.com/about/careers/applications/jobs/results/{jid}-{_slugify(title)}"
            out.append(
                RawJob(
                    external_id=str(jid),
                    title=collapse_ws(title),
                    company="Google",
                    location=" | ".join(locs),
                    description=html_to_text(quals),
                    job_url=url,
                    apply_url=url,
                    posted_at=posted,
                    listing_url=listing_url,
                )
            )
        return out
