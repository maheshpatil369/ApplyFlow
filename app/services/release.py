"""Website version shown in Settings: a release number that goes up with every new deployment / commit / code change.

How a "new build" is recognised (first match wins):
1. ``RAILWAY_DEPLOYMENT_ID`` — Railway creates a new one for every deploy or redeploy (restarts keep it);
   ``RAILWAY_GIT_COMMIT_SHA`` / ``RAILWAY_GIT_COMMIT_MESSAGE`` add the commit details when deployed from GitHub.
2. ``APPLYFLOW_BUILD_ID`` — set it yourself on any other host (optionally ``APPLYFLOW_COMMIT_SHA``).
3. The git commit of a local checkout (``git rev-parse HEAD``).
4. A SHA-256 fingerprint of the application code (Docker images without ``.git``).

On startup, if the identity differs from the latest recorded release, release ``n + 1`` is stored with the time it went
live. Version label: release 1 → "0.1", 9 → "0.9", 10 → "1.0", 11 → "1.1", …
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import BASE_DIR
from app.db import utcnow
from app.models import AppRelease

log = logging.getLogger("applyflow.release")

APP_DIR = BASE_DIR / "app"
FINGERPRINT_GLOBS = ("**/*.py", "templates/**/*.html", "static/css/*.css", "static/js/*.js")


@dataclass(frozen=True)
class BuildIdentity:
    build_id: str
    source: str
    commit_sha: str = ""
    commit_message: str = ""


def app_version() -> str:
    """Code version from pyproject.toml (e.g. 1.1.0)."""
    try:
        for line in (BASE_DIR / "pyproject.toml").read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("version") and "=" in line:
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return ""


def code_fingerprint(root: Path = APP_DIR) -> str:
    h = hashlib.sha256()
    files: set[Path] = set()
    for pattern in FINGERPRINT_GLOBS:
        files.update(p for p in root.glob(pattern) if p.is_file() and "__pycache__" not in p.parts)
    for p in sorted(files):
        h.update(str(p.relative_to(root)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def _git(*args: str) -> str:
    git = shutil.which("git")
    if not git or not (BASE_DIR / ".git").exists():
        return ""
    try:
        out = subprocess.run([git, "-C", str(BASE_DIR), *args], capture_output=True, text=True, timeout=3, check=False)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


@lru_cache(maxsize=1)
def build_identity() -> BuildIdentity:
    env = os.environ
    sha = env.get("RAILWAY_GIT_COMMIT_SHA", "").strip()
    msg = env.get("RAILWAY_GIT_COMMIT_MESSAGE", "").strip()
    if env.get("RAILWAY_DEPLOYMENT_ID", "").strip():
        return BuildIdentity(f"railway:{env['RAILWAY_DEPLOYMENT_ID'].strip()}", "railway", sha, msg)
    if env.get("APPLYFLOW_BUILD_ID", "").strip():
        return BuildIdentity(f"env:{env['APPLYFLOW_BUILD_ID'].strip()}", "env", env.get("APPLYFLOW_COMMIT_SHA", sha).strip(), msg)
    head = _git("rev-parse", "HEAD")
    if head:
        return BuildIdentity(f"git:{head}", "git", head, _git("log", "-1", "--format=%s"))
    return BuildIdentity(f"code:{code_fingerprint()}", "code", sha, msg)


def version_label(number: int) -> str:
    return f"{number // 10}.{number % 10}"


def current_release(db: Session) -> AppRelease | None:
    return db.scalar(select(AppRelease).order_by(AppRelease.number.desc()).limit(1))


def record_release(db: Session, identity: BuildIdentity | None = None) -> AppRelease | None:
    """Store a new release if this build hasn't been seen. Safe when two processes start at once."""
    identity = identity or build_identity()
    existing = db.scalar(select(AppRelease).where(AppRelease.build_id == identity.build_id[:160]))
    if existing is not None:
        return existing
    number = int(db.scalar(select(func.max(AppRelease.number))) or 0) + 1
    release = AppRelease(
        number=number,
        build_id=identity.build_id[:160],
        source=identity.source,
        commit_sha=identity.commit_sha[:64],
        commit_message=identity.commit_message[:300],
        app_version=app_version()[:30],
        deployed_at=utcnow(),
    )
    db.add(release)
    try:
        db.commit()
    except IntegrityError:  # another process recorded this build (or this number) first
        db.rollback()
        return db.scalar(select(AppRelease).where(AppRelease.build_id == identity.build_id[:160])) or current_release(db)
    log.info("new release %s (%s) recorded", version_label(number), identity.source)
    return release


def record_release_safely() -> None:
    """Startup hook: never prevent the app from starting because of version bookkeeping."""
    from app.db import SessionLocal

    try:
        with SessionLocal() as db:
            record_release(db)
    except Exception:  # pragma: no cover - e.g. table missing when AUTO_MIGRATE=false and migrations not run yet
        log.warning("could not record the app release (run migrations)", exc_info=False)
