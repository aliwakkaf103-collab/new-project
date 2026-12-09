"""Rain-tomorrow watch, no key, opt-in (Ali Dec 9: «ضيفي أدوات تكاملات ميزات شغل شغل»). Open-Meteo is free and
keyless (same host the weather skill uses). «نبّهني عالمطر» subscribes: once a day after 18:00 Damascus the watch
checks TOMORROW's real forecast and warns only when rain is likely (probability >= 60% or a storm/heavy WMO code);
dry days send nothing. «الغي تنبيه المطر» unsubscribes. A failed fetch stays silent and retries next cycle."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx

from app.migrate import durable_connect, migrate, sql_step
from app.weather import FORECAST, HOME, WMO

log = logging.getLogger("rainwatch")
TZ = ZoneInfo("Asia/Damascus")

SUB_RE = re.compile(r"(نب[هة]ني|نبّهني|ذك[رر]ني).*(مطر)")
CANCEL_RE = re.compile(r"(الغي|امسح|وقف|شيل|بطّل|بطل).*(مطر)")
CHECK_AFTER = 18  # Damascus hour; one evening check per day

_RAINY = {63, 65, 66, 67, 73, 75, 80, 81, 82, 85, 86, 95, 96, 99}  # rain-ish WMO codes
_PROB_MIN = 60


class RainWatchStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = durable_connect(path)
        migrate(self.db, "rainwatch", [(1, sql_step("CREATE TABLE IF NOT EXISTS rainwatch(chat_id INTEGER PRIMARY KEY, last_day TEXT DEFAULT '')"))])

    def set(self, chat_id: int) -> None:
        self.db.execute("INSERT INTO rainwatch(chat_id,last_day) VALUES(?, '') ON CONFLICT(chat_id) DO NOTHING", (chat_id,))
        self.db.commit()

    def remove(self, chat_id: int) -> bool:
        c = self.db.execute("DELETE FROM rainwatch WHERE chat_id=?", (chat_id,))
        self.db.commit()
        return c.rowcount > 0

    def all(self) -> list[tuple[int, str]]:
        return self.db.execute("SELECT chat_id,last_day FROM rainwatch").fetchall()

    def mark(self, chat_id: int, day: str) -> None:
        self.db.execute("UPDATE rainwatch SET last_day=? WHERE chat_id=?", (day, chat_id))
        self.db.commit()


class RainWatch:
    """One evening check per subscriber per day; warns only on rainy tomorrows. Client and clock injectable."""

    def __init__(self, store: RainWatchStore, client: httpx.AsyncClient | None = None,
                 clock: Callable[[], float] = time.time):
        self.store, self._client, self.clock = store, client, clock

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if CANCEL_RE.search(text):
            return "ألغيت تنبيه المطر." if self.store.remove(chat_id) else "ما في تنبيه مطر شغال."
        if not SUB_RE.search(text):
            return None
        self.store.set(chat_id)
        return "تمام، رح أفحص توقعات بكرا كل مسا وأبعتلك تنبيه بس إذا فيه مطر محتمل بدمشق. لإلغائه قلي «الغي تنبيه المطر»."

    async def _tomorrow(self) -> tuple[int, int | None]:
        async with (self._client or httpx.AsyncClient(timeout=10.0)) as c:
            j = (await c.get(FORECAST, params={
                "latitude": HOME[1], "longitude": HOME[2], "timezone": "Asia/Damascus", "forecast_days": 2,
                "daily": "weather_code,precipitation_probability_max"})).raise_for_status().json()
        return int(j["daily"]["weather_code"][1]), j["daily"]["precipitation_probability_max"][1]

    async def deliver_due(self, send: Callable[[int, str], Awaitable[None]]) -> int:
        stamp = datetime.fromtimestamp(self.clock(), TZ)
        day = stamp.strftime("%Y-%m-%d")
        if stamp.hour < CHECK_AFTER:
            return 0
        due = [(cid, last) for cid, last in self.store.all() if last != day]
        if not due:
            return 0
        try:
            code, prob = await self._tomorrow()
        except Exception as e:
            log.warning("rainwatch fetch failed: %s", type(e).__name__)
            return 0
        n = 0
        for cid, _ in due:
            try:
                if code in _RAINY or (prob is not None and prob >= _PROB_MIN):
                    desc = WMO.get(code, "متغير")
                    pct = f" بنسبة {prob}%" if prob is not None else ""
                    await send(cid, f"⛈ تنبيه مطر: بكرا بدمشق {desc}{pct}. إذا طالع من البيت خذ مظلتك معك.")
                    n += 1
                self.store.mark(cid, day)
            except Exception as e:
                log.error("rainwatch send failed: %s", type(e).__name__)
        return n

    async def run_forever(self, send, interval: float = 300.0) -> None:
        while True:
            try:
                await self.deliver_due(send)
            except Exception as e:
                log.error("rainwatch loop error: %s", type(e).__name__)
            await asyncio.sleep(interval)
