import pytest

from app.apkanswer import ApkAnswerSkill
from app.arabizi import candidates, looks_arabizi
from app.images import Images
from app.langdetect import detect
from app.smalltalk import SmalltalkSkill


def test_looks_arabizi_signals():
    assert looks_arabizi("3tini soura l shams") and looks_arabizi("shu a5barak") and looks_arabizi("barmajli apk la3be")
    assert not looks_arabizi("show me a picture of a cat") and not looks_arabizi("عطيني صورة") and not looks_arabizi("")
    assert not looks_arabizi("2026") and not looks_arabizi("play mp3 now please")


def test_detect_digit_strength():
    assert detect("3tini soura l shams") == "arabizi" and detect("la3be 7ilwe") == "arabizi"
    assert detect("play mp3 now") == "en" and detect("h264 file") == "en"


def test_candidates_transliterate_and_attach_the_article():
    c = candidates("3tini soura l shams")
    assert "عطيني صوره الشمس" in c and len(c) <= 96
    assert "عطيني صوره فيل من النت" in candidates("3tini soura feel men l net")
    assert candidates("show me a picture of a cat") == []


def test_candidates_keep_tech_terms_latin():
    c = candidates("barmajli apk la3be")
    assert any("برمجلي apk" in x for x in c)


def test_staged_order_surfaces_single_token_deviations_early():
    c = candidates("3tini soura l shams")
    assert c.index("عطيني صوره الشمس") < 40


def test_images_intent_understands_arabizi():
    im = Images(None)
    assert im.intent("3tini soura l shams") == "generate"
    assert im.intent("3tini soura feel men l net") == "find"
    assert im.intent("badi soura l 2amar") == "generate"
    assert im.intent("show me a picture of a cat") == "generate"  # English path untouched


@pytest.mark.parametrize("t", ["shu fiik tsa3edni", "kifak", "shu a5barak", "shu a5barak l yom"])
async def test_smalltalk_understands_arabizi(t):
    assert await SmalltalkSkill().try_handle(1, t) is not None


async def test_smalltalk_arabizi_real_questions_pass_through():
    assert await SmalltalkSkill().try_handle(1, "shu a5bar l match") is None


async def test_apk_answer_understands_arabizi():
    class DM:
        def __init__(self): self._files = {}
    dm = DM()
    out = await ApkAnswerSkill(dm).try_handle(1, "barmajli apk la3be xo nafiz bas")
    assert out and "ما بيطلع من عندي" in out and dm._files[1][0] == "xo.html"
    dm2 = DM()
    out2 = await ApkAnswerSkill(dm2).try_handle(1, "badi app android l l mwada3")
    assert out2 and "ما بيطلع من عندي" in out2 and not dm2._files


def test_original_text_is_never_rewritten():
    from app.imgintent import classify
    assert classify("3tini soura l shams") == ("generate", "الشمس")  # subject in Arabic for the search query


def test_doubled_letters_and_final_ya_readings():
    assert "شو بتعرف عني" in candidates("shu bt3ref 3anne")  # doubled n is emphasis
    assert any(v.startswith("انس") for v in candidates("insa l ahwe"))  # initial i reads as alef, final a can be ى


class _Mem:
    def __init__(self): self.forgotten = []
    async def list_all(self, chat_id): return [{"memory": "بيحب القهوة السادة", "created_at": "2026-01-01"}]
    async def forget(self, q, chat_id):
        self.forgotten.append(q)
        return [q]
    async def forget_all(self, chat_id): return 2
    async def dedupe_exact(self, chat_id): return 0
    async def sources(self, q, chat_id): return []


async def test_memory_commands_understand_arabizi():
    from app.memory_cmds import MemoryCommands
    m = MemoryCommands(_Mem())
    out = await m.try_handle(1, "shu bt3ref 3anne")
    assert out and "القهوة" in out
    m2 = MemoryCommands(_Mem())
    out2 = await m2.try_handle(1, "insa l ahwe")
    assert out2 and out2.startswith("نسيت") and m2.memory.forgotten
    assert await MemoryCommands(_Mem()).try_handle(1, "please show me my settings") is None  # English untouched


def test_volatile_gate_catches_arabizi_fresh_asks():
    from app.brain.assistant import _volatile_hit
    assert _volatile_hit("kam 3adeel l dollar l yom") and _volatile_hit("shu a5bar l match")
    assert _volatile_hit("شو سعر الذهب اليوم") and not _volatile_hit("7ikili 2isa 7ilwe") and not _volatile_hit("show me a picture of a cat")


async def test_reminders_gate_understands_arabizi_but_parses_original():
    from datetime import datetime

    from app.reminders import CLARIFY_TASK, TZ, ParsedReminder, Reminders, ReminderStore
    now = datetime(2026, 12, 7, 18, 0, tzinfo=TZ).timestamp()

    class R:
        async def complete_structured(self, messages, response_model, kind="fast", **kw):
            self.user_text = messages[-1]["content"]
            return ParsedReminder(is_reminder=True, task="اتصل ع الدكتور", due_iso="2026-12-08T09:00:00+03:00")

    r = Reminders(ReminderStore(), R(), clock=lambda: now)
    out = await r.try_handle(1, "zakkerni bokra asel 3a l doctor")
    assert out and "ذكّرك" in out
    assert r.router.user_text == "zakkerni bokra asel 3a l doctor"  # the model parser sees the original, never a variant

    class NoCall:
        async def complete_structured(self, *a, **k):
            raise AssertionError("model must not run for a bare Arabizi reminder")

    r2 = Reminders(ReminderStore(), NoCall(), clock=lambda: now)
    assert await r2.try_handle(1, "zakkerni bokra") == CLARIFY_TASK
    assert await r2.try_handle(1, "shu a5bar l match") is None  # not a reminder: no gate, no model


async def test_arabizi_recurring_interval_creates_reminder_without_model():
    from datetime import datetime

    from app.reminders import CLARIFY_TASK, TZ, Reminders, ReminderStore
    now = datetime(2026, 12, 7, 18, 0, tzinfo=TZ).timestamp()

    class NoCall:
        async def complete_structured(self, *a, **k):
            raise AssertionError("intervals never touch the model")

    r = Reminders(ReminderStore(":memory:"), NoCall(), clock=lambda: now)
    out = await r.try_handle(1, "zakkerni kel sa3tein ashouf l mail")
    assert out and "كل ساعتين" in out and "ashouf l mail" in out  # the task stays in Ali's own words
    rows = r.store.recurring(1)
    assert len(rows) == 1 and rows[0][3] == "every:120"
    r2 = Reminders(ReminderStore(":memory:"), NoCall(), clock=lambda: now)
    assert await r2.try_handle(1, "zakkerni kel nos sa3a") == CLARIFY_TASK  # interval but no task: ask, never invent
    from app.reminders import ParsedReminder

    class Pass:
        async def complete_structured(self, *a, **k):
            return ParsedReminder(is_reminder=False)

    r3 = Reminders(ReminderStore(":memory:"), Pass(), clock=lambda: now)
    assert await r3.try_handle(1, "zakkerni kel 2 da2ay2") is None  # under the 5-minute floor: falls to the model, not an interval


async def test_arabizi_recurring_cancel_list_and_snooze():
    from datetime import datetime

    from app.reminders import TZ, Reminders, ReminderStore
    base = datetime(2026, 12, 7, 18, 0, tzinfo=TZ).timestamp()
    clock = [base]

    class NoCall:
        async def complete_structured(self, *a, **k):
            raise AssertionError("management commands never touch the model")

    store = ReminderStore(":memory:")
    r = Reminders(store, NoCall(), clock=lambda: clock[0])
    await r.try_handle(1, "zakkerni kel sa3tein ashouf l mail")
    out = await r.try_handle(1, "shu l tazkirat l moukarrara")
    assert out and "ashouf l mail" in out and "كل ساعتين" in out
    out2 = await r.try_handle(1, "al8i l tazkirat l moukarara")
    assert out2 and out2.startswith("ألغيت") and not store.recurring(1)

    # snooze: a reminder that just fired is re-armed from an Arabizi message
    store.note_fired(1, "ادفع الفاتورة", base - 60)
    out3 = await r.try_handle(1, "zakkerni ba3d 10 da2ay2")
    assert out3 and "برجع ذكّرك" in out3 and "10 دقايق" in out3
