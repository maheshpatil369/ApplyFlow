"""ApplyFlow command-line tools.

Usage: python -m app.cli <command> [options]
"""

from __future__ import annotations

import argparse
import getpass
import sys
from datetime import timedelta
from pathlib import Path

from app.config import BASE_DIR, get_settings


def migrate(url: str | None = None) -> None:
    import logging

    from alembic import command
    from alembic.config import Config

    logging.getLogger("alembic").setLevel(logging.WARNING)
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "alembic"))
    cfg.attributes["skip_logging"] = True
    if url:
        cfg.attributes["url"] = url
    command.upgrade(cfg, "head")


def cmd_init_db(_: argparse.Namespace) -> int:
    get_settings().ensure_dirs()
    migrate()
    from app.db import SessionLocal
    from app.services.common import get_profile
    from app.services.drafts import ensure_default_templates

    with SessionLocal() as db:
        get_profile(db)
        ensure_default_templates(db)
        db.commit()
    print("Database is up to date.")
    return 0


def cmd_create_user(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import User
    from app.security import hash_password, password_problems

    migrate()
    with SessionLocal() as db:
        existing = db.scalar(select(User).limit(1))
        if existing is not None and not args.reset_password:
            print(f"An owner account already exists ({existing.username}). Use --reset-password to change its password.")
            return 1
        password = args.password or getpass.getpass("Password (12+ chars): ")
        if not args.password and password != getpass.getpass("Repeat password: "):
            print("Passwords do not match.")
            return 1
        problems = password_problems(password)
        if problems:
            print(" ".join(problems))
            return 1
        if existing is not None:
            existing.password_hash = hash_password(password)
            existing.session_version += 1
            if args.disable_totp:
                existing.totp_enabled = False
                existing.totp_secret_enc = None
            print(f"Password reset for {existing.username}; all sessions signed out.")
        else:
            username = args.username or input("Username: ").strip()
            db.add(User(username=username, password_hash=hash_password(password)))
            print(f"Owner account '{username}' created.")
        db.commit()
    return 0


def cmd_generate_key(_: argparse.Namespace) -> int:
    import secrets

    from app.security import generate_fernet_key

    print(f"APPLYFLOW_SECRET_KEY={secrets.token_urlsafe(48)}")
    print(f"APPLYFLOW_ENCRYPTION_KEY={generate_fernet_key()}")
    print(f"APPLYFLOW_SETUP_TOKEN={secrets.token_urlsafe(24)}")
    return 0


def cmd_rotate_keys(_: argparse.Namespace) -> int:
    """Re-encrypt stored secrets with the current APPLYFLOW_ENCRYPTION_KEY.

    Put the previous key(s) in APPLYFLOW_ENCRYPTION_KEYS_OLD first.
    """
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import GmailSyncState, User
    from app.security import rotate

    n = 0
    with SessionLocal() as db:
        for st in db.scalars(select(GmailSyncState)).all():
            st.refresh_token_enc = rotate(st.refresh_token_enc)
            st.access_token_enc = rotate(st.access_token_enc)
            n += 2
        for u in db.scalars(select(User)).all():
            if u.totp_secret_enc:
                u.totp_secret_enc = rotate(u.totp_secret_enc)
                n += 1
        db.commit()
    print(f"Re-encrypted {n} secret(s). You can now remove the old key from APPLYFLOW_ENCRYPTION_KEYS_OLD.")
    return 0


def cmd_discover(args: argparse.Namespace) -> int:
    from app.db import SessionLocal
    from app.services.discovery import run_all

    with SessionLocal() as db:
        runs = run_all(db, trigger="cli", only_due=args.only_due, discovery_hour=get_settings().discovery_hour)
    for r in runs:
        print(f"source #{r.source_id}: {r.status} fetched={r.fetched} new={r.new} dup={r.duplicates} filtered={r.filtered} {r.error}")
    print(f"{len(runs)} source(s) run, {sum(r.new for r in runs)} new jobs.")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    from app.db import SessionLocal
    from app.services.gmail import GmailClient, GmailError
    from app.services.sync import sync

    with SessionLocal() as db:
        try:
            with GmailClient(db) as client:
                rep = sync(db, client, force_full=args.full)
        except GmailError as exc:
            print(f"Sync failed: {exc}")
            return 1
    print(rep)
    return 0


def cmd_followups(_: argparse.Namespace) -> int:
    from app.db import SessionLocal
    from app.services.followups import mark_due

    with SessionLocal() as db:
        print(f"{mark_due(db)} application(s) flagged as follow-up due (nothing was sent).")
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    from app.db import SessionLocal, utcnow
    from app.services.backup import create_backup

    out = Path(args.output or (get_settings().backup_dir / f"applyflow-backup-{utcnow():%Y%m%d-%H%M%S}.zip"))
    out.parent.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        out.write_bytes(create_backup(db))
    try:
        out.chmod(0o600)
    except OSError:
        pass
    print(f"Backup written to {out}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    from app.db import SessionLocal
    from app.services.backup import BackupError, restore_backup

    if not args.yes and input("This replaces ALL data. Type RESTORE to continue: ") != "RESTORE":
        return 1
    with SessionLocal() as db:
        try:
            counts = restore_backup(db, Path(args.file).read_bytes())
        except BackupError as exc:
            print(f"Restore failed: {exc}")
            return 1
    print(f"Restored {sum(counts.values())} rows.")
    return 0


def cmd_seed_demo(_: argparse.Namespace) -> int:
    """Clearly marked example data for trying the UI. Refuses to run unless APPLYFLOW_DEMO_MODE=true."""
    settings = get_settings()
    if settings.is_production or not settings.demo_mode:
        print("Refusing: set APPLYFLOW_DEMO_MODE=true (never in production).")
        return 1
    from app.db import SessionLocal, utcnow
    from app.services.common import get_profile
    from app.services.discovery import upsert_job
    from app.services.drafts import ensure_default_templates
    from app.services.scoring import Preferences
    from app.sources.base import RawJob

    migrate()
    with SessionLocal() as db:
        ensure_default_templates(db)
        p = get_profile(db)
        if not p.full_name:
            p.full_name = "Demo Candidate (example)"
            p.skills = ["Python", "Django", "SQL", "React", "Git", "Linux"]
            p.preferred_locations = ["Bengaluru", "Pune", "Hyderabad"]
            p.education = "B.Tech Computer Science (example)"
            p.graduation_year = 2025
        now = utcnow()
        samples = [
            (
                "Python Developer - Fresher",
                "Example Analytics (demo)",
                "Bengaluru, India",
                "We are hiring freshers (2024/2025 batch). Skills: Python, Django, REST APIs, SQL, Git. "
                "0-1 years experience. Send your resume to careers@example.com.",
            ),
            (
                "Junior Full Stack Developer",
                "Sample Fintech (demo)",
                "Pune, India (Hybrid)",
                "Hybrid role. Entry-level. React, Node.js, PostgreSQL, Docker. 0-2 years of experience.",
            ),
            (
                "Graduate Engineer Trainee - Software",
                "Placeholder Systems (demo)",
                "Hyderabad, India",
                "Campus hiring program for new graduates. Java or Python, data structures, algorithms, SQL.",
            ),
            (
                "QA Automation Engineer (Entry Level)",
                "Demo Retail Tech (demo)",
                "Remote - India",
                "Remote within India. Selenium, Pytest, API testing, Postman, Git. 0-2 years.",
            ),
            ("Senior Backend Engineer", "Example Analytics (demo)", "Bengaluru, India", "5+ years of experience required. Go, Kubernetes."),
        ]
        prefs = Preferences.from_profile(p)
        for i, (title, company, loc, desc) in enumerate(samples):
            raw = RawJob(
                external_id=f"demo-{i}",
                title=title,
                company=company,
                location=loc,
                description=desc,
                job_url=f"https://example.com/demo-jobs/{i}",
                posted_at=now - timedelta(days=i),
                listing_url="https://example.com/demo-jobs",
            )
            res = upsert_job(db, raw, prefs, None, now, origin="demo", keep_filtered=True)
            if res.job is not None:
                res.job.source_name = "Demo data"
        db.commit()
    print("Demo data created (marked '(demo)', example.com URLs). Live sending to example.com is blocked.")
    return 0


def cmd_import_companies(args: argparse.Namespace) -> int:
    from app.db import SessionLocal
    from app.models import ImportBatch
    from app.services.company_import import import_workbook

    total = {"created": 0, "updated": 0, "unchanged": 0, "skipped": 0}
    for name in args.files:
        path = Path(name)
        if path.suffix.lower() != ".xlsx" or not path.is_file():
            print(f"{name}: not an .xlsx file, skipped", file=sys.stderr)
            continue
        with SessionLocal() as db:
            result = import_workbook(db, path.read_bytes(), path.name, dry_run=args.dry_run, overwrite=args.overwrite)
            if not args.dry_run:
                t = result.as_dict()["totals"]
                db.add(
                    ImportBatch(
                        kind="companies",
                        filename=path.name[:300],
                        status="committed",
                        total_rows=t["rows"],
                        imported=t["created"] + t["updated"],
                        duplicates=t["unchanged"],
                        invalid=t["skipped"],
                        summary=result.as_dict(),
                    )
                )
                db.commit()
        print(f"{path.name}{' (dry run, nothing saved)' if args.dry_run else ''}:")
        for s in result.sheets:
            if s.kind == "skipped":
                print(f"  {s.sheet}: skipped ({s.reason})")
                continue
            print(f"  {s.sheet} [{s.kind}]: rows={s.rows} new={s.created} updated={s.updated} unchanged={s.unchanged} skipped={s.skipped}")
            for e in s.errors[:5]:
                print(f"    ! {e}")
        for k in total:
            total[k] += result.total(k)
    print("Total: " + " ".join(f"{k}={v}" for k, v in total.items()))
    return 0


def cmd_scheduler(_: argparse.Namespace) -> int:
    import signal
    import threading

    from app.services import scheduler

    settings = get_settings()
    if not settings.scheduler_enabled:
        print("SCHEDULER_ENABLED is false; enabling for this process.")
    import os

    os.environ["SCHEDULER_ENABLED"] = "true"
    get_settings.cache_clear()
    migrate()
    scheduler.start()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    print("Scheduler running. Ctrl+C to stop.")
    stop.wait()
    scheduler.shutdown()
    return 0


def cmd_check_config(_: argparse.Namespace) -> int:
    s = get_settings()
    print(
        f"env={s.env} base_url={s.base_url} db={'postgresql' if s.database_url.startswith('postgres') else 'sqlite'} data_dir={s.data_dir}"
    )
    print(
        f"gmail_configured={s.gmail_configured} redirect_uri={s.oauth_redirect_uri} "
        f"sync={s.gmail_sync_enabled} scheduler={s.scheduler_enabled}"
    )
    problems = s.production_problems()
    if s.is_production and problems:
        print("PRODUCTION PROBLEMS:\n- " + "\n- ".join(problems))
        return 1
    if problems:
        print("Would block production:\n- " + "\n- ".join(problems))
    print("OK")
    return 0


def cmd_migrate_sqlite(args: argparse.Namespace) -> int:
    """Preview or explicitly copy the current SQLite data into configured PostgreSQL."""
    import os

    from sqlalchemy import URL, create_engine

    from app.data_migration import DataMigrationError, migrate_sqlite_to_postgres, preview_sqlite_to_postgres

    settings = get_settings()
    source_path = Path(args.sqlite).expanduser().resolve() if args.sqlite else settings.data_dir / "applyflow.db"
    if not source_path.is_file():
        print("SQLite source database does not exist.")
        return 1
    target_url = settings.database_url
    if not target_url.startswith("postgresql") or not os.environ.get("DATABASE_URL"):
        print("Set DATABASE_URL to the target PostgreSQL connection before running this command.")
        return 1

    source = create_engine(URL.create("sqlite", database=str(source_path)))
    target = create_engine(target_url, pool_pre_ping=True)
    try:
        counts = preview_sqlite_to_postgres(source, target)
        print("SQLite-to-PostgreSQL preflight passed. Counts are source / target:")
        for table, (source_count, target_count) in counts.items():
            print(f"{table}: {source_count} / {target_count}")
        if not args.execute:
            print("Dry run only. No database was modified. Run again with --execute to back up SQLite and copy rows.")
            return 0
        backup, copied = migrate_sqlite_to_postgres(source, target, source_path)
        print(f"Migration completed. SQLite backup: {backup}")
        print(f"Verified {sum(copied.values())} rows across {len(copied)} application tables.")
        return 0
    except DataMigrationError as exc:
        print(f"Migration preflight or copy failed: {exc}")
        return 1
    except Exception as exc:
        print(f"Migration preflight or copy failed ({type(exc).__name__}); details suppressed.")
        return 1
    finally:
        source.dispose()
        target.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="ApplyFlow management commands")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="Create/upgrade the database schema").set_defaults(fn=cmd_init_db)
    p = sub.add_parser("create-user", help="Create the owner account (or reset its password)")
    p.add_argument("--username")
    p.add_argument("--password", help="Avoid on shared machines (visible in shell history)")
    p.add_argument("--reset-password", action="store_true")
    p.add_argument("--disable-totp", action="store_true")
    p.set_defaults(fn=cmd_create_user)
    sub.add_parser("generate-key", help="Print fresh secret, encryption key and setup token").set_defaults(fn=cmd_generate_key)
    sub.add_parser("rotate-keys", help="Re-encrypt secrets with the current encryption key").set_defaults(fn=cmd_rotate_keys)
    p = sub.add_parser("discover", help="Run job discovery now")
    p.add_argument("--only-due", action="store_true")
    p.set_defaults(fn=cmd_discover)
    p = sub.add_parser("sync-gmail", help="Sync replies/bounces from Gmail")
    p.add_argument("--full", action="store_true")
    p.set_defaults(fn=cmd_sync)
    sub.add_parser("mark-followups", help="Flag due follow-ups (never sends)").set_defaults(fn=cmd_followups)
    p = sub.add_parser("backup", help="Write a backup ZIP")
    p.add_argument("--output")
    p.set_defaults(fn=cmd_backup)
    p = sub.add_parser("restore", help="Restore from a backup ZIP (replaces data)")
    p.add_argument("file")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(fn=cmd_restore)
    p = sub.add_parser("import-companies", help="Import companies, HR contacts and openings from Excel (.xlsx) files")
    p.add_argument("files", nargs="+")
    p.add_argument("--dry-run", action="store_true", help="Show what would change without saving")
    p.add_argument("--overwrite", action="store_true", help="Replace existing values instead of only filling blanks")
    p.set_defaults(fn=cmd_import_companies)
    sub.add_parser("seed-demo", help="Insert clearly marked demo data (demo mode only)").set_defaults(fn=cmd_seed_demo)
    sub.add_parser("scheduler", help="Run the background scheduler as a standalone process").set_defaults(fn=cmd_scheduler)
    sub.add_parser("check-config", help="Validate configuration").set_defaults(fn=cmd_check_config)
    p = sub.add_parser("migrate-sqlite", help="Preview or copy SQLite data into configured PostgreSQL")
    p.add_argument("--sqlite", help="SQLite source path (defaults to APPLYFLOW_DATA_DIR/applyflow.db)")
    p.add_argument("--execute", action="store_true", help="Back up SQLite and execute the PostgreSQL copy")
    p.set_defaults(fn=cmd_migrate_sqlite)
    args = parser.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
