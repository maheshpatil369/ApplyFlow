"""Settings → Audit log: every entry kept and browsable, with search, type/who/date filters, paging and CSV."""

from __future__ import annotations

import csv
import io
from datetime import timedelta

from app.db import SessionLocal, utcnow
from app.models import AuditLog
from app.services import audit_log
from app.services.audit_log import AuditFilter


def _seed(db, n_old: int = 70) -> None:  # type: ignore[no-untyped-def]
    now = utcnow()
    for i in range(n_old):  # more than the old 60-entry limit
        db.add(
            AuditLog(
                action="settings.sending",
                actor="owner",
                ip="10.0.0.1",
                detail={"mode": "live", "i": i},
                at=now - timedelta(days=10, minutes=i),
            )
        )
    db.add(
        AuditLog(
            action="send.accepted",
            actor="automation",
            entity_type="draft",
            entity_id="42",
            detail={"gmail_id": "gm-77"},
            at=now - timedelta(hours=1),
        )
    )
    db.add(AuditLog(action="auth.login_failed", actor="owner", ip="203.0.113.9", at=now - timedelta(days=2)))
    db.add(
        AuditLog(
            action="quick_send.done",
            actor="owner",
            entity_type="draft",
            entity_id="7",
            detail={"to": "hr@abctech.example.org", "position": "Backend Developer"},
            at=now,
        )
    )
    db.commit()


def test_all_entries_are_kept_and_paged(db) -> None:  # type: ignore[no-untyped-def]
    _seed(db)
    rows, total, pages = audit_log.search(db, AuditFilter())
    assert total == 73 and pages == 2 and len(rows) == 50 and rows[0].action == "quick_send.done"  # newest first
    rows2, _, _ = audit_log.search(db, AuditFilter(page=2))
    assert len(rows2) == 23 and rows2[-1].detail["i"] == 69  # the oldest entry is still there
    assert audit_log.search(db, AuditFilter(page=99))[0] == rows2  # past the end -> last page


def test_search_matches_action_details_ip_and_item_with_all_words(db) -> None:  # type: ignore[no-untyped-def]
    _seed(db)
    assert [a.action for a in audit_log.search(db, AuditFilter(q="hr@abctech"))[0]] == ["quick_send.done"]  # inside details
    assert [a.action for a in audit_log.search(db, AuditFilter(q="gm-77"))[0]] == ["send.accepted"]
    assert [a.action for a in audit_log.search(db, AuditFilter(q="203.0.113"))[0]] == ["auth.login_failed"]  # IP
    assert audit_log.search(db, AuditFilter(q="backend developer"))[1] == 1  # every word must match
    assert audit_log.search(db, AuditFilter(q="backend nonsense"))[1] == 0
    assert audit_log.search(db, AuditFilter(q="LOGIN_FAILED"))[1] == 1  # case-insensitive


def test_type_who_and_date_filters(db) -> None:  # type: ignore[no-untyped-def]
    _seed(db)
    assert audit_log.search(db, AuditFilter(kind="cat:settings"))[1] == 70
    assert audit_log.search(db, AuditFilter(kind="send.accepted"))[1] == 1
    assert audit_log.search(db, AuditFilter(who="automation"))[1] == 1
    today = (utcnow() + timedelta(hours=5, minutes=30)).date().isoformat()  # IST calendar day
    assert audit_log.search(db, AuditFilter(date_from=today))[1] >= 1
    assert audit_log.search(db, AuditFilter(date_to="2000-01-01"))[1] == 0
    assert audit_log.search(db, AuditFilter(date_from="not-a-date"))[1] == 73  # invalid dates are ignored
    kinds = {g["cat"]: g for g in audit_log.kinds(db)}
    assert (
        kinds["settings"]["count"] == 70
        and ("send.accepted", 1) in kinds["send"]["actions"]
        and kinds["auth"]["label"] == "Sign-in & security"
    )


def test_settings_page_shows_search_and_filters(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        _seed(s)
    html = auth_client.get("/settings").text
    section = html[html.index('id="audit"') : html.index('id="version"')]
    for needle in (
        'name="audit_q"',
        'name="audit_kind"',
        'name="audit_who"',
        'name="audit_from"',
        'name="audit_to"',
        "Download CSV",
        "Older",
        "kept in total",
    ):
        assert needle in section, needle
    assert 'href="/drafts/42"' in section or "Page 1 of 2" in section
    filtered = auth_client.get("/settings", params={"audit_q": "hr@abctech", "audit_kind": "cat:quick_send"}).text
    results = filtered.split('id="audit-results"')[1].split('id="version"')[0]
    assert "Showing" in results and "quick_send.done" in results and "settings.sending" not in results
    assert 'value="hr@abctech"' in filtered  # the search box keeps what you typed


def test_live_fragment_and_direct_open(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        _seed(s)
    frag = auth_client.get("/settings/audit", params={"audit_q": "gm-77"}, headers={"HX-Request": "true"})
    assert (
        frag.status_code == 200
        and frag.text.lstrip().startswith('<div id="audit-results">')
        and "send.accepted" in frag.text
        and "<html" not in frag.text
    )
    page2 = auth_client.get("/settings/audit", params={"audit_page": "2"}, headers={"HX-Request": "true"}).text
    assert "Page 2 of 2" in page2 and "Newer" in page2
    direct = auth_client.get("/settings/audit", params={"audit_q": "x"}, follow_redirects=False)
    assert direct.status_code == 303 and direct.headers["location"] == "/settings?audit_q=x#audit"


def test_csv_download_respects_filters(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        _seed(s)
    r = auth_client.get("/settings/audit.csv", params={"audit_kind": "cat:settings"})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][:3] == ["When (UTC)", "Type", "Action"] and len(rows) == 71  # header + all 70, not just one page
    assert {row[2] for row in rows[1:]} == {"settings.sending"}
