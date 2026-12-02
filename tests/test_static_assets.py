"""Static files are served under content-hashed URLs so a browser can never run a stale script (new buttons looked dead)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app import templating


def test_static_url_changes_when_the_file_changes(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "js").mkdir()
    f = tmp_path / "js" / "x.js"
    f.write_text("one")
    monkeypatch.setattr(templating, "STATIC_DIR", tmp_path)
    monkeypatch.setattr(templating, "_static_tokens", {})
    first = templating.static_url("js/x.js")
    assert re.fullmatch(r"/static/js/x\.js\?v=[0-9a-f]{10}", first) and templating.static_url("js/x.js") == first
    f.write_text("two!")
    assert templating.static_url("js/x.js") != first
    assert templating.static_url("js/missing.js") == "/static/js/missing.js"


def _assets(html: str) -> list[str]:
    return re.findall(r'(?:src|href)="(/static/(?:js|css)/[^"]+)"', html)


def test_every_page_references_versioned_assets_matching_the_file_content(auth_client) -> None:  # type: ignore[no-untyped-def]
    static = Path(templating.STATIC_DIR)
    for page in ("/", "/outreach", "/settings"):
        urls = _assets(auth_client.get(page).text)
        assert any(u.startswith("/static/js/app.js") for u in urls) and any(u.startswith("/static/css/app.css") for u in urls)
        for url in urls:
            path, _, query = url.partition("?v=")
            assert re.fullmatch(r"[0-9a-f]{10}", query), url  # never an unversioned script/stylesheet link
            assert query == hashlib.sha256((static / path.removeprefix("/static/")).read_bytes()).hexdigest()[:10]


def test_cache_headers(auth_client) -> None:  # type: ignore[no-untyped-def]
    url = next(u for u in _assets(auth_client.get("/").text) if "app.js" in u)
    versioned = auth_client.get(url)
    assert versioned.status_code == 200 and versioned.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert auth_client.get("/static/js/app.js").headers["cache-control"] == "no-cache"  # unversioned: always revalidate
    assert auth_client.get("/").headers["cache-control"] == "no-store"  # pages are never cached
    etag = auth_client.get("/static/js/app.js").headers["etag"]
    assert auth_client.get("/static/js/app.js", headers={"If-None-Match": etag}).status_code == 304  # revalidation is cheap
