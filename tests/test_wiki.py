import httpx

from app.wiki import Wiki, WikiSkill, default_client

AR = {"query": {"pages": {"1": {"title": "دمشق", "extract": "دمشق عاصمة سوريا. وهي من أقدم المدن المأهولة في العالم."}}}}
EN = {"query": {"pages": {"2": {"title": "Ibn Khaldun", "extract": "Ibn Khaldun was an Arab historian and scholar. He wrote the Muqaddimah."}}}}
EMPTY = {"query": {"pages": {"-1": {"title": "Nope", "missing": ""}}}}


def client(ar=AR, en=EN, fail=False):
    def handler(req):
        if fail:
            return httpx.Response(503)
        payload = ar if req.url.host.startswith("ar.") else en
        return httpx.Response(200, json=payload)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def skill(**kw):
    return WikiSkill(Wiki(client(**kw)))


async def test_default_client_sends_descriptive_user_agent():
    # Wikimedia 403s httpx's default UA on production; the default client must carry ours
    assert default_client().headers["user-agent"].startswith("KoronaBot/")


async def test_arabic_summary():
    out = await skill().try_handle(1, "معلومات عن دمشق")
    assert "دمشق (ويكيبيديا العربية):" in out and "عاصمة سوريا" in out


async def test_person_question():
    out = await skill().try_handle(1, "من هو ابن خلدون؟")
    assert "ويكيبيديا" in out


async def test_english_fallback_when_arabic_missing():
    out = await skill(ar=EMPTY).try_handle(1, "معلومات عن Ibn Khaldun")
    assert "ويكيبيديا الإنجليزية" in out and "Muqaddimah" in out


async def test_not_found_is_honest():
    out = await skill(ar=EMPTY, en=EMPTY).try_handle(1, "معلومات عن كوكب زبلخ")
    assert "ما لقيت مقالا" in out and "زبلخ" in out


async def test_failure_is_honest():
    out = await skill(fail=True).try_handle(1, "معلومات عن دمشق")
    assert "ما جاوبت" in out and "عاصمة" not in out


async def test_bot_self_questions_pass_through():
    assert await skill().try_handle(1, "من هو صانعك؟") is None
    assert await skill().try_handle(1, "معلومات عن حالك") is None


async def test_non_wiki_passes_through():
    assert await skill().try_handle(1, "شو الطقس اليوم") is None
    assert await skill().try_handle(1, "كيف حالك") is None
    assert await skill().try_handle(1, "وين القبلة من هون؟") is None  # «من هون» (from here) is not «من هو» (who is)


async def test_arabizi_lookup():
    out = await skill().try_handle(1, "ma3lomat 3an dimashq")
    assert out and "دمشق" in out
