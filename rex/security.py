"""Small, offline authentication rate-limit primitives for Rex."""
from __future__ import annotations

import hashlib
import math
import time
import unicodedata

AUTH_RATE_LIMIT = 5
AUTH_RATE_WINDOW_SECONDS = 15 * 60


def auth_rate_key(client_host: str | None, name: str) -> str:
    """Hash the attempt identity; never persist a password or raw username."""
    normalized = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
    host = client_host or "unknown"
    return hashlib.sha256(f"{host}\0{normalized}".encode("utf-8")).hexdigest()


class SecurityMixin:
    """Store-backed, bounded authentication failure windows."""

    def auth_rate_retry_after(
        self, key_hash: str, now: float | None = None,
        *, limit: int = AUTH_RATE_LIMIT, window: int = AUTH_RATE_WINDOW_SECONDS,
    ) -> int | None:
        now = float(time.time() if now is None else now)
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM auth_rate_limits WHERE key_hash=?", (key_hash,)
            ).fetchone()
        if row is None or now - float(row["window_start"]) >= window:
            return None
        if int(row["failures"]) < limit:
            return None
        return max(1, math.ceil(window - (now - float(row["window_start"]))))

    def record_auth_failure(
        self, key_hash: str, now: float | None = None,
        *, limit: int = AUTH_RATE_LIMIT, window: int = AUTH_RATE_WINDOW_SECONDS,
    ) -> int:
        now = float(time.time() if now is None else now)
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT * FROM auth_rate_limits WHERE key_hash=?", (key_hash,)
            ).fetchone()
            if row is None or now - float(row["window_start"]) >= window:
                window_start, failures = now, 0
            else:
                window_start, failures = float(row["window_start"]), int(row["failures"])
            failures = min(limit, failures + 1)
            self.db.execute(
                """
                INSERT INTO auth_rate_limits(key_hash,window_start,failures,updated_at)
                VALUES(?,?,?,?)
                ON CONFLICT(key_hash) DO UPDATE SET
                    window_start=excluded.window_start,failures=excluded.failures,
                    updated_at=excluded.updated_at
                """,
                (key_hash, window_start, failures, now),
            )
            return failures

    def reset_auth_rate_limit(self, key_hash: str) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM auth_rate_limits WHERE key_hash=?", (key_hash,))


__all__ = [
    "AUTH_RATE_LIMIT", "AUTH_RATE_WINDOW_SECONDS", "SecurityMixin", "auth_rate_key",
]
