from app.brain.assistant import Assistant
from app.brain.research import Plan, Researcher
from app.conversation import PrefSkill, PrefStore, pick_voice
from app.memory import LongMemory
from app.memory_cmds import MemoryCommands
from app.voice import Voice
from tests.test_memory_cmds import Backend, Clock


class FakeRouter:
    def __init__(self, plan: Plan | None, answer="جواب"):
        self.plan_, self.answer = plan, answer
        self.systems = []
        self.last = None

    def all_models(self): return []

    async def complete_structured(self, msgs, model, kind="fast", **k):
        self.plan_msgs = msgs
        if self.plan_ is None:
            raise RuntimeError("planner down")
        return self.plan_

    async def complete(self, msgs, kind="fast", force=None, **k):
        self.systems.append(msgs[0]["content"])
        self.kind = kind
        return type("R", (), {"text": self.answer})()


class Searcher:
    def __init__(self, srcs): self.srcs, self.qs = srcs, []

    async def gather(self, q):
        self.qs.append(q)
        return self.srcs


SRC = [("Best AI", "https://x.test/a", "model X is the best as of Dec 2026")]


async def test_any_phrasing_gets_searched_when_planner_says_so_and_sources_appended():
    r = FakeRouter(Plan(needs_search=True, queries=["best AI model December 2026"]), "الأفضل هلق X [1]")
    s = Searcher(SRC)
    a = Assistant(r, "sys", researcher=Researcher(r, s))
    out = await a.reply(1, "ليش الكل عم يحكي عن النموذج الجديد؟")
    assert s.qs == ["best AI model December 2026"] and "https://x.test/a" in out and out.startswith("الأفضل هلق")
    assert "model X is the best" in r.systems[-1] and "تاريخ اليوم" in r.systems[-1]


async def test_followup_gets_conversation_context_in_plan():
    r = FakeRouter(Plan(needs_search=False), "تمام")
    a = Assistant(r, "sys", researcher=Researcher(r, Searcher([])))
    await a.reply(1, "شو أفضل نموذج ذكاء اصطناعي؟")
    await a.reply(1, "بس نزل بعدين كتير")
    assert "شو أفضل نموذج" in r.plan_msgs[-1]["content"] and "بس نزل بعدين كتير" in r.plan_msgs[-1]["content"]


async def test_no_search_no_sources_and_planner_failure_is_safe():
    r = FakeRouter(Plan(needs_search=False), "أهلين")
    a = Assistant(r, "sys", researcher=Researcher(r, Searcher(SRC)))
    assert await a.reply(1, "كيفك اليوم يا صاحبي") == "أهلين"
    r2 = FakeRouter(None, "أهلين")
    a2 = Assistant(r2, "sys", researcher=Researcher(r2, Searcher(SRC)))
    assert await a2.reply(1, "كيفك اليوم يا صاحبي") == "أهلين"


async def test_search_found_nothing_tells_model_not_to_guess():
    r = FakeRouter(Plan(needs_search=True, queries=["q"]), "ما قدرت أتأكد")
    a = Assistant(r, "sys", researcher=Researcher(r, Searcher([])))
    out = await a.reply(1, "شو سعر الدولار هلق بالسوق؟")
    assert "ما لقيت مصادر" in r.systems[-1] and "المصادر" not in out


async def test_longer_messages_use_the_deep_model():
    r = FakeRouter(Plan(), "x")
    a = Assistant(r, "sys")
    await a.reply(1, "اشرحلي كيف بيشتغل التضخم بالتفصيل")
    assert r.kind == "deep"
    await a.reply(1, "مرحبا")
    assert r.kind == "fast"


async def test_whats_known_about_me_is_a_natural_summary_without_raw_dates():
    b = Backend()
    seen = {}

    async def summ(items):
        seen["items"] = items
        return "بعرف إنك علي وبتحب القهوة."
    m = MemoryCommands(LongMemory(b), Clock(), summarize=summ)
    out = await m.try_handle(1, "شو بتعرف عني؟")
    assert out == "بعرف إنك علي وبتحب القهوة." and len(seen["items"]) == 3
    raw = await m.try_handle(1, "اعرض ذاكرتك كاملة")
    assert "1. علي بحب القهوة" in raw and "2026" not in raw


async def test_summary_failure_falls_back_to_plain_list():
    async def bad(items): raise RuntimeError("x")
    m = MemoryCommands(LongMemory(Backend()), Clock(), summarize=bad)
    assert "هاد كل اللي بعرفه" in await m.try_handle(1, "شو بتعرف عني")


async def test_dedupe_exact_only_removes_identical_text():
    b = Backend()
    b.items = {"1": "علي بحب القهوة", "2": "علي بحب القهوة.", "3": "علي ساكن بدمشق", "4": "علي بحب الشاي"}
    mem = LongMemory(b)
    assert await mem.dedupe_exact() == 1 and sorted(b.items) == ["1", "3", "4"]
    m = MemoryCommands(mem, Clock())
    assert "ما لقيت أي تكرار" in await m.try_handle(1, "شيل المكرر")


def test_pick_voice():
    assert pick_voice("بدي صوت رجالي") == ("gemini:Puck", "Puck، ذكر")
    assert pick_voice("صوت انثى")[0] == "gemini:Erinome"
    assert pick_voice("صوت لبناني")[0] == "edge:ar-LB-LaylaNeural"
    assert pick_voice("صوت لبناني رجالي")[0] == "edge:ar-LB-RamiNeural"
    assert pick_voice("صوت aoede")[0] == "gemini:Aoede"
    assert pick_voice("رجع الصوت القديم")[0] == "edge:ar-SY-AmanyNeural"
    assert pick_voice("كيفك") is None


async def test_can_change_voice_is_answered_helpfully_and_persisted(tmp_path):
    st = PrefStore(str(tmp_path / "p.json"))
    sk = PrefSkill(st)
    menu = await sk.try_handle(1, "فيكي تغيري صوتك")
    assert "أكيد" in menu and "Puck" in menu and "كتابة" not in menu
    assert "غيرت صوتي" in await sk.try_handle(1, "غيري صوتك لصوت رجالي")
    assert st.get(1)["tts"] == "gemini:Puck" and st.sample[1] is True
    assert "رح تسمع عينة" in await sk.try_handle(1, "صوت لبناني")
    assert PrefStore(str(tmp_path / "p.json")).get(1)["tts"] == "edge:ar-LB-LaylaNeural"
    assert "تمام" in await sk.try_handle(1, "رد بالصوت دايما") and st.get(1)["voice"] == "always"


async def test_gemini_tts_primary_then_edge_fallback_and_cooldown(tmp_path):
    calls = []

    async def gem(text, name, key):
        calls.append(("gem", name))
        return b"wav"

    async def edge(text, voice, path):
        calls.append(("edge", voice))
        path.write_bytes(b"mp3")

    async def conv(src, dst): dst.write_bytes(b"ogg")
    v = Voice(str(tmp_path), "key", tts_fn=edge, convert_fn=conv, gemini_tts_fn=gem)
    assert await v.synthesize("أهلين") == b"ogg" and calls == [("gem", "Erinome")]
    calls.clear()
    assert await v.synthesize("شو الأخبار", voice="gemini:Puck") == b"ogg" and calls == [("gem", "Puck")]

    async def gem_bad(text, name, key): raise RuntimeError("429")
    v2 = Voice(str(tmp_path / "b"), "key", tts_fn=edge, convert_fn=conv, gemini_tts_fn=gem_bad)
    calls.clear()
    assert await v2.synthesize("نص جديد") == b"ogg" and calls == [("edge", "ar-SY-AmanyNeural")]
    calls.clear()
    await v2.synthesize("نص تاني")  # Gemini on cooldown: straight to Edge
    assert calls == [("edge", "ar-SY-AmanyNeural")]
    calls.clear()
    assert await v2.synthesize("نص تالت", voice="edge:ar-LB-RamiNeural") == b"ogg" and calls == [("edge", "ar-LB-RamiNeural")]
