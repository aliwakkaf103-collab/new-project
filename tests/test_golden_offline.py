"""Offline golden Arabic set (review item 11): deterministic rule layers only, no model, no network.
Cases are real phrasings; each row is (input, expected). The live-model set stays in tests/live."""
import pytest

from app.access import _ADD, _DEL, _LIST
from app.activity import _ASK
from app.killswitch import KILL_OFF, KILL_ON
from app.reminders import bare_reminder, every_minutes, every_phrase, mentioned_weekday
from app.tools.gold import parse_pair
from app.voice import voice_ask

BARE = [('ذكّرني بكرا', 1), ('فكرني الساعة ٩', 1), ('ذكّرني الجمعة', 1), ('ذكّرني الجمعة الساعة ٩ اتصل بالدكتور', 0), ('ذكرني اتصل بماما بعد ساعة', 0), ('كيفك', 0), ('ذكرني بكرا', 1), ('ذكّرني اليوم', 1), ('ذكرني الاثنين', 1), ('ذكرني بكرا الساعة 5 اشتري خبز', 0)]
EVERY = [('كل ساعتين', 120), ('كل 30 دقيقة', 30), ('كل ساعة', 60), ('كل ٣ ساعات', 180), ('بعد ساعة', None), ('كل يوم الساعة 8', None)]
WEEKDAY = [('الجمعة', 4), ('يوم الاثنين', 0), ('السبت الجاي', 5), ('بكرا', None), ('الأحد', 6), ('الثلاثاء', 1), ('الاربعاء', 2), ('الخميس', 3)]

KILL_ON_YES = ['أوقف البوت', 'اوقف البوت', 'وقف البوت', 'أوقف البوت!', 'إوقف البوت.']
KILL_OFF_YES = ['شغّل البوت', 'شغل البوت', 'رجّع البوت', 'رجع البوت', 'شغّل البوت؟']
KILL_NO = ['أوقف البوت عن جد', 'ليش أوقف البوت', 'شغّل البوت عني', 'stop the bot', 'كيفك', 'البوت', 'أوقف', 'شغّل', 'أوقف الموسيقى', 'رجع الكتاب']
ASK_YES = ['شو عملت اليوم', 'شو عملت اليوم؟', 'شو سويت اليوم', 'ماذا فعلت اليوم', 'شو عملت هليوم؟']
ASK_NO = ['شو عملت امبارح', 'شو عملت', 'كيفك اليوم', 'شو الحال', 'ماذا فعلت']
WL_ADD = ['ضيف 123456', 'اضف 123456', 'أضف 99999', 'زيد 5551234', 'ضيف مستخدم 5551234']
WL_NO = ['ضيف 12', 'ضيف مستخدم', 'ضيف علي', 'ضيف 123456 وكمان 777777', 'ضيفلي 123456']
WL_DEL = ['شيل 123456', 'احذف 99999', 'امسح مستخدم 5551234', 'ازل 123456', 'أزل 123456']
WL_LIST = ['اعرض القائمة', 'وري القايمة', 'شو المسموحين', 'عرض المشتركين', 'اعرض لي القائمة']
VOICE_YES = ['جاوبني بالصوت', 'اقرأها بصوتك']
VOICE_NO = ['كيفك', 'اكتبلي', 'شو الأخبار', 'مرحبا']
PAIR = [("الدولار مقابل الليرة التركية", ("USD", "TRY")), ("الدولار بالتركي", ("USD", "TRY")), ('usd to eur', ('USD', 'EUR')), ('اليورو', ('EUR', 'SYP')), ('سعر الدولار', ('USD', 'SYP'))]

@pytest.mark.parametrize("t,exp", BARE)
def test_bare_reminder(t, exp):
    assert bare_reminder(t) is bool(exp)


@pytest.mark.parametrize("t,exp", EVERY)
def test_every_phrase(t, exp):
    assert every_phrase(t)[0] == exp


@pytest.mark.parametrize("t,exp", WEEKDAY)
def test_weekday(t, exp):
    assert mentioned_weekday(t) == exp


@pytest.mark.parametrize("t", KILL_ON_YES)
def test_kill_on(t):
    assert KILL_ON.search(t) and not KILL_OFF.search(t)


@pytest.mark.parametrize("t", KILL_OFF_YES)
def test_kill_off(t):
    assert KILL_OFF.search(t) and not KILL_ON.search(t)


@pytest.mark.parametrize("t", KILL_NO)
def test_kill_no(t):
    assert not KILL_ON.search(t) and not KILL_OFF.search(t)


@pytest.mark.parametrize("t", ASK_YES)
def test_ask_yes(t):
    assert _ASK.match(t)


@pytest.mark.parametrize("t", ASK_NO)
def test_ask_no(t):
    assert not _ASK.match(t)


@pytest.mark.parametrize("t", WL_ADD)
def test_wl_add(t):
    assert _ADD.match(t) and not _DEL.match(t)


@pytest.mark.parametrize("t", WL_NO)
def test_wl_no(t):
    assert not (_ADD.match(t) or _DEL.match(t) or _LIST.match(t))


@pytest.mark.parametrize("t", WL_DEL)
def test_wl_del(t):
    assert _DEL.match(t) and not _ADD.match(t)


@pytest.mark.parametrize("t", WL_LIST)
def test_wl_list(t):
    assert _LIST.match(t)


@pytest.mark.parametrize("t", VOICE_YES)
def test_voice_yes(t):
    assert voice_ask(t)[0] is True


@pytest.mark.parametrize("t", VOICE_NO)
def test_voice_no(t):
    assert voice_ask(t)[0] is False


@pytest.mark.parametrize("t,exp", PAIR)
def test_pair(t, exp):
    assert parse_pair(t) == exp


def test_every_minutes_roundtrip():
    assert every_minutes("every:120") == 120 and every_minutes("daily") is None
