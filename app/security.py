"""Security primitives: password hashing, token encryption, CSRF, rate limiting, safe filenames."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
import unicodedata
from collections import defaultdict, deque
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.config import get_settings

# ---------------------------------------------------------------- passwords

_hasher = PasswordHasher()

MIN_PASSWORD_LENGTH = 12


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < MIN_PASSWORD_LENGTH:
        problems.append(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if password.lower() in {"password1234", "applyflow123", "123456789012"}:
        problems.append("Password is too common.")
    return problems


# ---------------------------------------------------------------- encryption at rest


class EncryptionUnavailable(RuntimeError):
    pass


def _derive_dev_key(secret: str) -> bytes:
    digest = hashlib.sha256(("applyflow-dev-fernet:" + secret).encode()).digest()
    return base64.urlsafe_b64encode(digest)


@lru_cache(maxsize=1)
def _fernet() -> MultiFernet:
    settings = get_settings()
    keys: list[bytes] = []
    if settings.encryption_key:
        keys.append(settings.encryption_key.encode())
    elif not settings.is_production:
        # Development/test only: derive a key from the secret key so the app works out of the box.
        keys.append(_derive_dev_key(settings.secret_key))
    else:
        raise EncryptionUnavailable("APPLYFLOW_ENCRYPTION_KEY is required in production")
    keys.extend(k.encode() for k in settings.encryption_keys_old)
    return MultiFernet([Fernet(k) for k in keys])


def reset_crypto_cache() -> None:
    _fernet.cache_clear()


def encrypt(value: str) -> str:
    if not value:
        return ""
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise EncryptionUnavailable("Stored secret cannot be decrypted with the configured keys") from exc


def rotate(token: str) -> str:
    """Re-encrypt with the primary key (used by `cli rotate-keys`)."""
    if not token:
        return ""
    return _fernet().rotate(token.encode()).decode()


def generate_fernet_key() -> str:
    return Fernet.generate_key().decode()


# ---------------------------------------------------------------- CSRF


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def csrf_matches(expected: str | None, provided: str | None) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected, provided)


# ---------------------------------------------------------------- rate limiting


class RateLimiter:
    """In-memory sliding-window limiter. Adequate for a single-process, single-user app."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: int) -> bool:
        """Record an attempt; return True if allowed, False if over the limit."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window_seconds:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


rate_limiter = RateLimiter()


# ---------------------------------------------------------------- filenames

_SAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(name: str, default_stem: str = "file", ext: str | None = None, max_len: int = 80) -> str:
    """Return a filesystem- and header-safe filename. Strips paths, control chars and traversal."""
    name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    name = name.replace("\\", "/").split("/")[-1]
    name = _SAFE_CHARS.sub("_", name).strip("._-")
    name = re.sub(r"_{2,}", "_", name)
    stem, dot, suffix = name.rpartition(".")
    if not dot:
        stem, suffix = name, ""
    if ext is not None:
        suffix = ext.lstrip(".")
    stem = stem or default_stem
    room = max_len - (len(suffix) + 1 if suffix else 0)
    stem = stem[: max(room, 1)].strip("._-") or default_stem
    return f"{stem}.{suffix}" if suffix else stem


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
