"""Application configuration loaded from environment variables.

Every setting can be supplied through the environment or a local ``.env`` file.
Nothing secret has a usable default in production: ``validate_for_production``
refuses to start when required secrets are missing or insecure.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

_DEV_SECRET = "dev-only-insecure-secret-key-change-me"  # noqa: S105 - placeholder, rejected in production


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (KEY=VALUE lines). Existing env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    value = os.environ.get(name)
    try:
        return int(value) if value not in (None, "") else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    env: str = "development"
    secret_key: str = _DEV_SECRET
    encryption_key: str = ""
    encryption_keys_old: tuple[str, ...] = ()
    database_url: str = ""
    data_dir: Path = field(default_factory=lambda: BASE_DIR / "data")
    base_url: str = "http://127.0.0.1:8000"
    timezone: str = "Asia/Kolkata"
    google_client_id: str = ""
    google_client_secret: str = ""
    google_client_secrets_file: str = ""
    gmail_sync_enabled: bool = True
    gmail_drafts_enabled: bool = True
    scheduler_enabled: bool = True
    discovery_hour: int = 7
    gmail_sync_minutes: int = 15
    campaign_tick_minutes: int = 5
    max_resume_mb: int = 5
    max_import_mb: int = 10
    setup_token: str = ""
    demo_mode: bool = False
    contact_email_for_user_agent: str = ""
    session_max_age_hours: int = 12
    login_rate_limit: int = 5
    login_rate_window_seconds: int = 900
    auto_migrate: bool = True

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def is_test(self) -> bool:
        return self.env == "test"

    @property
    def resume_dir(self) -> Path:
        return self.data_dir / "resumes"

    @property
    def import_dir(self) -> Path:
        return self.data_dir / "imports"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def cookie_secure(self) -> bool:
        return self.base_url.startswith("https://")

    @property
    def gmail_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def oauth_redirect_uri(self) -> str:
        return self.base_url.rstrip("/") + "/gmail/callback"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.resume_dir, self.import_dir, self.backup_dir):
            d.mkdir(parents=True, exist_ok=True)
            try:
                d.chmod(0o700)
            except OSError:  # pragma: no cover - Windows / restricted FS
                pass

    def production_problems(self) -> list[str]:
        problems: list[str] = []
        if self.secret_key == _DEV_SECRET or len(self.secret_key) < 32:
            problems.append("APPLYFLOW_SECRET_KEY must be set to a random value of at least 32 characters.")
        if not self.encryption_key:
            problems.append("APPLYFLOW_ENCRYPTION_KEY must be set (generate with: python -m app.cli generate-key).")
        if not self.base_url.startswith("https://"):
            problems.append("APPLYFLOW_BASE_URL must use https:// in production.")
        if self.demo_mode:
            problems.append("APPLYFLOW_DEMO_MODE must be false in production.")
        return problems


def _load_google_secrets_file(path: str) -> tuple[str, str]:
    import json

    p = Path(path)
    if not p.is_file():
        return "", ""
    data = json.loads(p.read_text(encoding="utf-8"))
    block = data.get("web") or data.get("installed") or {}
    return str(block.get("client_id", "")), str(block.get("client_secret", ""))


PLACEHOLDER_PREFIXES = ("replace-with", "your-", "changeme", "change-me")


def _clean(value: str) -> str:
    """Treat values copied verbatim from .env.example as unset."""
    v = (value or "").strip()
    return "" if v.lower().startswith(PLACEHOLDER_PREFIXES) else v


def _normalize_database_url(url: str) -> str:
    """Use the psycopg 3 driver for Railway's PostgreSQL URLs."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    if os.environ.get("APPLYFLOW_ENV", "").strip().lower() != "test":
        _load_dotenv(BASE_DIR / ".env")  # tests are isolated from a developer's .env
    env = os.environ.get("APPLYFLOW_ENV", "development").strip().lower()
    data_dir = Path(os.environ.get("APPLYFLOW_DATA_DIR") or (BASE_DIR / "data")).expanduser().resolve()
    database_url = _normalize_database_url(os.environ.get("DATABASE_URL") or f"sqlite:///{(data_dir / 'applyflow.db').as_posix()}")
    client_id = _clean(os.environ.get("GOOGLE_CLIENT_ID", ""))
    client_secret = _clean(os.environ.get("GOOGLE_CLIENT_SECRET", ""))
    secrets_file = os.environ.get("GOOGLE_CLIENT_SECRETS_FILE", "")
    if secrets_file and not (client_id and client_secret):
        client_id, client_secret = _load_google_secrets_file(secrets_file)
    old_keys = tuple(k.strip() for k in os.environ.get("APPLYFLOW_ENCRYPTION_KEYS_OLD", "").split(",") if k.strip())
    return Settings(
        env=env,
        secret_key=_clean(os.environ.get("APPLYFLOW_SECRET_KEY", "")) or _DEV_SECRET,
        encryption_key=_clean(os.environ.get("APPLYFLOW_ENCRYPTION_KEY", "")),
        encryption_keys_old=old_keys,
        database_url=database_url,
        data_dir=data_dir,
        base_url=os.environ.get("APPLYFLOW_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
        timezone=os.environ.get("APPLYFLOW_TIMEZONE", "Asia/Kolkata"),
        google_client_id=client_id,
        google_client_secret=client_secret,
        google_client_secrets_file=secrets_file,
        gmail_sync_enabled=_bool("GMAIL_SYNC_ENABLED", True),
        gmail_drafts_enabled=_bool("GMAIL_DRAFTS_ENABLED", True),
        scheduler_enabled=_bool("SCHEDULER_ENABLED", env != "test"),
        discovery_hour=min(max(_int("DISCOVERY_HOUR", 7), 0), 23),
        gmail_sync_minutes=min(max(_int("GMAIL_SYNC_MINUTES", 15), 5), 120),
        campaign_tick_minutes=min(max(_int("CAMPAIGN_TICK_MINUTES", 5), 1), 60),
        max_resume_mb=_int("MAX_RESUME_MB", 5),
        max_import_mb=_int("MAX_IMPORT_MB", 10),
        setup_token=_clean(os.environ.get("APPLYFLOW_SETUP_TOKEN", "")),
        demo_mode=_bool("APPLYFLOW_DEMO_MODE", False),
        contact_email_for_user_agent=os.environ.get("APPLYFLOW_CONTACT_EMAIL", ""),
        session_max_age_hours=_int("SESSION_MAX_AGE_HOURS", 12),
        login_rate_limit=_int("LOGIN_RATE_LIMIT", 5),
        login_rate_window_seconds=_int("LOGIN_RATE_WINDOW_SECONDS", 900),
        auto_migrate=_bool("AUTO_MIGRATE", True),
    )
