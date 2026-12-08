"""Price alerts (tree 8.2): threshold crossing, relative change over a window, optional daily report.

Ali says it in Arabic, Instructor parses it, SQLite stores it, a loop checks prices every few minutes using the
same two-source feeds as the gold skill. Alerts fire once per crossing (re-arm after the price moves back).
"""
from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field

from app.migrate import migrate, sql_step
from app.tools.gold import OZ_G, fx_rate, gold_quotes, pick_price

log = logging.getLogger("alerts")
TZ = ZoneInfo("Asia/Damascus")
TRIGGER = re.compile(r"(نبّ?هني|بلّ?غني|خبّ?رني|اعلمني|تقرير\s*(يومي|كل\s*يوم)|ملخص\s*(يومي|كل\s*يوم)|alert\s*me|notify\s*me)", re.I)
TOPIC = re.compile(r"(غرام|أونصة|اونصة|عيار|ذهب|الذهب|دولار|الدولار|gold|usd|تنبيه|تنبيهات)", re.I)
LIST_RE = re.compile(r"(شو|وين|اعرض|عرض|show|list)\s*.*(تنبيهات|التنبيهات)", re.I)
CANCEL_RE = re.compile(r"(الغي|امسح|شيل|وقف|cancel|delete)\s*.*(تنبيهات|التنبيهات|التنبيه)", re.I)
DAILY_RE = re.compile(r"(تقرير|ملخص)\s*(يومي|كل\s*يوم)|(كل\s*يوم).*(تقرير|ملخص)", re.I)
HOUR_RE = re.compile(r"(?:الساعة|الساعه|على|عالساعة|ب)\s*(\d{1,2})(?::(\d{2}))?\s*(صباح\w*|الصبح|ظهر\w*|مساء\w*|المسا|العصر|ليل\w*|بالليل)?")
UNITS = {"oz": "الأونصة", "g24": "غرام 24", "g21": "غرام 21", "g18": "غرام 18", "usd_syp": "الدولار بالليرة"}


class ParsedAlert(BaseModel):
    is_alert: bool = Field(description="true only if Ali asks to be notified about a gold or USD/SYP price condition, or wants a daily price report")
    kind: str = Field(default="", description="above | below | change_pct | daily_report")
    unit: str = Field(default="oz", description="oz | g24 | g21 | g18 | usd_syp (default oz for gold)")
    threshold: float = Field(default=0, description="price level for above/below, or percent for change_pct")
    window_hours: float = Field(default=24, description="window for change_pct")
    time_hhmm: str = Field(default="", description="HH:MM Damascus time for daily_report")
    voice: bool = Field(default=False, description="true if the user wants the alert as a voice message (voice note), not only text")


class AlertStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        migrate(self.db, "alerts", [(1, sql_step("""
        CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, kind TEXT, unit TEXT,
            threshold REAL, window_h REAL, hhmm TEXT, active INTEGER DEFAULT 1, armed INTEGER DEFAULT 1, last_fired REAL DEFAULT 0, last_day TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS alert_voice(alert_id INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS samples(ts REAL, unit TEXT, price REAL);
        CREATE INDEX IF NOT EXISTS ix_samples ON samples(unit, ts);"""))])

    def add(self, chat_id, kind, unit, threshold, window_h, hhmm) -> int:
        c = self.db.execute("INSERT INTO alerts(chat_id,kind,unit,threshold,window_h,hhmm) VALUES(?,?,?,?,?,?)",
                            (chat_id, kind, unit, threshold, window_h, hhmm))
        self.db.commit()
        return int(c.lastrowid)

    def set_voice(self, aid: int) -> None:
        self.db.execute("INSERT OR IGNORE INTO alert_voice VALUES(?)", (aid,))
        self.db.commit()

    def voice_ids(self) -> set[int]:
        return {r[0] for r in self.db.execute("SELECT alert_id FROM alert_voice")}

    def active(self, chat_id: int | None = None):
        q = "SELECT id,chat_id,kind,unit,threshold,window_h,hhmm,armed,last_fired,last_day FROM alerts WHERE active=1"
        return self.db.execute(q + (" AND chat_id=?" if chat_id is not None else ""),
                               (chat_id,) if chat_id is not None else ()).fetchall()

    def cancel_all(self, chat_id: int) -> int:
        c = self.db.execute("UPDATE alerts SET active=0 WHERE chat_id=? AND active=1", (chat_id,))
        self.db.commit()
        return c.rowcount

    def update(self, aid: int, **kw) -> None:
        self.db.execute(f"UPDATE alerts SET {', '.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), aid))
        self.db.commit()

    def sample(self, ts: float, unit: str, price: float) -> None:
        self.db.execute("INSERT INTO samples VALUES(?,?,?)", (ts, unit, price))
        self.db.execute("DELETE FROM samples WHERE ts<?", (ts - 8 * 86400,))
        self.db.commit()

    def price_before(self, unit: str, ts: float) -> float | None:
        r = self.db.execute("SELECT price FROM samples WHERE unit=? AND ts<=? ORDER BY ts DESC LIMIT 1", (unit, ts)).fetchone()
        return r[0] if r else None


def parse_daily(text: str) -> str:
    """HH:MM from 'الساعة 8 الصبح' / '20:30'; default 09:00. Deterministic, no model needed."""
    m = HOUR_RE.search(text)
    if not m:
        return "09:00"
    h, mi, part = int(m.group(1)), int(m.group(2) or 0), m.group(3) or ""
    if h > 23 or mi > 59:
        return "09:00"
    if h < 12 and re.match(r"(مساء|المسا|العصر|ليل|بالليل)", part):
        h += 12
    return f"{h:02d}:{mi:02d}"


def describe(kind, unit, threshold, window_h, hhmm) -> str:
    u = UNITS.get(unit, unit)
    if kind == "above":
        return f"لما {u} توصل {threshold:,.2f} أو أكثر"
    if kind == "below":
        return f"لما {u} تنزل لـ {threshold:,.2f} أو أقل"
    if kind == "change_pct":
        return f"لما {u} تتغير {threshold:g}% أو أكثر خلال {window_h:g} ساعة"
    return f"تقرير يومي كل يوم الساعة {hhmm} بتوقيت دمشق"


async def live_price(unit: str, client: httpx.AsyncClient) -> tuple[float, str]:
    """(price, source note). Raises if no source answers."""
    if unit == "usd_syp":
        p, srcs, _ = await fx_rate(client, "USD", "SYP")
        return p, "، ".join(srcs)
    qs, _ = await gold_quotes(client)
    p, _ = pick_price(qs)
    if p is None:
        raise RuntimeError("no gold source")
    karat = {"oz": None, "g24": 24, "g21": 21, "g18": 18}[unit]
    if karat:
        p = p / OZ_G * karat / 24
    return p, "، ".join(q.source for q in qs)


class Alerts:
    def __init__(self, store: AlertStore, router, price_fn=None, report_fn=None, clock: Callable[[], float] = time.time):
        self.store, self.router, self.clock = store, router, clock
        self.price_fn = price_fn or self._default_price
        self.report_fn = report_fn
        self._client: httpx.AsyncClient | None = None

    async def _default_price(self, unit: str):
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        return await live_price(unit, self._client)

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if CANCEL_RE.search(text):
            n = self.store.cancel_all(chat_id)
            return f"ألغيت {n} تنبيه." if n else "ما في تنبيهات شغالة."
        if LIST_RE.search(text):
            rows = self.store.active(chat_id)
            if not rows:
                return "ما في تنبيهات شغالة هلق."
            return "تنبيهاتك الشغالة:\n" + "\n".join(f"- {describe(r[2], r[3], r[4], r[5], r[6])}" for r in rows)
        if DAILY_RE.search(text) and TOPIC.search(text):
            hhmm = parse_daily(text)
            self.store.add(chat_id, "daily_report", "oz", 0, 24, hhmm)
            return f"تمام يا علي، {describe('daily_report', 'oz', 0, 24, hhmm)}. لإلغائه قلي «الغي التنبيهات»."
        if not (TRIGGER.search(text) and TOPIC.search(text)):
            return None
        try:
            p = await self.router.complete_structured(
                [{"role": "system", "content": "استخرج تنبيه السعر من رسالة علي. الذهب بالأونصة (oz) ما لم يذكر غرام. "
                  "الدولار مقابل الليرة السورية = usd_syp. التقرير اليومي kind=daily_report مع الوقت HH:MM بتوقيت دمشق "
                  "(الافتراضي 09:00). إذا الرسالة مو تنبيه سعر خلّي is_alert=false."},
                 {"role": "user", "content": text}], ParsedAlert, kind="fast")
        except Exception as e:
            log.warning("alert parse failed: %s", type(e).__name__)
            return None
        if not p.is_alert or p.kind not in ("above", "below", "change_pct", "daily_report") or p.unit not in UNITS:
            return None
        if p.kind != "daily_report" and p.threshold <= 0:
            return None
        hhmm = p.time_hhmm if re.fullmatch(r"\d{2}:\d{2}", p.time_hhmm or "") else "09:00"
        aid = self.store.add(chat_id, p.kind, p.unit, p.threshold, max(p.window_hours, 0.25), hhmm)
        if p.voice and p.kind != "daily_report":
            self.store.set_voice(aid)
        extra = " وبرسالة صوتية كمان" if p.voice and p.kind != "daily_report" else ""
        return f"تمام يا علي، حطيت تنبيه: {describe(p.kind, p.unit, p.threshold, p.window_hours, hhmm)}. بنبهك فورا{extra}."

    async def check_once(self, send: Callable[[int, str], Awaitable[None]], voice_send=None) -> int:
        now = self.clock()
        voice_ids = self.store.voice_ids() if voice_send else set()
        rows = self.store.active()
        units = {r[3] for r in rows if r[2] != "daily_report"}
        prices: dict[str, tuple[float, str]] = {}
        for u in units:
            try:
                prices[u] = await self.price_fn(u)
                self.store.sample(now, u, prices[u][0])
            except Exception as e:
                log.warning("price %s failed: %s", u, type(e).__name__)
        fired = 0
        stamp = datetime.fromtimestamp(now, TZ)
        for aid, chat_id, kind, unit, thr, win, hhmm, armed, last_fired, last_day in rows:
            msg = None
            if kind == "daily_report":
                if stamp.strftime("%H:%M") >= hhmm and last_day != stamp.strftime("%Y-%m-%d") and self.report_fn:
                    try:
                        msg = await self.report_fn()
                    except Exception:
                        msg = None
                    if msg:
                        await send(chat_id, "📊 تقريرك اليومي\n" + msg)
                        self.store.update(aid, last_day=stamp.strftime("%Y-%m-%d"))
                        fired += 1
                continue
            if unit not in prices:
                continue
            price, src = prices[unit]
            hit = False
            if kind in ("above", "below"):
                hit = price >= thr if kind == "above" else price <= thr
                if not hit and not armed:
                    margin = 0.995 if kind == "above" else 1.005
                    if (kind == "above" and price < thr * margin) or (kind == "below" and price > thr * margin):
                        self.store.update(aid, armed=1)  # moved back: re-arm
                if hit and armed:
                    msg = f"🔔 {UNITS[unit]} وصل {price:,.2f} ({'فوق' if kind == 'above' else 'تحت'} {thr:,.2f})"
                    self.store.update(aid, armed=0, last_fired=now)
            else:
                base = self.store.price_before(unit, now - win * 3600)
                if base and now - last_fired > win * 3600:
                    ch = (price - base) / base * 100
                    if abs(ch) >= thr:
                        msg = f"🔔 {UNITS[unit]} {'ارتفع' if ch > 0 else 'نزل'} {abs(ch):.2f}% خلال {win:g} ساعة ({base:,.2f} ← {price:,.2f})"
                        self.store.update(aid, last_fired=now)
            if msg:
                try:
                    sent = await send(chat_id, f"{msg}\nالمصدر: {src} | {stamp.strftime('%Y-%m-%d %H:%M')} بتوقيت دمشق")
                    fired += 1
                    if aid in voice_ids and sent is not False:  # held by focus mode = no voice either
                        try:
                            await voice_send(chat_id, msg.replace("🔔 ", ""))
                        except Exception as e:
                            log.warning("alert voice failed: %s", type(e).__name__)
                except Exception as e:
                    log.error("alert send failed: %s", type(e).__name__)
                    self.store.update(aid, armed=armed, last_fired=last_fired)
        return fired

    async def run_forever(self, send, interval: float = 300.0, voice_send=None) -> None:
        while True:
            try:
                await self.check_once(send, voice_send)
            except Exception as e:
                log.error("alert loop error: %s", type(e).__name__)
            await asyncio.sleep(interval)
