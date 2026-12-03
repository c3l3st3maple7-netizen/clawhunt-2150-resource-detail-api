"""Token handling and short-lived image link signing."""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import datetime, timezone
from urllib.parse import quote

# Object keys are opaque storage paths, never URLs: letters, digits, dot, dash,
# underscore and single slashes. No scheme, no query, no "..".
_OBJECT_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,499}$")
_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def hash_token(token: str, pepper: str = "") -> str:
    return hashlib.sha256(f"{pepper}{token}".encode()).hexdigest()


def is_safe_object_key(key: str | None) -> bool:
    if not key or not _OBJECT_KEY_RE.match(key):
        return False
    return not (".." in key or "//" in key or key.endswith("/"))


def normalize_device_id(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value or not _DEVICE_ID_RE.match(value):
        return None
    return value


class ImageSigner:
    """HMAC-SHA256 signed, expiring object-store links (default TTL 1 hour)."""

    def __init__(self, secret: str, base_url: str, ttl_seconds: int = 3600) -> None:
        if not secret:
            raise ValueError("image signing secret must not be empty")
        self._secret = secret.encode("utf-8")
        self._base = base_url.rstrip("/")
        self._ttl = ttl_seconds

    def sign(self, object_key: str, now: datetime | None = None) -> str:
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        expires = int(now.timestamp()) + self._ttl
        signature = self._signature(object_key, expires)
        return (
            f"{self._base}/{quote(object_key, safe='/')}"
            f"?expires={expires}&sig={signature}"
        )

    def verify(
        self,
        object_key: str,
        expires: int,
        signature: str,
        now: datetime | None = None,
    ) -> bool:
        # Expiry is always enforced; a verifier that forgot to pass `now` must not
        # silently accept an old link.
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        if expires < int(now.timestamp()):
            return False
        return hmac.compare_digest(self._signature(object_key, expires), signature)

    def _signature(self, object_key: str, expires: int) -> str:
        message = f"{object_key}|{expires}".encode()
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()
