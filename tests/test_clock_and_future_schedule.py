"""Header clock, future-only scheduling (browser hints + server rules) and sending with nobody on the website."""

from __future__ import annotations

import dataclasses
import re
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select

from app.db import SessionLocal, utcnow
from app.models import Application, OutreachCampaign, SchedulerLease
from app.services import campaigns as cs
from app.services import drafts as ds
from app.services import scheduler
from app.services.common import get_profile, local_to_utc, to_local
from app.services.outreach import OutreachInput, ScheduleInput, build_campaign, default_start
from app.templating import clock_now, until
from tests.conftest import FakeGmail, connect_gmail, setup_profile, store_resume_fixture


def _local_day(offset_days: int = 0) -> str:
    local = to_local(utcnow())
    assert local is not None
    return (local.date() + timedelta(days=offset_days)).isoformat()


def _prepare(db) -> None:  # type: ignore[no-untyped-def]
    setup_profile(db, send_mode="live")
    connect_gmail(db)
    store_resume_fixture(db, "resume_backend.pdf", "Backend", ["backend developer"])
    db.commit()


def _campaign(db, **sched):  # type: ignore[no-untyped-def]
    c, pf = build_campaign(
        db,
        OutreachInput(
            company_name="ABC",
            domain="",
            emails_text="hr@abc.example.org",
            positions=["Backend Developer"],
            provenance_note="careers page",
            provenance_confirmed=True,
            schedule=ScheduleInput(**{"interval_days": 2, "max_attempts": 3, "max_per_day": 10, **sched}),
        ),
    )
    assert c is not None, pf.errors
    return c


# ---------------------------------------------------------------- clock


def test_clock_now_matches_server_time_in_the_configured_zone() -> None:
    clock = clock_now()
    local = to_local(utcnow())
    assert local is not None
    assert clock["tz"] == "IST" and clock["tz_name"] == "Asia/Kolkata"
    assert clock["date"] == f"{local:%a}, {local.day} {local:%b}"
    assert re.fullmatch(r"\d{1,2}:\d{2} (AM|PM)", str(clock["time"]))
    assert abs(int(clock["ms"]) - utcnow().timestamp() * 1000) < 120_000 + 5.5 * 3600 * 1000  # epoch ms (naive-UTC based)


def test_header_shows_date_and_time_next_to_the_logo(auth_client) -> None:  # type: ignore[no-untyped-def]
    html = auth_client.get("/").text
    side = html[html.index('id="sidebar"') : html.index("<nav")]
    assert "ApplyFlow" in side and "data-clock-date" in side and "data-clock-time" in side and ">IST<" in side
    assert re.search(r'<body[^>]*data-server-now="\d{13}"[^>]*data-tz="Asia/Kolkata"[^>]*data-tz-label="IST"', html)
    assert html.count("data-clock ") >= 2  # sidebar (desktop) + compact top-bar clock (phones)


def test_until_countdown() -> None:
    now = utcnow()
    assert until(now - timedelta(minutes=5)) == "due now"
    assert until(now + timedelta(minutes=12, seconds=30)) == "in 12 minutes"
    assert until(now + timedelta(hours=3, minutes=5)) == "in 3 hours"
    assert until(now + timedelta(days=2, hours=1)) == "in 2 days"


# ---------------------------------------------------------------- defaults and validation


def test_default_start_tracks_current_time_and_is_never_in_the_past() -> None:
    for hour, minute in [(0, 1), (9, 58), (14, 3), (19, 30), (23, 58)]:  # incl. late evening: no more "tomorrow 09:30" jump
        now_local_naive = to_local(utcnow()).replace(hour=hour, minute=minute, second=17)  # type: ignore[union-attr]
        now = local_to_utc(now_local_naive.date(), f"{hour:02d}:{minute:02d}") + timedelta(seconds=17)
        day, hm = default_start(now)
        start = local_to_utc(day, hm)
        assert start >= now + timedelta(minutes=5) and start <= now + timedelta(minutes=10)
        assert int(hm[3:]) % 5 == 0


def test_start_in_the_past_is_rejected_future_and_empty_are_fine() -> None:
    past = ScheduleInput(start_date=_local_day(-1), start_time="10:00")
    assert any("already passed" in e for e in past.validate())
    assert ScheduleInput(start_date=_local_day(1), start_time="10:00").validate() == []
    assert ScheduleInput().validate() == []  # empty = start when activated
    # editing: an unchanged start (campaign already running) is allowed, a changed past start is not
    prev = local_to_utc(_local_day(-3), "09:30")
    assert ScheduleInput(start_date=_local_day(-3), start_time="09:30").validate(previous_start=prev) == []
    assert ScheduleInput(start_date=_local_day(-2), start_time="09:30").validate(previous_start=prev)
    assert ScheduleInput(start_date="2026-13-45", start_time="10:00").validate()


# ---------------------------------------------------------------- web flows


def _post_outreach(client, **over):  # type: ignore[no-untyped-def]
    data = {
        "csrf_token": client.csrf,
        "company_name": "ABC",
        "emails": "hr@abc.example.org",
        "positions": ["Backend Developer"],
        "provenance_note": "careers page",
        "provenance_confirmed": "1",
        "schedule_kind": "interval",
        "interval_days": "2",
        "max_attempts": "3",
        "max_per_day": "3",
        "start_date": _local_day(1),
        "start_time": "10:00",
    }
    data.update(over)
    return client.post("/outreach", data=data, follow_redirects=False)


def test_outreach_form_rejects_a_past_start_time(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        _prepare(s)
    bad = _post_outreach(auth_client, start_date=_local_day(-1), start_time="09:00")
    assert bad.status_code == 422 and "already passed" in bad.text and "Pick a time from now onward" in bad.text
    with SessionLocal() as s:
        assert s.scalar(select(func.count(OutreachCampaign.id))) == 0
    ok = _post_outreach(auth_client)
    assert ok.status_code == 303
    page = auth_client.get("/outreach").text
    assert page.count("data-future-date") == 1 and page.count("data-future-time") == 1


def test_campaign_schedule_edit_and_postpone_reject_the_past(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        _prepare(s)
    cid = int(_post_outreach(auth_client).headers["location"].rsplit("/", 1)[1])
    base = {
        "csrf_token": auth_client.csrf,
        "schedule_kind": "interval",
        "interval_days": "2",
        "max_attempts": "3",
        "max_per_day": "3",
        "pause_recipient_on_reply": "1",
    }
    r = auth_client.post(
        f"/campaigns/{cid}/schedule", data={**base, "start_date": _local_day(-1), "start_time": "08:00"}, follow_redirects=True
    )
    assert "already passed" in r.text
    r = auth_client.post(
        f"/campaigns/{cid}/schedule", data={**base, "start_date": _local_day(2), "start_time": "08:00"}, follow_redirects=True
    )
    assert "Schedule saved" in r.text
    detail = auth_client.get(f"/campaigns/{cid}").text
    assert "data-future-date" in detail and "Will it send on time?" in detail
    with SessionLocal() as s:
        tid = s.get(OutreachCampaign, cid).targets[0].id
    r = auth_client.post(
        f"/campaign-threads/{tid}/reschedule",
        data={"csrf_token": auth_client.csrf, "date": _local_day(-1), "time": "10:00"},
        follow_redirects=True,
    )
    assert "already passed" in r.text
    r = auth_client.post(
        f"/campaign-threads/{tid}/reschedule",
        data={"csrf_token": auth_client.csrf, "date": _local_day(1), "time": "10:00"},
        follow_redirects=True,
    )
    assert "rescheduled" in r.text


def test_manual_followup_reminder_date_cannot_be_in_the_past(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        _prepare(s)
        from tests.conftest import make_app, make_contact

        a = make_app(s, make_contact(s))
        s.commit()
        aid = a.id
    r = auth_client.post(
        f"/followups/app/{aid}/schedule", data={"csrf_token": auth_client.csrf, "next_followup_on": _local_day(-2)}, follow_redirects=True
    )
    assert "already passed" in r.text
    r = auth_client.post(
        f"/followups/app/{aid}/schedule", data={"csrf_token": auth_client.csrf, "next_followup_on": _local_day(2)}, follow_redirects=True
    )
    assert "Follow-up date saved" in r.text
    with SessionLocal() as s:
        assert s.get(Application, aid).next_followup_on.isoformat() == _local_day(2)


def test_started_campaign_shows_its_start_instead_of_an_editable_past_date(auth_client) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as s:
        _prepare(s)
        get_profile(s).automation_opt_in = True
        c = _campaign(s)
        cs.approve(s, c, cs.approval_hash(c), "owner")
        cs.activate(s, c, "owner")
        s.commit()
        cid = c.id
    html = auth_client.get(f"/campaigns/{cid}").text
    assert ">Started<" in html and 's-start"' not in html


def test_activation_with_a_passed_start_means_start_now(db) -> None:  # type: ignore[no-untyped-def]
    _prepare(db)
    get_profile(db).automation_opt_in = True
    c = _campaign(db)
    c.start_at = utcnow() - timedelta(hours=3)  # passed while the owner was reviewing
    cs.approve(db, c, cs.approval_hash(c), "owner")
    cs.activate(db, c, "owner")
    assert c.start_at >= utcnow() - timedelta(seconds=5)


# ---------------------------------------------------------------- sending with nobody on the website


def test_scheduler_job_sends_at_the_scheduled_time_without_any_web_request(db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _prepare(db)
    get_profile(db).automation_opt_in = True
    c = _campaign(db)
    c.start_at = utcnow() + timedelta(hours=2)
    cs.approve(db, c, cs.approval_hash(c), "owner")
    cs.activate(db, c, "owner")
    c.start_at = utcnow() + timedelta(hours=2)  # activate() keeps a future start
    for t in c.targets:
        cs._set_next(t)
    db.commit()
    fake = FakeGmail(db)
    monkeypatch.setattr(ds, "default_gmail_factory", lambda _db: fake)
    scheduler.job_campaigns()  # what the server's background thread calls; no HTTP client, no browser
    assert fake.sent == []  # not yet time
    with SessionLocal() as s2:
        row = s2.get(OutreachCampaign, c.id)
        row.start_at = utcnow() - timedelta(seconds=30)  # the scheduled moment arrives
        for t in row.targets:
            cs._set_next(t)
        s2.commit()
    scheduler.job_campaigns()
    assert len(fake.sent) == 1
    scheduler.job_campaigns()
    assert len(fake.sent) == 1  # and never twice


def test_idle_scheduler_tick_touches_nothing(db) -> None:  # type: ignore[no-untyped-def]
    _prepare(db)
    _campaign(db)  # a draft: not activated
    scheduler.job_campaigns()
    assert db.scalar(select(func.count(SchedulerLease.name))) == 0  # no lease, no writes when nothing is automated


def test_scheduler_checks_every_minute_by_default(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.config import get_settings

    settings = dataclasses.replace(get_settings(), scheduler_enabled=True)
    assert settings.campaign_tick_minutes == 1
    monkeypatch.setattr(scheduler, "get_settings", lambda: settings)
    sched = scheduler.start()
    try:
        assert sched is not None
        job = sched.get_job("campaigns")
        assert job is not None and job.trigger.interval == timedelta(minutes=1)
    finally:
        scheduler.shutdown()


# ---------------------------------------------------------------- readiness checklist


def test_readiness_explains_why_a_campaign_would_not_send(db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import app.config as config

    enabled = dataclasses.replace(config.get_settings(), scheduler_enabled=True)
    monkeypatch.setattr(config, "get_settings", lambda: enabled)
    _prepare(db)
    profile = get_profile(db)
    c = _campaign(db)
    states = {i.label: i.state for i in cs.readiness(db, c).items}
    assert states["Campaign automation is enabled"] == "todo" and states["Campaign is activated"] == "todo"
    profile.automation_opt_in = True
    cs.approve(db, c, cs.approval_hash(c), "owner")
    cs.activate(db, c, "owner")
    db.commit()
    r = cs.readiness(db, c)
    assert r.all_ok and r.next_send_at is not None
    profile.send_mode = "draft_only"
    r = cs.readiness(db, c)
    live = next(i for i in r.items if i.label == "Live mode is ON")
    assert live.state == "problem" and "top bar" in live.detail and not r.all_ok
    assert "Live mode is OFF" in cs.send_blocker(db)
    profile.send_mode = "live"
    c.last_run_at = utcnow() - timedelta(hours=1)
    c.activated_at = utcnow() - timedelta(hours=2)
    beat = next(i for i in cs.readiness(db, c).items if i.label == "Server scheduler is running")
    assert beat.state == "problem" and "is the server running" in beat.detail


# ---------------------------------------------------------------- shipped assets


def test_browser_enforcement_assets_are_shipped() -> None:
    js = (Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "app.js").read_text()
    for needle in ("data-future-date", "data-future-time", "submitGuards", "data-server-now", "[data-clock]"):
        assert needle in js, needle
