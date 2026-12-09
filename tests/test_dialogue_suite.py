"""17.2.2: Arabic routing suite. Representative Syrian-dialect requests (written to mirror Ali's phrasing; not a copy of his
real chat log) against the pure matchers of the deterministic skills. Each phrase must be claimed by exactly the expected
layer, or by none (ordinary chat for the model). Catches one skill hijacking another's words, offline and without a model."""
import pytest

from app import activity as act
from app import docmaker, gdrive, gmail, mathlab, memory_cmds, reminders, voice
from app import gcal as gc


def claims(t: str) -> set[str]:
    out = set()
    for name, rx in (("gmail.list", gmail.LIST_RE), ("gmail.search", gmail.SEARCH_RE), ("gmail.wait_me", gmail.WAIT_ME_RE),
                     ("gmail.wait_them", gmail.WAIT_THEM_RE), ("gmail.read", gmail.READ_RE), ("gmail.link", gmail.LINK_RE),
                     ("gcal.list", gc.LIST_RE), ("gdrive.list", gdrive.LIST_RE), ("gdrive.search", gdrive.SEARCH_RE),
                     ("memory.show", memory_cmds.SHOW), ("memory.source", memory_cmds.SOURCE), ("memory.forget", memory_cmds.FORGET),
                     ("audit", act._AUDIT_ASK), ("audit.what", act._WHAT_ASK)):
        if rx.match(t.strip()):
            out.add(name)
    if docmaker.wanted_format(t):
        out.add("docmaker")
    if reminders.TRIGGER.search(t):
        out.add("reminder")
    if voice.voice_ask(t)[0]:
        out.add("voice")
    return out


CASES = [
    ("آخر الإيميلات", {"gmail.list"}),
    ("إيميلاتي", {"gmail.list"}),
    ("ابحث بإيميلاتي عن فاتورة الكهربا", {"gmail.search"}),
    ("شو الإيميلات اللي لازم أرد عليها؟", {"gmail.wait_me"}),
    ("مين ما رد علي؟", {"gmail.wait_them"}),
    ("اقرأ الرسالة 2", {"gmail.read"}),
    ("اربط الإيميل", {"gmail.link"}),
    ("شو عندي اليوم", {"gcal.list"}),
    ("ملفاتي بدرايف", {"gdrive.list"}),
    ("ابحث بدرايف عن العقد", {"gdrive.search"}),
    ("شو بتعرف عني", {"memory.show"}),
    ("من وين عرفت إني بدرس هندسة؟", {"memory.source"}),
    ("سجل التدقيق", {"audit"}),
    ("شو قريت وشو غيرت اليوم", {"audit.what"}),
    ("احسب 15 × 4", {"math.calc"}),
    ("اعمللي تقرير عن المبيعات بملف ورد", {"docmaker"}),
    ("جهز لي عرض تقديمي عن الذكاء الاصطناعي", {"docmaker"}),
    ("ذكرني بكرة الساعة 9 أدفع الفاتورة", {"reminder"}),
    ("جاوبني بصوتك شو أحسن لابتوب للدراسة", {"voice"}),
    # ordinary talk: the model answers, no deterministic layer may grab it
    ("هلق مرة تعبان من الدوام", set()),
    ("شو رأيك نبدأ مشروع جديد؟", set()),
    ("كيف الطقس بالشام هالأيام", set()),
    ("بدي نصيحة لمقابلة شغل بكرة", set()),
    ("شو الفرق بين الذكاء الاصطناعي والتعلم الآلي", set()),
    ("يعطيك العافية يا زلمة", set()),
    ("ليش الإنترنت بطيء اليوم", set()),
    ("ترجملي هالجملة للإنجليزي: صباح الخير", set()),
    ("عندي إيميل مهم من الجامعة، شو أكتب بالرد؟", set()),
    ("قديش بدي وقت لأتعلم بايثون", set()),
    ("ملخص كتاب العادات الذرية", set()),
]


@pytest.mark.parametrize("text,expected", CASES)
async def test_each_phrase_goes_to_exactly_its_layer(text, expected):
    got = claims(text)
    if await mathlab.MathLabSkill().try_handle(1, text):  # the calc matcher is broad; the skill itself decides if it is math
        got.add("math.calc")
    # reminders/voice are loose searches by design; they may co-claim only when expected
    assert got == expected, f"{text!r}: expected {expected}, got {got}"
