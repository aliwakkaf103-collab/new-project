import pytest

from app.apkanswer import XO_HTML, ApkAnswerSkill


class DM:
    def __init__(self):
        self._files = {}


@pytest.mark.parametrize("t", ["برمجلي apk لعبه اكس أو على الموبايل نفذ فقط", "بدي تطبيق أندرويد للملاحظات",
                               "اعملي APK لحاسبة", "build me an android app", "ممكن تسويلي تطبيق اندرويد؟"])
async def test_apk_request_gets_decisive_line(t):
    dm = DM()
    out = await ApkAnswerSkill(dm).try_handle(1, t)
    assert out and "ما بيطلع من عندي" in out and "pwabuilder.com" in out and "عينك" not in out
    assert ("xo.html" in dm._files.get(1, ("",))[0]) == ("اكس" in t.replace("أ", "ا"))


async def test_xo_request_delivers_real_game_file():
    dm = DM()
    out = await ApkAnswerSkill(dm).try_handle(1, "برمجلي apk لعبه اكس أو نفذ فقط")
    assert out and "بعتلتك ياها" in out
    name, data = dm._files[1]
    assert name == "xo.html" and data.decode() == XO_HTML


def test_xo_html_is_a_complete_game():
    h = XO_HTML
    assert h.count("<script>") == 1 and "إكس أو" in h and 'dir="rtl"' in h
    for marker in ("function winner", "function best", "function play", "لعبة جديدة", "ربحت"):
        assert marker in h
    assert h.count("const LINES") == 1 and h.strip().endswith("</html>")


@pytest.mark.parametrize("t", ["شو أخبارك", "عندي مشكلة بتطبيق اندرويد ما بيفتح", "شو رأيك بلعبة اكس أو",
                               "كيف بثبت ملف apk عالموبايل", "ارسم قطة"])
async def test_non_requests_pass_through(t):
    dm = DM()
    assert await ApkAnswerSkill(dm).try_handle(1, t) is None and not dm._files


async def test_repeat_asks_get_the_same_short_answer():
    dm = DM()
    a = await ApkAnswerSkill(dm).try_handle(1, "برمجلي apk لعبه اكس أو")
    b = await ApkAnswerSkill(dm).try_handle(1, "قلتلك بدي apk لعبة اكس أو، نفذ")
    assert a == b


async def test_bot_sends_the_game_document():
    import io
    from types import SimpleNamespace

    from bots.telegram_bot import build_router
    sent = []

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(("text", t))
        async def answer_document(self, d, caption=None, **k): sent.append(("doc", d.filename))

    class Bot:
        async def download(self, f): return io.BytesIO(b"x")
        async def send_chat_action(self, *a, **k): return None

    class DM:
        def __init__(self): self._files = {}
        def take_file(self, cid): return self._files.pop(cid, None)

    class Asst:
        def __init__(self, dm): self.pre_skills = [ApkAnswerSkill(dm)]
        async def reply(self, cid, t):
            for sk in self.pre_skills:
                r = await sk.try_handle(cid, t)
                if r is not None:
                    return r
            return "نص عادي"

    dm = DM()
    r = build_router(Asst(dm), [1], None, None, object(), None, None, docmaker=dm)
    th = next(x for x in r.message.handlers if x.callback.__name__ == "text").callback
    await th(Msg(bot=Bot(), chat=SimpleNamespace(id=1), text="برمجلي apk لعبه اكس أو نفذ فقط"))
    assert [s[0] for s in sent] == ["text", "doc"] and sent[1][1] == "xo.html" and "ما بيطلع من عندي" in sent[0][1]
