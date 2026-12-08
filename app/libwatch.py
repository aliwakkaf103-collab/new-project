"""Periodic library scan (catalog item 18.3.3): «تحديثات المكتبات» (owner only) compares our
pinned requirements with the latest versions on PyPI's public JSON API, and a monthly automatic
note in the app lifespan. Read-only, no key. Honest scope: this watches VERSIONS of libraries we
already use; discovering entirely new best libraries stays a manual re-run of the catalog builder."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("libwatch")
REQ_RE = re.compile(r"^([A-Za-z0-9_.\-\[\]]+)\s*(?:[><=!~]=?\s*([A-Za-z0-9.*]+))?")
TRIGGER_RE = re.compile(r"^(تحديثات المكتبات|فحص المكتبات|في تحديثات للمكتبات|شو في جديد بالمكتبات)\s*[؟?]*$")
MONTH_SECONDS = 28 * 24 * 3600


def parse_requirements(text: str) -> list[tuple[str, str]]:
    out = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        m = REQ_RE.match(line)
        if m and not line.startswith(("-", "git+", "http://", "https://")):
            out.append((m.group(1), m.group(2) or ""))
    return out


def _vtuple(v: str) -> tuple:
    parts = []
    for p in re.split(r"[.+\-]", v):
        parts.append(int(p) if p.isdigit() else 0)
    return tuple(parts)


def newer(latest: str, current_floor: str) -> bool:
    """True when PyPI's latest is above our pinned floor (>=X)."""
    if not current_floor:
        return False
    a, b = _vtuple(latest), _vtuple(current_floor)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


async def _pypi_latest(name: str) -> str | None:
    import httpx
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(f"https://pypi.org/pypi/{name}/json")
        if r.status_code != 200:
            return None
        return (r.json().get("info") or {}).get("version")
    except Exception:
        return None


class LibWatch:
    def __init__(self, req_path: str | Path, fetch=_pypi_latest):
        self.req_path, self.fetch = Path(req_path), fetch

    async def outdated(self) -> list[tuple[str, str, str]]:
        reqs = parse_requirements(self.req_path.read_text(encoding="utf-8"))
        latest = await asyncio.gather(*(self.fetch(n) for n, _ in reqs))
        return [(n, cur, lat) for (n, cur), lat in zip(reqs, latest) if lat and newer(lat, cur)]

    async def report(self) -> str:
        try:
            out = await self.outdated()
        except Exception as e:
            return f"ما قدرت أفحص التحديثات هلق ({type(e).__name__}). بجرب بعدين."
        if not out:
            return "فحصت المكتبات على PyPI: كل الاعتماديات على آخر إصدار أو ضمن الحد المثبت."
        lines = [f"- {n}: عنا {cur or '?'} ← في {lat}" for n, cur, lat in out[:15]]
        extra = f"\n…و{len(out) - 15} غيرها." if len(out) > 15 else ""
        return ("في تحديثات متاحة للمكتبات:\n" + "\n".join(lines) + extra +
                "\n\nالترقية بتمر على الاختبارات والنشر العادي، ما بغيّر شي لحالو.")


class LibWatchSkill:
    """Owner-only command; the monthly automatic note runs from the lifespan loop."""

    def __init__(self, is_owner, watch: LibWatch):
        self.is_owner, self.watch = is_owner, watch

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if not TRIGGER_RE.match(text.strip()):
            return None
        if not self.is_owner(chat_id):
            return None
        return await self.watch.report()


class LibWatchLoop:
    """Sends the owner one note when updates are found, at most once per 28 days.
    send is the gated sender: send(chat_id, text)."""

    def __init__(self, watch: LibWatch, state_path: str | Path, owner_id: int | None = None, now=time.time):
        self.watch, self.state_path, self.owner_id, self.now = watch, Path(state_path), owner_id, now

    def _due(self) -> bool:
        try:
            last = float(self.state_path.read_text().strip())
        except Exception:
            last = 0.0
        return self.now() - last >= MONTH_SECONDS

    async def run_forever(self, send) -> None:
        while True:
            try:
                if self.owner_id is not None and self._due():
                    self.state_path.parent.mkdir(parents=True, exist_ok=True)
                    self.state_path.write_text(str(self.now()))
                    out = await self.watch.outdated()
                    if out:
                        await send(self.owner_id, await self.watch.report())
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.error("libwatch loop failed: %s", type(e).__name__)
            await asyncio.sleep(24 * 3600)
