"""17.2.2: Arabic routing suite. Representative Syrian-dialect requests (written to mirror Ali's phrasing; not a copy of his
real chat log) against the pure matchers of the deterministic skills. Each phrase must be claimed by exactly the expected
layer, or by none (ordinary chat for the model). Catches one skill hijacking another's words, offline and without a model."""
import pytest

from app import activity as act
from app import (
    convert,
    docmaker,
    gdrive,
    gmail,
    hijri,
    mathlab,
    memory_cmds,
    occasions,
    prayer,
    qibla,
    quran,
    rainwatch,
    rates,
    reminders,
    sun,
    voice,
    weather,
    wiki,
)
from app import gcal as gc


def claims(t: str) -> set[str]:
    from app.arabizi import (
        candidates as _ar_cands,  # production matches against Arabizi variants too
    )
    out = set()
    forms = [t.strip()] + _ar_cands(t)
    for name, rx in (("gmail.list", gmail.LIST_RE), ("gmail.search", gmail.SEARCH_RE), ("gmail.wait_me", gmail.WAIT_ME_RE),
                     ("gmail.wait_them", gmail.WAIT_THEM_RE), ("gmail.read", gmail.READ_RE), ("gmail.link", gmail.LINK_RE),
                     ("gcal.list", gc.LIST_RE), ("gdrive.list", gdrive.LIST_RE), ("gdrive.search", gdrive.SEARCH_RE),
                     ("memory.show", memory_cmds.SHOW), ("memory.source", memory_cmds.SOURCE), ("memory.forget", memory_cmds.FORGET),
                     ("audit", act._AUDIT_ASK), ("audit.what", act._WHAT_ASK), ("weather", weather.ASK), ("prayer", prayer.ASK), ("wiki", wiki.ASK), ("rates", rates.ASK), ("hijri", hijri.ASK), ("qibla", qibla.ASK), ("rain", rainwatch.SUB_RE), ("quran", quran.ASK), ("convert", convert.CLAIM), ("gcal.next", gc.NEXT_RE), ("gcal.week", gc.WEEK_RE), ("sun", sun.ASK), ("occasions", occasions.ASK)):
        if any(rx.match(f) for f in forms):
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
    ("كيف الطقس بالشام هالأيام", {"weather"}),
    ("شو الطقس بكرة", {"weather"}),
    ("شو الطقس بدمشق", {"weather"}),
    ("شو الجو بحلب بكرة", {"weather"}),
    ("مواقيت الصلاة اليوم", {"prayer"}),
    ("متى أذان المغرب", {"prayer"}),
    ("معلومات عن دمشق", {"wiki"}),
    ("من هو ابن خلدون", {"wiki"}),
    ("قديش سعر الدولار اليوم", {"rates"}),
    ("شو أسعار الصرف", {"rates"}),
    ("شو التاريخ اليوم", {"hijri"}),
    ("قديش التاريخ الهجري", {"hijri"}),
    ("وين القبلة من هون", {"qibla"}),
    ("نبّهني عالمطر", {"rain", "reminder"}),  # co-claim: the rain pre-skill runs before the loose reminder search in production
    ("شو أقرب موعد", {"gcal.next"}),
    ("مواعيد الأسبوع", {"gcal.week"}),
    ("شو عندي هالأسبوع", {"gcal.week"}),
    ("شو المناسبة اليوم", {"occasions"}),
    ("فيه مناسبة إسلامية بكرا", {"occasions"}),
    ("متى الشروق", {"sun"}),
    ("متى بتغيب الشمس بكرا", {"sun"}),
    ("آية اليوم", {"quran"}),
    ("حول 10 كم لميل", {"convert"}),
    ("بدي نصيحة لمقابلة شغل بكرة", set()),
    ("شو الفرق بين الذكاء الاصطناعي والتعلم الآلي", set()),
    ("يعطيك العافية يا زلمة", set()),
    ("ليش الإنترنت بطيء اليوم", set()),
    ("ترجملي هالجملة للإنجليزي: صباح الخير", set()),
    ("عندي إيميل مهم من الجامعة، شو أكتب بالرد؟", set()),
    ("قديش بدي وقت لأتعلم بايثون", set()),
    ("ملخص كتاب العادات الذرية", set()),
    # Arabizi routing: the same layers must hear Latin-typed Syrian chat (3.2.2), and nothing else may grab it
    ("zakkerni bokra asel 3a l doctor", {"reminder"}),
    ("fakkerni kel yom ashouf l mail", {"reminder"}),
    ("nabbehni bukra", {"reminder"}),
    ("shu bt3ref 3anne", {"memory.show"}),
    ("insa l ahwe", {"memory.forget"}),
    ("shu a5bar l match", set()),
    ("7ikili 2isa 7ilwe", set()),
    ("kam 3adeel l dollar", set()),
    ("tell me a joke", set()),
    ("show me the weather", set()),
]


@pytest.mark.parametrize("text,expected", CASES)
async def test_each_phrase_goes_to_exactly_its_layer(text, expected):
    got = claims(text)
    if await mathlab.MathLabSkill().try_handle(1, text):  # the calc matcher is broad; the skill itself decides if it is math
        got.add("math.calc")
    # reminders/voice are loose searches by design; they may co-claim only when expected
    assert got == expected, f"{text!r}: expected {expected}, got {got}"
