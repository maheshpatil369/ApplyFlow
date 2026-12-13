"""Alembic migrations create the same schema as the models."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.config import BASE_DIR
from app.db import Base


def test_upgrade_head_matches_models(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "alembic"))
    cfg.attributes["url"] = url
    cfg.attributes["skip_logging"] = True
    command.upgrade(cfg, "head")
    engine = create_engine(url)
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []
        tables = set(inspect(conn).get_table_names())
    for t in (
        "job_postings",
        "contacts",
        "resumes",
        "resume_skills",
        "applications",
        "email_templates",
        "email_drafts",
        "email_send_events",
        "followups",
        "gmail_sync_state",
        "audit_log",
        "import_batches",
        "job_sources",
        "user_profile",
    ):
        assert t in tables
    command.downgrade(cfg, "base")
    engine.dispose()


def test_0005_backfills_existing_data_and_downgrades(tmp_path: Path) -> None:
    from sqlalchemy import text

    url = f"sqlite:///{(tmp_path / 'old.db').as_posix()}"
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "alembic"))
    cfg.attributes["url"] = url
    cfg.attributes["skip_logging"] = True
    command.upgrade(cfg, "0004")
    engine = create_engine(url)
    now = "2026-12-01 10:00:00"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO contacts (id, name, email, company, title, source_type, source_url, discovered_at, verified, verified_note,"
                " do_not_contact, dnc_reason, hard_bounced, invalid, mx_status, notes, created_at, updated_at) VALUES"
                " (1, 'A', 'a@x.org', '', '', 'manual', '', :n, 0, '', 1, 'asked', 0, 0, 'unchecked', '', :n, :n),"
                " (2, 'B', 'b@x.org', '', '', 'manual', '', :n, 0, '', 0, '', 0, 0, 'unchecked', '', :n, :n)"
            ),
            {"n": now},
        )
        for i, (applied, sent, replied, contact) in enumerate(
            [(None, None, None, None), ("2026-11-30", None, None, None), (None, now, now, 2)], 1
        ):
            conn.execute(
                text(
                    "INSERT INTO applications (id, company, job_title, portal_applied_at, portal_reference, notes, email_status,"
                    " followup_status, gmail_thread_id, original_message_id, original_subject, sent_at, replied_at, contact_id,"
                    " created_at, updated_at) VALUES (:i, 'Co', 'T', :a, '', '', 'None', 'none', '', '', '', :s, :r, :c, :n, :n)"
                ),
                {"i": i, "a": applied, "s": sent, "r": replied, "c": contact, "n": now},
            )
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        stages = [r[0] for r in conn.execute(text("SELECT stage FROM applications ORDER BY id"))]
        statuses = [r[0] for r in conn.execute(text("SELECT relationship_status FROM contacts ORDER BY id"))]
    assert stages == ["Interested", "Applied", "Applied"]
    assert statuses == ["Do Not Contact", "Replied"]
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO contacts (id, name, email, linkedin_url, relationship_status, company, title, source_type, source_url,"
                " discovered_at, verified, verified_note, do_not_contact, dnc_reason, hard_bounced, invalid, mx_status, notes,"
                " created_at, updated_at) VALUES (3, 'C', NULL, 'https://www.linkedin.com/in/c', 'Not Contacted', '', '', 'linkedin',"
                " '', :n, 0, '', 0, '', 0, 0, 'unchecked', '', :n, :n)"
            ),
            {"n": now},
        )
    command.downgrade(cfg, "0004")
    with engine.connect() as conn:
        assert [r[0] for r in conn.execute(text("SELECT id FROM contacts ORDER BY id"))] == [1, 2]
    engine.dispose()
