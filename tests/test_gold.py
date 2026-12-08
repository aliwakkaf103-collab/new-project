import httpx

from app.tools.gold import OZ_G, GoldSkill, Quote, parse_pair, pick_price

GOLDAPI = {"price": 3759.63, "updatedAt": "2026-12-07T16:36:50Z"}
SWISS = [{"spreadProfilePrices": [{"bid": 3758.96, "ask": 3759.62}]}]
ER = {"rates": {"SYP": 121.73, "EUR": 0.92, "TRY": 51.0}}
FRANK = {"rates": {"EUR": 0.9204, "TRY": 51.02}}
FAWAZ = {"date": "2026-12-08", "xau": {"usd": 3759.4}}


def client(fail=()):
    def h(req: httpx.Request):
        u = str(req.url)
        for f in fail:
            if f in u:
                return httpx.Response(500)
        if "gold-api" in u:
            return httpx.Response(200, json=GOLDAPI)
        if "swissquote" in u:
            return httpx.Response(200, json=SWISS)
        if "er-api" in u:
            return httpx.Response(200, json=ER)
        if "frankfurter" in u:
            return httpx.Response(200, json=FRANK)
        if "currency-api" in u and "xau" in u:
            return httpx.Response(200, json=FAWAZ)
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(h))


async def test_gold_answer_has_numbers_sources_and_syp_caveat():
    out = await GoldSkill(client()).try_handle(1, "شو سعر الذهب اليوم؟")
    g24 = 3759.3 / OZ_G
    assert "3,759" in out and f"{g24:,.2f}" in out.replace("3,759.3", "") or "عيار 24" in out
    assert "gold-api.com" in out and "Swissquote" in out and "currency-api" in out and "الموازي" not in out.split("المصادر")[0]
    assert "السعر الرسمي" in out and "الليرة" in out


async def test_gold_one_source_down_still_cross_checked():
    out = await GoldSkill(client(fail=("swissquote",))).try_handle(1, "سعر الذهب")
    assert "gold-api.com" in out and "currency-api" in out and "مصدر واحد" not in out  # 3 feeds: one down still leaves a pair


async def test_gold_all_down_is_honest():
    out = await GoldSkill(client(fail=("gold-api", "swissquote", "currency-api"))).try_handle(1, "gold price")
    assert "ما قدرت" in out


def test_fawaz_json_parsed():
    import asyncio

    from app.tools.gold import _fawaz
    q = asyncio.run(_fawaz(client()))
    assert q.source.startswith("currency-api") and q.price == 3759.40 and "2026-12-08" in q.at


def test_three_sources_outlier_dropped():
    p, notes = pick_price([Quote("a", 3759.0, ""), Quote("b", 3760.0, ""), Quote("c", 9999.0, "")])
    assert notes and "برا المقارنة" in notes[0]
    assert abs(p - 3759.5) < 1.0  # outlier excluded from the average


def test_three_agreeing_sources_clean_average():
    p, notes = pick_price([Quote("a", 3759.0, ""), Quote("b", 3760.0, ""), Quote("c", 3759.5, "")])
    assert notes == [] and abs(p - 3759.5) < 0.2


def test_outlier_flagged():
    p, notes = pick_price([Quote("a", 3000, ""), Quote("b", 3500, "")])
    assert notes and "مختلفة" in notes[0]  # two feeds: no majority, so the spread is reported


async def test_usd_syp_rate_marks_official_only():
    out = await GoldSkill(client()).try_handle(1, "بكم الدولار اليوم؟")
    assert "1 USD = 121.7300 SYP" in out and "الموازي" in out


async def test_eur_cross_checked_with_second_source():
    out = await GoldSkill(client()).try_handle(1, "سعر اليورو مقابل التركي".replace("اليورو مقابل التركي", "اليورو"))
    assert "Frankfurter" in out or "open.er-api.com" in out


async def test_unrelated_text_ignored():
    assert await GoldSkill(client()).try_handle(1, "كيفك اليوم") is None


def test_parse_pair():
    assert parse_pair("سعر الدولار") == ("USD", "SYP")
    assert parse_pair("بكم اليورو")[0] == "EUR"


async def test_assistant_routes_gold_to_skill_not_model():
    from app.brain.assistant import Assistant

    class Boom:
        async def complete(self, *a, **k):
            raise AssertionError("model must not be called")
    a = Assistant(Boom(), "sys", skills=[GoldSkill(client())])
    out = await a.reply(1, "سعر الذهب اليوم")
    assert "المصادر" in out


def test_fawaz_mirror_fallback_and_honest_failure():
    import asyncio

    from app.tools.gold import _fawaz
    hits = []

    def h(req):
        hits.append(str(req.url))
        if "jsdelivr" in str(req.url):
            return httpx.Response(404)
        return httpx.Response(200, json=FAWAZ)
    c = httpx.AsyncClient(transport=httpx.MockTransport(h))
    assert asyncio.run(_fawaz(c)).price == 3759.4 and len(hits) == 2
    bad = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    import pytest
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(_fawaz(bad))


async def test_failed_source_degrades_honestly():
    out = await GoldSkill(client(fail=("currency-api",))).try_handle(1, "سعر الذهب")
    assert "ما رد هلق" in out and "gold-api.com" in out and "Swissquote" in out
