"""ConnectSkill regression tests (reviewer #2, N2/N3): «اربط X» routes deterministically."""
import asyncio

from app.connect import ASK, ConnectSkill, _lev1


class FakeSkill:
    def __init__(self, reply="OK"):
        self.reply = reply
        self.seen = []

    async def try_handle(self, cid, text):
        self.seen.append(text)
        return self.reply


def run(coro):
    return asyncio.run(coro)


def make():
    cal, mail, drv = FakeSkill("CAL"), FakeSkill("MAIL"), FakeSkill("DRIVE")
    return ConnectSkill(cal, mail, drv), cal, mail, drv


def test_calendar_phrases_and_typos():
    for phrase in ("اربط التقويم", "اربط الكالندر", "اربك التقويم", "ربطني التقويم", "ربوط الكالندر", "link calendar"):
        cs, cal, mail, drv = make()
        assert run(cs.try_handle(1, phrase)) == "CAL", phrase
        assert cal.seen == ["اربط التقويم"], phrase


def test_gmail_aliases_latin_and_arabic():
    for phrase in ("اربط الايميل", "ربط gmail", "اربط جيميل", "اربط بريدي", "اربط ايميلي", "connect mail"):
        cs, cal, mail, drv = make()
        assert run(cs.try_handle(1, phrase)) == "MAIL", phrase
        assert mail.seen == ["اربط الإيميل"], phrase


def test_drive_aliases():
    for phrase in ("اربط درايف", "ربط drive", "اربط google drive", "اربط جوجل درايف"):
        cs, cal, mail, drv = make()
        assert run(cs.try_handle(1, phrase)) == "DRIVE", phrase
        assert drv.seen == ["اربط درايف"], phrase


def test_desktop_words_fall_through():
    cs, cal, mail, drv = make()
    assert run(cs.try_handle(1, "اربط الكمبيوتر")) is None
    assert run(cs.try_handle(1, "اربط الجهاز")) is None
    assert not cal.seen and not mail.seen and not drv.seen


def test_bare_verb_asks_once_and_remember_answer():
    cs, cal, mail, drv = make()
    assert run(cs.try_handle(7, "ربط")) == ASK
    assert run(cs.try_handle(7, "اربط")) == ASK  # still asked again? no: svc None -> asks again, fine
    assert run(cs.try_handle(7, "التقويم")) == "CAL"  # pending answer resolves without a verb
    assert not cs._pending


def test_unlink_is_not_connect():
    cs, cal, mail, drv = make()
    assert run(cs.try_handle(1, "احذف ربط الايميل")) is None
    assert run(cs.try_handle(1, "افصل درايف")) is None
    assert not mail.seen and not drv.seen


def test_no_verb_no_service_passes():
    cs, cal, mail, drv = make()
    assert run(cs.try_handle(1, "شو أسعار الذهب")) is None
    assert run(cs.try_handle(1, "قرأتلك رسالة حلوة")) is None


def test_lev1():
    assert _lev1("اربك", "اربط")
    assert _lev1("ارط", "اربط")
    assert not _lev1("اربططط", "اربط")
    assert not _lev1("ذهب", "اربط")
