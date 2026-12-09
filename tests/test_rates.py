import httpx

from app.rates import Rates, RatesSkill

PAYLOAD = {"rates": {"SYP": 13000.0, "USD": 1.0, "EUR": 1.09, "TRY": 34.5, "SAR": 3.75}}


def client(fail=False, payload=PAYLOAD):
    def handler(req):
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json=payload)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def skill(**kw):
    return RatesSkill(Rates(client(**kw)))


async def test_dollar_rate_against_pound():
    out = await skill().try_handle(1, "قديش سعر الدولار اليوم؟")
    assert "الدولار الأميركي: 13,000 ليرة سورية" in out and "سعر الصرف العالمي" in out


async def test_euro_rate():
    out = await skill().try_handle(1, "سعر اليورو بسوريا")
    assert "اليورو:" in out and "ليرة سورية" in out


async def test_generic_ask_lists_dollar_and_euro():
    out = await skill().try_handle(1, "شو أسعار الصرف اليوم")
    assert "الدولار الأميركي" in out and "اليورو" in out


async def test_failure_is_honest():
    out = await skill(fail=True).try_handle(1, "سعر الدولار")
    assert "ما جاوبت" in out and "13,000" not in out


async def test_non_rates_passes_through():
    assert await skill().try_handle(1, "كيف أصرف المكسرات") is None
    assert await skill().try_handle(1, "شو الطقس اليوم") is None


async def test_arabizi_rate_question():
    out = await skill().try_handle(1, "km se3r el dolar")
    assert out and "الدولار" in out
