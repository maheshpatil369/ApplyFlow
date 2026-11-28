"""Safe, repeatable copy of ApplyFlow data from SQLite into PostgreSQL.

This module deliberately does not delete or modify the SQLite source. Writes to
PostgreSQL happen in one transaction; identical existing rows are accepted,
while any conflicting row aborts the transaction.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import MetaData, func, inspect, select, text, tuple_
from sqlalchemy.engine import Engine
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app import models as _models  # noqa: F401
from app.db import Base

MIGRATION_TABLES = tuple(table for table in Base.metadata.sorted_tables if table.name != "alembic_version")


class DataMigrationError(RuntimeError):
    """Safe-to-report migration failure; messages never include row values or URLs."""


def _reflect(engine: Engine) -> MetaData:
    metadata = MetaData()
    metadata.reflect(bind=engine)
    return metadata


def _check_schema(source: Engine, target: Engine) -> tuple[MetaData, MetaData]:
    source_meta, target_meta = _reflect(source), _reflect(target)
    expected = {table.name for table in MIGRATION_TABLES}
    source_names = set(source_meta.tables) - {"alembic_version"}
    target_names = set(target_meta.tables) - {"alembic_version"}
    if source_names != expected or target_names != expected:
        raise DataMigrationError("Database schema does not match this ApplyFlow version. Run schema checks before copying data.")
    for table in MIGRATION_TABLES:
        source_cols = {col["name"] for col in inspect(source).get_columns(table.name)}
        target_cols = {col["name"] for col in inspect(target).get_columns(table.name)}
        if source_cols != target_cols or source_cols != set(table.columns.keys()):
            raise DataMigrationError("SQLite and PostgreSQL schemas differ. No data was copied.")
    return source_meta, target_meta


def _sqlite_integrity(engine: Engine) -> None:
    with engine.connect() as conn:
        if conn.exec_driver_sql("PRAGMA integrity_check").scalar_one() != "ok":
            raise DataMigrationError("SQLite integrity check failed; no data was copied.")
        violations = conn.exec_driver_sql("PRAGMA foreign_key_check").all()
        if violations:
            raise DataMigrationError("SQLite foreign key check failed; no data was copied.")


def _counts(engine: Engine, connection: Any = None) -> dict[str, int]:
    result: dict[str, int] = {}
    if connection is not None:
        for table in MIGRATION_TABLES:
            result[table.name] = int(connection.scalar(select(func.count()).select_from(table)) or 0)
        return result
    with engine.connect() as conn:
        for table in MIGRATION_TABLES:
            result[table.name] = int(conn.scalar(select(func.count()).select_from(table)) or 0)
    return result


def preview_sqlite_to_postgres(source: Engine, target: Engine) -> dict[str, tuple[int, int]]:
    """Validate schemas and return source/target counts without changing either DB."""
    _check_schema(source, target)
    _sqlite_integrity(source)
    source_counts, target_counts = _counts(source), _counts(target)
    return {name: (source_counts[name], target_counts[name]) for name in source_counts}


def _backup_sqlite(source_path: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup_dir = source_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"applyflow-pre-postgres-{stamp}.db"
    try:
        with sqlite3.connect(f"file:{source_path.resolve()}?mode=ro", uri=True) as source_conn:
            with sqlite3.connect(backup_path) as backup_conn:
                source_conn.backup(backup_conn)
                check = backup_conn.execute("PRAGMA integrity_check").fetchone()
                if not check or check[0] != "ok":
                    raise DataMigrationError("SQLite backup integrity check failed; PostgreSQL was not changed.")
        backup_path.chmod(0o600)
    except Exception:
        backup_path.unlink(missing_ok=True)
        raise
    return backup_path


def _rows_match(table: Any, source_rows: list[dict[str, Any]], target_conn: Any) -> bool:
    pk_columns = list(table.primary_key.columns)
    if not pk_columns:
        raise DataMigrationError("A table has no primary key; migration stopped before commit.")
    if len(pk_columns) == 1:
        pk = pk_columns[0]
        keys = [row[pk.name] for row in source_rows]
        found = {
            row[pk.name]: dict(row._mapping)
            for row in target_conn.execute(select(table).where(pk.in_(keys)))
        }
    else:
        key_tuples = [tuple(row[col.name] for col in pk_columns) for row in source_rows]
        found = {
            tuple(row[col.name] for col in pk_columns): dict(row._mapping)
            for row in target_conn.execute(select(table).where(tuple_(*pk_columns).in_(key_tuples)))
        }
    for source_row in source_rows:
        key = source_row[pk_columns[0].name] if len(pk_columns) == 1 else tuple(source_row[col.name] for col in pk_columns)
        if found.get(key) != source_row:
            return False
    return True


def _reset_postgres_sequences(conn: Any, table: Any) -> None:
    if len(table.primary_key.columns) != 1:
        return
    pk = next(iter(table.primary_key.columns))
    sequence = conn.scalar(text("SELECT pg_get_serial_sequence(:table_name, :column_name)"), {"table_name": table.name, "column_name": pk.name})
    if not sequence:
        return
    maximum = conn.scalar(select(func.max(pk)).select_from(table))
    conn.execute(
        text("SELECT setval(CAST(:sequence_name AS regclass), :last_value, :is_called)"),
        {"sequence_name": sequence, "last_value": maximum if maximum is not None else 1, "is_called": maximum is not None},
    )


def migrate_sqlite_to_postgres(source: Engine, target: Engine, source_path: Path) -> tuple[Path, dict[str, int]]:
    """Back up SQLite, then idempotently copy and verify all app tables."""
    if target.dialect.name != "postgresql":
        raise DataMigrationError("The target DATABASE_URL must point to PostgreSQL.")
    _check_schema(source, target)
    _sqlite_integrity(source)
    backup_path = _backup_sqlite(source_path)
    copied: dict[str, int] = {}
    try:
        with source.connect() as source_conn, target.begin() as target_conn:
            for table in MIGRATION_TABLES:
                count = 0
                result = source_conn.execute(select(table).execution_options(stream_results=True))
                while rows := result.mappings().fetchmany(250):
                    batch = [dict(row) for row in rows]
                    target_conn.execute(pg_insert(table).values(batch).on_conflict_do_nothing())
                    if not _rows_match(table, batch, target_conn):
                        raise DataMigrationError("A target row conflicts with SQLite data. PostgreSQL changes were rolled back.")
                    count += len(batch)
                copied[table.name] = count
                _reset_postgres_sequences(target_conn, table)
            target_conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            if _counts(source) != _counts(target, target_conn):
                raise DataMigrationError("Post-migration table counts differ. PostgreSQL changes were rolled back.")
    except DataMigrationError:
        raise
    except Exception as exc:
        raise DataMigrationError(f"Migration failed ({type(exc).__name__}); PostgreSQL transaction rolled back.") from None
    return backup_path, copied

