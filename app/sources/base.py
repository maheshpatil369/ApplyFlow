"""Source adapter framework: polite HTTP client, robots.txt enforcement, adapter registry."""

from __future__ import annotations

import time
import urllib.robotparser
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar
from urllib.parse import urlsplit

import httpx

from app.config import get_settings

USER_AGENT_TOKEN = "ApplyFlow"  # noqa: S105 - robots.txt user-agent token
MAX_RESPONSE_BYTES = 6 * 1024 * 1024


class SourceError(Exception):
    """Base error for a source fetch."""


class RobotsDisallowed(SourceError):
    pass


class RateLimited(SourceError):
    def __init__(self, message: str, retry_after_seconds: int = 3600) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class FetchError(SourceError):
    pass


class ParseError(SourceError):
    pass


@dataclass
class RawJob:
    external_id: str
    title: str
    company: str
    job_url: str
    location: str = ""
    description: str = ""
    apply_url: str = ""
    posted_at: datetime | None = None
    closes_at: datetime | None = None
    salary: str = ""
    work_mode: str = ""
    experience_text: str = ""
    listing_url: str = ""
    detail_ref: str = ""  # adapter-specific pointer for optional detail fetch
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ConfigField:
    name: str
    label: str
    required: bool = True
    help: str = ""
    placeholder: str = ""


def user_agent() -> str:
    contact = get_settings().contact_email_for_user_agent
    suffix = f"; contact: {contact}" if contact else ""
    return f"{USER_AGENT_TOKEN}/1.0 (personal job search assistant{suffix})"


class PoliteHttp:
    """HTTP client wrapper: per-host minimum interval, timeouts, size cap, robots.txt checks.

    No retries against rate limits, no proxy rotation, no stealth headers. A 429 or 403 stops the run.
    """

    def __init__(
        self,
        min_interval: float = 2.0,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        self.min_interval = max(0.0, min_interval)
        self.timeout = timeout
        self._sleep = sleep
        self._last: dict[str, float] = {}
        self._robots: dict[str, tuple[urllib.robotparser.RobotFileParser | None, str]] = {}
        self.client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent(), "Accept": "application/json, application/xml, text/html;q=0.8"},
            transport=transport,
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> PoliteHttp:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _throttle(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            wait = self.min_interval - (time.monotonic() - last)
            if wait > 0:
                self._sleep(wait)
        self._last[host] = time.monotonic()

    def robots_status(self, url: str) -> tuple[bool, str]:
        """Check robots.txt (RFC 9309 semantics). Returns (allowed, note)."""
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            robots_url = origin + "/robots.txt"
            try:
                self._throttle(parts.netloc)
                resp = self.client.get(robots_url)
            except httpx.HTTPError as exc:
                self._robots[origin] = (None, f"robots.txt unreachable ({exc.__class__.__name__}); treating as disallowed")
            else:
                if resp.status_code >= 500:
                    self._robots[origin] = (None, f"robots.txt returned {resp.status_code}; treating as disallowed")
                elif resp.status_code >= 400:
                    empty = urllib.robotparser.RobotFileParser()
                    empty.parse([])
                    self._robots[origin] = (empty, f"robots.txt returned {resp.status_code} (no rules); access allowed")
                else:
                    parsed = urllib.robotparser.RobotFileParser()
                    parsed.parse(resp.text.splitlines())
                    self._robots[origin] = (parsed, "robots.txt rules loaded")
        rp, note = self._robots[origin]
        if rp is None:
            return False, note
        allowed = rp.can_fetch(USER_AGENT_TOKEN, url)
        delay = rp.crawl_delay(USER_AGENT_TOKEN)
        if delay:
            self.min_interval = max(self.min_interval, float(delay))
        return allowed, note if allowed else "Disallowed by robots.txt"

    def get(self, url: str, *, check_robots: bool, params: dict[str, Any] | None = None) -> httpx.Response:
        if check_robots:
            allowed, note = self.robots_status(url)
            if not allowed:
                raise RobotsDisallowed(f"{note}: {url}")
        host = urlsplit(url).netloc
        self._throttle(host)
        try:
            resp = self.client.get(url, params=params)
        except httpx.TimeoutException as exc:
            raise FetchError(f"Timed out after {self.timeout:g}s: {url}") from exc
        except httpx.HTTPError as exc:
            raise FetchError(f"Network error ({exc.__class__.__name__}): {url}") from exc
        return self._check(resp, url, host)

    def post_json(self, url: str, payload: dict[str, Any], *, check_robots: bool) -> httpx.Response:
        """POST a JSON body (search APIs such as Workday's that only accept POST). Same limits as ``get``."""
        if check_robots:
            allowed, note = self.robots_status(url)
            if not allowed:
                raise RobotsDisallowed(f"{note}: {url}")
        host = urlsplit(url).netloc
        self._throttle(host)
        try:
            resp = self.client.post(url, json=payload, headers={"Accept": "application/json", "Content-Type": "application/json"})
        except httpx.TimeoutException as exc:
            raise FetchError(f"Timed out after {self.timeout:g}s: {url}") from exc
        except httpx.HTTPError as exc:
            raise FetchError(f"Network error ({exc.__class__.__name__}): {url}") from exc
        return self._check(resp, url, host)

    @staticmethod
    def _check(resp: httpx.Response, url: str, host: str) -> httpx.Response:
        if resp.status_code == 429:
            retry = resp.headers.get("Retry-After", "")
            seconds = int(retry) if retry.isdigit() else 3600
            raise RateLimited(f"Rate limited by {host} (HTTP 429)", max(seconds, 3600))
        if resp.status_code in (401, 403):
            raise FetchError(f"Access denied by {host} (HTTP {resp.status_code}); source requires permission")
        if resp.status_code >= 400:
            raise FetchError(f"HTTP {resp.status_code} from {url}")
        if len(resp.content) > MAX_RESPONSE_BYTES:
            raise FetchError(f"Response too large from {url}")
        return resp


class SourceAdapter(ABC):
    adapter_type: ClassVar[str]
    label: ClassVar[str]
    kind: ClassVar[str]  # official_api | feed | careers_page | manual
    requires_robots: ClassVar[bool] = False
    complete_listing: ClassVar[bool] = False  # feed lists every open job -> missing jobs can be marked expired
    supports_detail: ClassVar[bool] = False
    default_rate_limit: ClassVar[float] = 2.0
    terms_notes: ClassVar[str] = ""
    config_fields: ClassVar[list[ConfigField]] = []

    @abstractmethod
    def build_url(self, config: dict[str, Any]) -> str: ...

    def fetch(self, http: PoliteHttp, config: dict[str, Any]) -> list[RawJob]:
        url = self.build_url(config)
        resp = http.get(url, check_robots=self.requires_robots)
        return self.parse(resp.text, config, url)

    @abstractmethod
    def parse(self, payload: str, config: dict[str, Any], listing_url: str) -> list[RawJob]: ...

    def fetch_detail(self, http: PoliteHttp, job: RawJob, config: dict[str, Any]) -> RawJob:
        return job

    def validate_config(self, config: dict[str, Any]) -> list[str]:
        errors = []
        for f in self.config_fields:
            if f.required and not str(config.get(f.name, "")).strip():
                errors.append(f"{f.label} is required")
        return errors


REGISTRY: dict[str, SourceAdapter] = {}


def register(adapter_cls: type[SourceAdapter]) -> type[SourceAdapter]:
    REGISTRY[adapter_cls.adapter_type] = adapter_cls()
    return adapter_cls


def get_adapter(adapter_type: str) -> SourceAdapter:
    _ensure_loaded()
    if adapter_type not in REGISTRY:
        raise KeyError(f"Unknown source adapter: {adapter_type}")
    return REGISTRY[adapter_type]


def all_adapters() -> list[SourceAdapter]:
    _ensure_loaded()
    return [a for a in REGISTRY.values() if a.kind != "manual"]


def _ensure_loaded() -> None:
    # Always import (a no-op after the first time): importing a single adapter module elsewhere would otherwise
    # leave REGISTRY non-empty but incomplete.
    from app.sources import adapters  # noqa: F401  (registers adapters)


def parse_iso(value: Any) -> datetime | None:
    """Parse ISO-8601 or epoch-ms into naive UTC."""
    from datetime import UTC

    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            seconds = value / 1000 if value > 10_000_000_000 else value
            return datetime.fromtimestamp(seconds, UTC).replace(tzinfo=None)
        text = str(value).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)
        return dt
    except (ValueError, OverflowError, OSError):
        return None
