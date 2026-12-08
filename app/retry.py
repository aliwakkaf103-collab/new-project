"""6.1.3: automatic retry with exponential backoff for background jobs.
One helper, injectable sleep so tests never wait; used by reminder delivery and the nightly backup."""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

log = logging.getLogger("retry")


def backoff_seconds(fails: int, base_s: float = 60.0, factor: float = 2.0, cap_s: float = 3600.0) -> float:
    """Delay after `fails` consecutive failures: base, base*factor, ... capped. fails starts at 1."""
    return min(base_s * (factor ** max(0, fails - 1)), cap_s)


async def with_backoff(fn: Callable[[], Awaitable], *, tries: int = 3, base_s: float = 1.0,
                       factor: float = 2.0, sleep: Callable[[float], Awaitable] = asyncio.sleep,
                       is_transient: Callable[[Exception], bool] | None = None):
    """Run fn() with up to `tries` attempts, sleeping base_s*factor^n between failures.
    Re-raises the last error. is_transient (default: everything is) can stop early on
    permanent errors so they are not retried pointlessly."""
    last: Exception | None = None
    for attempt in range(1, tries + 1):
        try:
            return await fn()
        except Exception as e:
            last = e
            if is_transient is not None and not is_transient(e):
                raise
            if attempt < tries:
                delay = backoff_seconds(attempt, base_s=base_s, factor=factor)
                log.info("attempt %d/%d failed (%s), retrying in %.0fs", attempt, tries, type(e).__name__, delay)
                await sleep(delay)
    raise last  # type: ignore[misc]
