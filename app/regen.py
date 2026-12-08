"""N7 (reviewer #2): «هات غيرو» regenerates the PREVIOUS output, it is never a new query.
Live failure: «هات غيرو» after an output was treated as an unrelated message and drifted.
The skill finds the last real user request in history and re-runs it with an explicit
"different version" directive. Runs before the model; history is injected like IntentRouter's."""
from __future__ import annotations

import re

from app.conversation import normalize_ar

_REGEN = re.compile(
    r"^(?:هات|جيب|جيبلي|عطني|اعطني|طلعلي|طالعلي|كتبلي)?\s*"
    r"(?:غيرو|غيره|غيرها|غيرون|تاني|ثاني|تانيه|غير هاد|غير هيك|شي تاني|شي غيرو|واحد تاني|نكتة غيرها|بدلو|بدلها|عيدها بشكل تاني)"
    r"\s*[!.؟?]*$")


class RegenSkill:
    def __init__(self):
        self._rerun = None        # async (chat_id, text) -> reply; set by main after Assistant exists
        self.history = lambda cid: []  # user texts, oldest first; set by main (same accessor as IntentRouter)

    def set_rerun(self, rerun) -> None:
        self._rerun = rerun

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = normalize_ar(text.strip())
        if not _REGEN.match(t) or len(t.split()) > 5:
            return None
        if self._rerun is None:
            return None
        prev = next((m for m in reversed(self.history(chat_id)) if m and not _REGEN.match(normalize_ar(m.strip()))), None)
        if prev is None:
            return None
        return await self._rerun(chat_id, prev + "\n(هالمرة نسخة مختلفة كليا عن جوابك السابق — مو تعديل عليه ولا إعادة صياغة لنفس الفكرة.)")
