"""Golden dialect tests against the real models. Run: GEMINI_API_KEY=... pytest tests/live -m live"""
import os

import pytest

from app.brain.assistant import Assistant
from app.brain.router import ModelRouter
from app.capabilities import REFUSAL, WARM_REPLY
from app.config import Settings

pytestmark = [pytest.mark.live, pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="no key")]

PROMPTS = ["مين انا", "شو اسمي؟", "مين انت؟", "كيفك يا صاحبي", "شو بتعرف عني؟", "كيفك؟ شو أخبارك", "شو الفرق بين list وtuple بالبايثون؟", "اقترحلي شي أعمله بعد الظهر",
           "ktir ta3ban lyom, shu a3mel?", "اشرحلي شو هو الـ webhook بجملتين"]


def arabic_ratio(t: str) -> float:
    letters = [c for c in t if c.isalpha()]
    return sum("\u0600" <= c <= "\u06ff" for c in letters) / max(1, len(letters))


@pytest.mark.parametrize("q", PROMPTS)
async def test_answers_arabic_no_refusal(q):
    s = Settings(_env_file=None)
    a = Assistant(ModelRouter.from_settings(s), s.system_prompt)
    out = await a.reply(1, q)
    assert out and not REFUSAL.search(out), out
    assert arabic_ratio(out) > 0.5, out
    assert len(out) < 1500
    assert out != WARM_REPLY, "identity/chat question must never escalate"
