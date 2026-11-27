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
