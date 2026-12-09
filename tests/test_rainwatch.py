from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from app.rainwatch import RainWatch, RainWatchStore

TZ = ZoneInfo("Asia/Damascus")


def mk(codes=(82, 90), fail=False, at="2026-12-09 20:00"):
    def handler(req):
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json={"daily": {"weather_code": [1, codes[0]], "precipitation_probability_max": [5, codes[1]]}})
    clock = lambda: datetime.strptime(at, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp()  # noqa: E731
    return RainWatch(RainWatchStore(), httpx.AsyncClient(transport=httpx.MockTransport(handler)), clock)


async def collect(w):
    sent = []
    async def send(cid, txt):
        sent.append((cid, txt))
    n = await w.deliver_due(send)
    return n, sent


async def test_subscribe_and_confirm():
    w = mk()
    out = await w.try_handle(1, "نبّهني عالمطر")
    assert "تنبيه" in out and "كل مسا" in out and w.store.all()[0][0] == 1


async def test_unsubscribe():
    w = mk()
    await w.try_handle(1, "نبهني على المطر")
    assert "ألغيت" in await w.try_handle(1, "الغي تنبيه المطر")
    assert await w.try_handle(1, "الغي تنبيه المطر") == "ما في تنبيه مطر شغال."


async def test_rainy_tomorrow_warns_once():
    w = mk(codes=(82, 90))
    await w.try_handle(7, "نبّهني عالمطر")
    n, sent = await collect(w)
    assert n == 1 and sent[0][0] == 7 and "زخات مطر غزيرة" in sent[0][1] and "90%" in sent[0][1]
    n2, sent2 = await collect(w)
    assert n2 == 0 and sent2 == []  # same evening: no duplicate


async def test_dry_tomorrow_sends_nothing_but_marks():
    w = mk(codes=(1, 5))
    await w.try_handle(7, "نبّهني عالمطر")
    n, sent = await collect(w)
    assert n == 0 and sent == [] and w.store.all()[0][1] == "2026-12-09"


async def test_before_evening_no_check():
    w = mk(at="2026-12-09 10:00")
    await w.try_handle(7, "نبّهني عالمطر")
    n, sent = await collect(w)
    assert n == 0 and sent == [] and w.store.all()[0][1] == ""


async def test_fetch_failure_silent_and_unmarked():
    w = mk(fail=True)
    await w.try_handle(7, "نبّهني عالمطر")
    n, sent = await collect(w)
    assert n == 0 and sent == [] and w.store.all()[0][1] == ""


async def test_non_watch_passes_through():
    w = mk()
    assert await w.try_handle(1, "شو الطقس بكرا") is None
    assert await w.try_handle(1, "ذكّرني بكرا أتصل بأحمد") is None
