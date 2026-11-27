"""Normalization helpers for URLs, companies, titles, locations and work modes."""

from __future__ import annotations

import hashlib
import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = {
    "gh_src",
    "gh_jid_src",
    "source",
    "src",
    "ref",
    "referrer",
    "lever-source",
    "lever-origin",
    "trk",
    "trackingid",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "utm",
    "iis",
    "iisn",
}

COMPANY_SUFFIXES = re.compile(
    r"\b(?:private limited|pvt\.? ltd\.?|pvt|ltd\.?|limited|inc\.?|incorporated|llc|llp|plc|corp\.?|"
    r"corporation|co\.?|gmbh|s\.?a\.?|b\.?v\.?|ag)\b"
)

CITY_ALIASES = {
    "bengaluru": "bangalore",
    "gurugram": "gurgaon",
    "new delhi": "delhi",
    "bombay": "mumbai",
    "madras": "chennai",
    "calcutta": "kolkata",
    "thiruvananthapuram": "trivandrum",
    "visakhapatnam": "vizag",
    "navi mumbai": "mumbai",
    "greater noida": "noida",
    "mysuru": "mysore",
    "cochin": "kochi",
}

INDIA_CITIES = {
    "bangalore",
    "mumbai",
    "pune",
    "hyderabad",
    "chennai",
    "delhi",
    "gurgaon",
    "noida",
    "kolkata",
    "ahmedabad",
    "kochi",
    "coimbatore",
    "jaipur",
    "indore",
    "chandigarh",
    "trivandrum",
    "mysore",
    "nagpur",
    "bhubaneswar",
    "vizag",
    "lucknow",
    "surat",
    "vadodara",
    "mohali",
    "mangalore",
    "madurai",
    "thane",
    "ncr",
    "delhi ncr",
}

FOREIGN_TOKENS = re.compile(
    r"\b(?:united states|usa|u\.s\.a?|us only|us-based|canada|united kingdom|uk|england|london|germany|berlin|"
    r"munich|france|paris|netherlands|amsterdam|ireland|dublin|spain|madrid|barcelona|poland|warsaw|portugal|"
    r"lisbon|sweden|stockholm|switzerland|zurich|singapore|australia|sydney|melbourne|new zealand|japan|tokyo|"
    r"brazil|mexico|argentina|colombia|new york|san francisco|seattle|austin|boston|chicago|los angeles|"
    r"toronto|vancouver|europe|emea|latam|americas|north america|israel|tel aviv|uae|dubai|philippines|"
    r"vietnam|indonesia|malaysia|south africa|nigeria|kenya|egypt|turkey|ukraine|romania)\b"
)
US_STATE_SUFFIX = re.compile(r",\s*(?:[A-Z]{2})\b(?!\w)")

INDIA_ELIGIBLE_REMOTE = re.compile(
    r"\b(?:india|apac|asia|anywhere|worldwide|world-wide|global(?:ly)?|work from anywhere|"
    r"\bist\b|utc\s*\+\s*5:?30|gmt\s*\+\s*5:?30|asia/kolkata)\b"
)


def canonical_url(url: str) -> str:
    """Canonical form for dedup: lowercase scheme/host, drop fragment, tracking params and trailing slash."""
    url = (url or "").strip()
    if not url:
        return ""
    parts = urlsplit(url)
    scheme = (parts.scheme or "https").lower()
    if scheme == "http":
        scheme = "https"
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    port = f":{parts.port}" if parts.port and parts.port not in (80, 443) else ""
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    query_items = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    query = urlencode(sorted(query_items))
    return urlunsplit((scheme, host + port, path, query, ""))


def is_http_url(url: str) -> bool:
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def norm_company(name: str) -> str:
    low = collapse_ws(name).lower().replace("&", " and ")
    low = COMPANY_SUFFIXES.sub(" ", low)
    low = re.sub(r"[^a-z0-9 ]+", " ", low)
    return collapse_ws(low)


def norm_title(title: str) -> str:
    low = collapse_ws(title).lower()
    low = re.sub(r"\bsr\.?\b", "senior", low)
    low = re.sub(r"\bjr\.?\b", "junior", low)
    low = re.sub(r"[^a-z0-9+#/ ]+", " ", low)
    return collapse_ws(low)


def norm_location(location: str) -> str:
    low = collapse_ws(location).lower()
    low = re.sub(r"[^a-z0-9,/ ]+", " ", low)
    for src, dst in CITY_ALIASES.items():
        low = re.sub(rf"\b{re.escape(src)}\b", dst, low)
    low = re.sub(r"\s*,\s*", ", ", low)
    return collapse_ws(low).strip(", ")


def dedup_key(company: str, title: str, location: str) -> str:
    raw = "|".join((norm_company(company), norm_title(title), norm_location(location)))
    return hashlib.sha256(raw.encode()).hexdigest()


def detect_work_mode(*texts: str) -> str:
    """Only returns a mode when it is explicitly stated."""
    joined = " ".join(t or "" for t in texts).lower()
    if re.search(r"\bhybrid\b", joined):
        return "hybrid"
    if re.search(r"\bnot remote\b|\bno remote\b|\bnon-remote\b", joined):
        return "onsite"
    if re.search(r"\bremote\b|\bwork from home\b|\bwfh\b|\btelecommute\b|\bfully distributed\b", joined):
        return "remote"
    if re.search(r"\bon[\s-]?site\b|\bin[\s-]office\b|\bwork from office\b|\bwfo\b", joined):
        return "onsite"
    return ""


def detect_country(location: str) -> str:
    low = norm_location(location)
    if not low:
        return ""
    if "india" in low or any(re.search(rf"\b{re.escape(c)}\b", low) for c in INDIA_CITIES):
        return "India"
    if FOREIGN_TOKENS.search(low) or US_STATE_SUFFIX.search(location or ""):
        return "Outside India"
    return ""


def location_matches(job_location: str, preferred: list[str]) -> str | None:
    """Return the matched preferred location (normalized) or None."""
    low = norm_location(job_location)
    for pref in preferred:
        p = norm_location(pref)
        if p and p != "remote" and re.search(rf"\b{re.escape(p)}\b", low):
            return pref
    return None


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n• ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(markup: str, max_chars: int = 20000) -> str:
    if not markup:
        return ""
    if "<" not in markup and "&" in markup:
        markup = html.unescape(markup)
    if "&lt;" in markup:  # double-escaped HTML (Greenhouse)
        markup = html.unescape(markup)
    parser = _TextExtractor()
    parser.feed(markup)
    text = "".join(parser.parts)
    lines = [collapse_ws(line) for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()[:max_chars]


EMAIL_RX = re.compile(r"(?<![\w.+-])([a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,24})(?![\w-])", re.I)
RECRUIT_LOCALPART = re.compile(r"^(?:careers?|jobs?|hr|hiring|recruit\w*|talent\w*|people|apply|resumes?|cv|placements?)\b")
APPLY_BY_EMAIL_PHRASE = re.compile(
    r"(?:send|email|mail|share|forward|submit)\s+(?:your|the|an?|updated)?\s*(?:resume|cv|application|profile)s?",
    re.I,
)


def published_recruitment_emails(text: str) -> list[str]:
    """Emails that are explicitly published in the text *and* presented as an application/recruiting address.

    Never guesses: an address must literally appear in the source text.
    """
    found: list[str] = []
    if not text:
        return found
    apply_phrase = bool(APPLY_BY_EMAIL_PHRASE.search(text))
    for m in EMAIL_RX.finditer(text):
        email = m.group(1).lower().rstrip(".")
        local = email.split("@", 1)[0]
        if local.startswith(("noreply", "no-reply", "donotreply", "privacy", "abuse", "security", "legal")):
            continue
        if (RECRUIT_LOCALPART.match(local) or apply_phrase) and email not in found:
            found.append(email)
    return found
