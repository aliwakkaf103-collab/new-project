from app.brain.assistant import Assistant
from app.capabilities import CapabilityStore, Escalator
from app.digest import FWD_PREFIX
from app.persona import PERSONA
from app.profiles import Profiles
from app.teamnote import LABEL, PER_HOUR, TeamNote
from tests.test_extras import R


def mk(clock=None):
    sent, store = [], CapabilityStore(":memory:")

    async def notify(subject, body): sent.append((subject, body))
    esc = Escalator(store, notify)
    return TeamNote(esc, clock or (lambda: 1000.0)), store, sent


async def test_files_verbatim_with_user_data_label_and_confirms():
    t, store, sent = mk()
    out = await t.try_handle(7, "للفريق: بدي تضيفوا ميزة X\nوشكرا")
    assert "وصّلت" in out
    rows = store.list()
    assert len(rows) == 1 and rows[0]["message"] == "بدي تضيفوا ميزة X\nوشكرا" and rows[0]["need"] == LABEL
    assert sent and "ميزة X" in sent[0][1] and "chat id: 7" in sent[0][1]


async def test_variants_and_non_matches():
    t, store, _ = mk()
    for text in ("بلّغ الفريق: مرحبا", "بلغ الفريق: مرحبا", "رسالة للفريق: مرحبا"):
        assert await t.try_handle(1, text)
    for text in ("حكيت للفريق: شي", "شو رأيك بالفريق؟", "للفريق شي بدون نقطتين"):
        assert await t.try_handle(1, text) is None
    assert "شو بدك قله" in await t.try_handle(1, "للفريق:   ")
    assert len(store.list()) == 3


async def test_rate_limit_per_user_and_long_text_cut():
    now = [1000.0]
    t, store, _ = mk(lambda: now[0])
    for _ in range(PER_HOUR):
        assert "وصّلت" in await t.try_handle(1, "للفريق: x")
    assert "جرب بعد شوي" in await t.try_handle(1, "للفريق: x")
    assert "وصّلت" in await t.try_handle(2, "للفريق: x" + "ي" * 5000)
    assert len(store.list()[-1]["message"]) < 2100
    now[0] += 3601
    assert "وصّلت" in await t.try_handle(1, "للفريق: x")


async def test_forwarded_text_cannot_file_and_assistant_routes_it():
    t, store, _ = mk()
    a = Assistant(R("رد"), PERSONA, profiles=Profiles(":memory:", {1}), pre_skills=[t])
    assert "وصّلت" in await a.reply(2, "للفريق: مرحبا")
    n = len(store.list())
    assert "وصّلت" not in await a.reply(2, FWD_PREFIX + "للفريق: مرحبا")
    assert len(store.list()) == n


async def test_relay_variants_and_empty_ones():
    class E:
        async def file(self, c, b, label):
            return 7
    t = TeamNote(E())
    for text in ("حكي الفريق: بدي ميزة", "قول للفريق بدي ميزة", "قل للفريق ضيفوا X", "بلغ الفريق مرحبا", "للفريق: x"):
        assert "وصّلت" in await t.try_handle(1, text), text
    for text in ("قل للفريق", "حكي الفريق", "للفريق:"):
        assert "شو بدك قله" in await t.try_handle(1, text), text
    for text in ("الفريق خسر مبارح", "للفريق شي", "قول لفريق التطوير شي"):
        assert await t.try_handle(1, text) is None, text
