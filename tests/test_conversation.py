import asyncio

from app.brain.assistant import Assistant
from app.conversation import Batcher, PrefSkill, PrefStore, normalize_ar, with_reply_context
from app.memory import LongMemory
from app.memory_cmds import MemoryCommands
from tests.test_memory_cmds import Backend, Clock


class R:
    def __init__(self):
        self.calls = []
        self.last = None

    def all_models(self): return []

    async def complete(self, msgs, kind="fast", force=None, use_cache=False):
        self.calls.append(msgs)
        txt = "ملخص: علي سأل عن الذهب" if msgs[0]["role"] == "user" and "لخّص" in msgs[0]["content"] else "تمام"
        return type("Res", (), {"text": txt})()


def test_normalize():
    assert normalize_ar("أَكِّد المسح") == "اكد المسح"
    assert normalize_ar("ذاكرة") == "ذاكره" and normalize_ar("٢٠٢٦") == "2026"


def test_reply_context():
    assert with_reply_context("ايه", None) == "ايه"
    out = with_reply_context("ليش؟", "سعر الذهب 100")
    assert "سعر الذهب 100" in out and out.endswith("ليش؟")
    assert "…" in with_reply_context("x", "y" * 900)


async def test_batcher_merges_burst():
    b = Batcher(window=0.05)
    r = await asyncio.gather(b.submit(1, "a"), _later(b, "b", 0.02), _later(b, "c", 0.04))
    assert r[0] == "a\nb\nc" and r[1] is None and r[2] is None
    assert await b.submit(1, "solo") == "solo"  # next burst works


async def _later(b, t, d):
    await asyncio.sleep(d)
    return await b.submit(1, t)


async def test_batcher_chats_independent():
    b = Batcher(window=0.03)
    x, y = await asyncio.gather(b.submit(1, "a"), b.submit(2, "b"))
    assert (x, y) == ("a", "b")


async def test_prefs_commands_persist(tmp_path):
    st = PrefStore(str(tmp_path / "p.json"))
    sk = PrefSkill(st)
    assert "مختصرة" in await sk.try_handle(1, "جاوبني مختصر")
    assert "صوت" in await sk.try_handle(1, "لا تبعتلي صوت")
    assert PrefStore(str(tmp_path / "p.json")).get(1) == {"length": "short", "voice": "never", "tts": None, "saver": False}
    await sk.try_handle(1, "فَصّل أكثر بردودك")
    assert st.get(1)["length"] == "detailed"
    await sk.try_handle(1, "رد بالصوت دايما")
    assert st.get(1)["voice"] == "always"
    assert st.get(2) == {"length": "normal", "voice": "auto", "tts": None, "saver": False}
    assert await sk.try_handle(1, "شو سعر الذهب اليوم وكمان جاوبني بالتفصيل عن كل شي بالسوق العالمي وتأثير الفائدة على الاسعار كلها") is None
    assert await sk.try_handle(1, "كيفك") is None


async def test_prefs_reach_the_prompt_and_quote_reaches_model(tmp_path):
    st = PrefStore(str(tmp_path / "p.json"))
    st.set(1, length="short")
    r = R()
    a = Assistant(r, "sys", prefs=st)
    await a.reply(1, "ليش؟", quoted="الذهب نزل")
    msgs = r.calls[-1]
    assert "مختصرة" in msgs[0]["content"] and "الذهب نزل" in msgs[-1]["content"]


async def test_long_context_is_compressed_not_lost():
    r = R()
    a = Assistant(r, "sys", history_len=6, compress_chunk=4)
    for i in range(6):
        await a.reply(1, f"سؤال {i}")
    assert len(a._hist[1]) <= 6 + 2 and a._summary[1].startswith("ملخص")
    await a.reply(1, "وبعدين")
    assert "ملخص: علي سأل" in r.calls[-1][0]["content"]
    a.reset(1)
    assert 1 not in a._summary


async def test_compress_failure_still_bounded():
    class Bad(R):
        async def complete(self, msgs, kind="fast", force=None, use_cache=False):
            if "لخّص" in msgs[0]["content"]:
                raise RuntimeError("x")
            return await super().complete(msgs, kind, force)
    a = Assistant(Bad(), "s", history_len=4, compress_chunk=2)
    for i in range(12):
        await a.reply(1, f"q{i}")
    assert len(a._hist[1]) <= 12


async def test_commands_match_with_diacritics_and_variants():
    b = Backend()
    m = MemoryCommands(LongMemory(b), Clock())
    assert "حذفتها" in await m.try_handle(1, "انسَ القهوة")
    await m.try_handle(1, "إنسى كل شيء")
    assert "مسحت" in await m.try_handle(1, "أَكِّد المسح")
