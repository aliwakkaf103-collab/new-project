import json

import pytest

from app.whatsnew import ASK, WhatsNewSkill, latest

MD = (
    "x\n**سجل التغييرات (4.13 إلى 4.14، 9 كانون الأول 2026):** إصلاح ثلاثة اختطافات. تفصيل ثاني.\n\n"
    "**سجل التغييرات (4.12 إلى 4.13، 9 كانون الأول 2026):** مواءمة تتبّع.\n"
    "**سجل التغييرات (4.11 إلى 4.12، 9 كانون الأول 2026):** رابط.\n"
    "**سجل التغييرات (4.10 إلى 4.11، 9 كانون الأول 2026):** قديم.\n"
)


def skill(tmp_path, owner=True, md=MD):
    if md is not None:
        (tmp_path / "PROJECT_TREE.md").write_text(md, encoding="utf-8")
        (tmp_path / "progress.json").write_text(json.dumps({"version": "4.14"}), encoding="utf-8")
    return WhatsNewSkill(lambda c: owner and c == 1, tmp_path)


@pytest.mark.parametrize("t", ["شو في جديد", "شو في جديد؟", "شو تغير", "شو تغيّر؟", "شو في جديد بالبوت", "ايش جديد"])
def test_asks_match(t):
    assert ASK.match(t)


@pytest.mark.parametrize("t", ["شو في جديد بالأخبار اليوم عن الاقتصاد", "في جديد عندك بالمطبخ", "شو تغير بحياتك", "شو الجديد بسوريا"])
def test_other_questions_not_matched(t):
    assert not ASK.match(t)


def test_latest_newest_first_and_limit():
    items = latest(MD)
    assert [i[0] for i in items] == ["4.13 إلى 4.14", "4.12 إلى 4.13", "4.11 إلى 4.12"]


async def test_owner_gets_version_and_honest_source(tmp_path):
    out = await skill(tmp_path).try_handle(1, "شو في جديد؟")
    assert "النسخة 4.14" in out and "إصلاح ثلاثة" in out and "مو من فحص حي" in out and "4.10" not in out


async def test_non_owner_falls_through(tmp_path):
    assert await skill(tmp_path).try_handle(2, "شو في جديد") is None
    assert await skill(tmp_path).try_handle(1, "كيف الطقس") is None


async def test_missing_log_is_plain_not_crash(tmp_path):
    out = await skill(tmp_path, md=None).try_handle(1, "شو تغير")
    assert "ما لقيت سجل" in out


async def test_bundled_assets_work():
    out = await WhatsNewSkill(lambda c: True).try_handle(1, "شو في جديد")
    assert out and "النسخة" in out and "•" in out
