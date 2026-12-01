"""SSRF-safe HTTP fetching for company research.

Company research takes a domain typed by the owner and fetches pages from it, so every request is validated:

* only ``http``/``https`` on the default ports, no credentials in the URL;
* the host must resolve exclusively to public (globally routable) IP addresses — loopback, private, link-local,
  carrier-grade NAT, multicast and reserved ranges are refused, including IP literals;
* redirects are followed manually (max 5) and every hop is validated again;
* after connecting, the actual peer address is checked too (defeats DNS rebinding between check and connect);
* robots.txt is honoured (RFC 9309: 4xx = no rules, 5xx/unreachable = disallowed);
* per-host politeness interval, timeout and a response size cap; no cookies, no JavaScript, no login.
"""

from __future__ import annotations

import ipaddress
import socket
import time
import urllib.robotparser
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.sources.base import USER_AGENT_TOKEN, FetchError, RobotsDisallowed, SourceError, user_agent

MAX_REDIRECTS = 5
DEFAULT_MAX_BYTES = 2 * 1024 * 1024

Resolver = Callable[[str], list[str]]


class UnsafeDestination(SourceError):
    """The URL points somewhere ApplyFlow must not connect to (private network, odd port, bad scheme)."""


def default_resolver(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as exc:
        raise FetchError(f"Domain does not resolve: {host}") from exc
    return sorted({str(info[4][0]) for info in infos})


def is_public_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(ip.is_global) and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local or ip.is_private)


def validate_url(url: str, resolver: Resolver) -> str:
    """Return the hostname if the URL is safe to fetch, else raise UnsafeDestination."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeDestination("Only http(s) URLs can be researched.")
    if parts.username or parts.password:
        raise UnsafeDestination("URLs with credentials are not allowed.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeDestination("URL has no host.")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeDestination("Invalid port.") from exc
    if port not in (None, 80, 443):
        raise UnsafeDestination("Only the standard web ports (80/443) are allowed.")
    if host in ("localhost",) or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        raise UnsafeDestination("Local/internal host names are not allowed.")
    try:
        ipaddress.ip_address(host.strip("[]"))
        is_literal = True
    except ValueError:
        is_literal = False
    addresses = [host.strip("[]")] if is_literal else resolver(host)
    if not addresses or not all(is_public_ip(a) for a in addresses):
        raise UnsafeDestination(f"{host} resolves to a private or reserved address; refusing to connect.")
    return host


@dataclass
class SafeResponse:
    url: str
    status_code: int
    content_type: str
    text: str


class SafeHttp:
    def __init__(
        self,
        *,
        timeout: float = 15.0,
        min_interval: float = 1.5,
        max_bytes: int = DEFAULT_MAX_BYTES,
        transport: httpx.BaseTransport | None = None,
        resolver: Resolver | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        self.timeout = timeout
        self.min_interval = min_interval
        self.max_bytes = max_bytes
        self.resolver = resolver or default_resolver
        self._sleep = sleep
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._check_peer = transport is None
        self.requests = 0
        self.client = httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            headers={"User-Agent": user_agent(), "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"},
            transport=transport,
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> SafeHttp:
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

    def _peer_ok(self, resp: httpx.Response) -> bool:
        if not self._check_peer:
            return True
        stream = resp.extensions.get("network_stream")
        if stream is None:
            return True
        try:
            addr = stream.get_extra_info("server_addr")
        except Exception:  # pragma: no cover - transport specific
            return True
        return not addr or is_public_ip(str(addr[0]))

    def _raw_get(self, url: str) -> tuple[SafeResponse | None, str]:
        """One validated request without robots.txt. Returns (response, redirect_location)."""
        host = validate_url(url, self.resolver)
        self._throttle(host)
        self.requests += 1
        try:
            with self.client.stream("GET", url) as resp:
                if not self._peer_ok(resp):
                    raise UnsafeDestination(f"{host} connected to a non-public address; refusing.")
                if resp.is_redirect:
                    return None, urljoin(url, resp.headers.get("location", ""))
                chunks: list[bytes] = []
                size = 0
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise FetchError(f"Page too large: {url}")
                    chunks.append(chunk)
                body = b"".join(chunks)
                encoding = resp.charset_encoding or "utf-8"
                return (
                    SafeResponse(
                        url=url,
                        status_code=resp.status_code,
                        content_type=resp.headers.get("content-type", ""),
                        text=body.decode(encoding, "replace"),
                    ),
                    "",
                )
        except httpx.TimeoutException as exc:
            raise FetchError(f"Timed out after {self.timeout:g}s: {url}") from exc
        except httpx.HTTPError as exc:
            raise FetchError(f"Network error ({exc.__class__.__name__}): {url}") from exc

    def _follow(self, url: str) -> SafeResponse:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            resp, location = self._raw_get(current)
            if resp is not None:
                return resp
            if not location:
                raise FetchError(f"Redirect without a location: {current}")
            current = location
        raise FetchError(f"Too many redirects: {url}")

    def _robots_for(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            try:
                resp = self._follow(origin + "/robots.txt")
            except UnsafeDestination:
                raise
            except SourceError:
                self._robots[origin] = None
            else:
                if resp.status_code >= 500:
                    self._robots[origin] = None
                else:
                    parser = urllib.robotparser.RobotFileParser()
                    parser.parse([] if resp.status_code >= 400 else resp.text.splitlines())
                    self._robots[origin] = parser
        return self._robots[origin]

    def get(self, url: str, *, check_robots: bool = True) -> SafeResponse:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            if check_robots:
                rp = self._robots_for(current)
                if rp is None:
                    raise RobotsDisallowed(f"robots.txt could not be read; treating as disallowed: {current}")
                if not rp.can_fetch(USER_AGENT_TOKEN, current):
                    raise RobotsDisallowed(f"Disallowed by robots.txt: {current}")
                delay = rp.crawl_delay(USER_AGENT_TOKEN)
                if delay:
                    self.min_interval = max(self.min_interval, min(float(delay), 30.0))
            resp, location = self._raw_get(current)
            if resp is not None:
                if resp.status_code == 429:
                    raise FetchError(f"Rate limited by {urlsplit(current).hostname} (HTTP 429)")
                if resp.status_code in (401, 403):
                    raise FetchError(f"Access denied (HTTP {resp.status_code}): {current}")
                if resp.status_code >= 400:
                    raise FetchError(f"HTTP {resp.status_code} from {current}")
                return resp
            current = location
        raise FetchError(f"Too many redirects: {url}")
