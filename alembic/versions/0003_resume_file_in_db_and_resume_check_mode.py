"""Store resume PDFs in the database too; resume check mode setting.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01

Additive. Existing resume files that are still on disk are copied into ``resumes.file_data`` so they survive
redeploys on hosts without a persistent volume. Files that are already gone cannot be recovered here; the
Resumes page shows them as "file missing" with a Replace PDF button.
"""
from __future__ import annotations

import hashlib
import re

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("resumes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("file_data", sa.LargeBinary(), nullable=True))
    with op.batch_alter_table("user_profile", schema=None) as batch_op:
        batch_op.add_column(sa.Column("resume_check_mode", sa.String(length=20), nullable=False, server_default="strict"))

    # Backfill from the private resume directory (best effort; never fails the migration).
    try:
        from app.config import get_settings

        resume_dir = get_settings().resume_dir
        conn = op.get_bind()
        rows = conn.execute(sa.text("SELECT id, stored_filename, sha256 FROM resumes")).fetchall()
        for rid, stored, sha in rows:
            if not re.fullmatch(r"[0-9a-f]{32}\.pdf", stored or ""):
                continue
            path = resume_dir / stored
            if not path.is_file():
                continue
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != sha:
                continue
            conn.execute(sa.text("UPDATE resumes SET file_data = :d WHERE id = :i"), {"d": data, "i": rid})
    except Exception:  # pragma: no cover - backfill is an optimisation, not a requirement
        pass


def downgrade() -> None:
    with op.batch_alter_table("user_profile", schema=None) as batch_op:
        batch_op.drop_column("resume_check_mode")
    with op.batch_alter_table("resumes", schema=None) as batch_op:
        batch_op.drop_column("file_data")
