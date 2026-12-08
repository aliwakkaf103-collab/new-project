"""N7: «هات غيرو» regenerates the previous output with an explicit different-version directive."""
import asyncio

from app.regen import RegenSkill


def run(coro):
    return asyncio.run(coro)


def make(hist):
    sk = RegenSkill()
    sk.history = lambda cid: list(hist)
    calls = []

    async def rerun(cid, text):
        calls.append(text)
        return "نسخة جديدة"
    sk.set_rerun(rerun)
    return sk, calls


def test_hat_ghyro_regenerates_last_request():
    sk, calls = make(["اكتبلي نكتة", "هات غيرو"])
    out = run(sk.try_handle(1, "هات غيرو"))
    assert out == "نسخة جديدة"
    assert calls and calls[0].startswith("اكتبلي نكتة")
    assert "مختلفة كليا" in calls[0]


def test_regen_variants():
    for phrase in ("غيرو", "هات غيرها", "شي تاني", "بدلو", "عطني واحد تاني"):
        sk, calls = make(["اقترحلي اسم لقناة"])
        assert run(sk.try_handle(1, phrase)) == "نسخة جديدة", phrase
        assert calls, phrase


def test_no_history_passes():
    sk, calls = make([])
    assert run(sk.try_handle(1, "هات غيرو")) is None
    assert not calls


def test_normal_message_passes():
    sk, calls = make(["شو أسعار الذهب"])
    assert run(sk.try_handle(1, "شو أخبار السوق اليوم")) is None
    assert run(sk.try_handle(1, "بدي بدل كلمة السر تبعي لأنو نسيتها")) is None
    assert not calls
