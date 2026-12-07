"""Memory answers: "what do you know about me" is a wise natural summary, not a raw dump.
Everything is still stored; only exact duplicates are removed and dates repeated inside the text are stripped for display.
"""
from __future__ import annotations

import re

SUMMARY_RULES = """هاي كل المعلومات المخزنة عن علي (كل سطر معلومة، وبين قوسين تاريخ تسجيلها). 
اكتب منها جوابا ذكيا وطبيعيا باللهجة السورية على سؤاله "شو بتعرف عني؟"، كأنك صاحبه عم تحكي معه ("بعرف إنك..."). 
رتّبها بالأهمية: مين هو وشو بيحب وشو مشاريعه أولا، وبعدين الأحداث الأخيرة (اذكر اليوم أو التاريخ فقط إذا بيفيد). 
جمّع المتشابه بجملة وحدة، ولا تكرر، ولا تستخدم ترقيما ولا قائمة طويلة، ولا تكتب نفس التاريخ مرتين. 
لا تضيف شي غير موجود، وإذا في معلومات قليلة قول هيك ببساطة. اختم بجملة قصيرة إنه بيقدر يطلب «اعرض ذاكرتك كاملة» أو «انسى ...»."""

_DATE = re.compile(r"\s*\(?\b\d{1,4}[-/]\d{1,2}[-/]\d{1,4}\b\)?")


def strip_dates(text: str) -> str:
    return _DATE.sub("", text).strip(" ،.-")


def norm(t: str) -> str:
    from app.conversation import normalize_ar
    return re.sub(r"[\W_]+", " ", normalize_ar(t)).strip().lower()


def make_summarizer(router, profiles=None):
    async def summarize(items: list[str], chat_id: int | None = None) -> str:
        rules = SUMMARY_RULES if profiles is None or chat_id is None else profiles.localize(chat_id, SUMMARY_RULES)
        msgs = [{"role": "system", "content": rules}, {"role": "user", "content": "\n".join(f"- {i}" for i in items)}]
        res = await router.complete(msgs, kind="deep")
        return res.text.strip()
    summarize.per_user = True
    return summarize
