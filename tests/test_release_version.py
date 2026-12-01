"""Version shown in Settings: one new release per new deployment / commit / code change, smart date display."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal, utcnow
from app.models import AppRelease
from app.services import release as rel
from app.templating import since, smartdt


@pytest.mark.parametrize(("n", "label"), [(1, "0.1"), (9, "0.9"), (10, "1.0"), (11, "1.1"), (25, "2.5")])
def test_version_label(n: int, label: str) -> None:
    assert rel.version_label(n) == label


def test_same_build_is_recorded_once_and_new_builds_increment(db) -> None:  # type: ignore[no-untyped-def]
    a = rel.BuildIdentity("railway:dep-1", "railway", "abc1234def", "Add HR outreach")
    first = rel.record_release(db, a)
    assert first is not None and first.number == 1 and first.commit_message == "Add HR outreach"
    assert rel.record_release(db, a).number == 1  # a restart of the same deployment
    second = rel.record_release(db, rel.BuildIdentity("railway:dep-2", "railway", "abc1234def"))  # redeploy, same commit
    third = rel.record_release(db, rel.BuildIdentity("git:fff", "git", "fff"))
    assert (second.number, third.number) == (2, 3) and rel.current_release(db).number == 3
    assert db.scalar(select(func.count(AppRelease.id))) == 3


def test_build_identity_prefers_railway_then_env(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    rel.build_identity.cache_clear()
    monkeypatch.setenv("RAILWAY_DEPLOYMENT_ID", "d-42")
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "1234567890")
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_MESSAGE", "Fix resumes")
    ident = rel.build_identity()
    assert (ident.build_id, ident.source, ident.commit_message) == ("railway:d-42", "railway", "Fix resumes")
    rel.build_identity.cache_clear()
    monkeypatch.delenv("RAILWAY_DEPLOYMENT_ID")
    monkeypatch.setenv("APPLYFLOW_BUILD_ID", "b7")
    assert rel.build_identity().build_id == "env:b7"
    rel.build_identity.cache_clear()


def test_code_fingerprint_changes_with_code(tmp_path) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "x.py").write_text("a = 1")
    one = rel.code_fingerprint(tmp_path)
    (tmp_path / "x.py").write_text("a = 2")
    assert rel.code_fingerprint(tmp_path) != one


def test_smart_dates() -> None:
    now = utcnow()
    assert smartdt(now).startswith("Today, ") and since(now) == "just now"
    assert smartdt(now - timedelta(days=1)).startswith("Yesterday, ")
    assert since(now - timedelta(minutes=12)) == "12 minutes ago"
    assert since(now - timedelta(hours=3, minutes=5)) == "3 hours ago"
    assert since(now - timedelta(days=40)) == "5 weeks ago"
    old = smartdt(now - timedelta(days=500))
    assert old[:1].isdigit() and "20" in old


def test_settings_shows_version_at_the_bottom(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        rel.record_release(s, rel.BuildIdentity("railway:a", "railway", "aaaaaaa111", "First deploy"))
        rel.record_release(s, rel.BuildIdentity("railway:b", "railway", "bbbbbbb222", "Resume fix"))
    html = auth_client.get("/settings").text
    assert html.rfind('id="version"') > html.rfind('id="audit"')  # last section of the page
    # the TestClient start-up also recorded this code build, so the newest is the 3rd release
    assert "ApplyFlow v0." in html and "Release history" in html and "Today, " in html
    assert "bbbbbbb" in html and "Resume fix" in html
