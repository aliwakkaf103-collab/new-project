"""General "think before answering" layer: for ANY message, a planner decides whether the answer depends on
current or uncertain facts. If so the bot searches the web first and answers from what it read, with sources.

No keyword lists: the decision is made by the model from the message plus the recent conversation, so follow-ups
("بس نزل بعدين كتير") and questions phrased any way get the same treatment.
"""
from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

log = logging.getLogger("research")

PLAN_PROMPT = """أنت مخطّط بحث لمساعد علي الشخصي. تاريخ اليوم: {today}. معلومات النموذج التدريبية قديمة.
قرر هل يحتاج الجواب بحثا بالإنترنت قبل الرد.
needs_search=true إذا الجواب يعتمد على شي ممكن يكون تغيّر أو ما بتعرفه بثقة: أخبار وأحداث، "الأفضل/الأحدث/الأقوى/الجديد"، إصدارات ومنتجات ونماذج ذكاء اصطناعي، أسعار وعملات وأسهم، مناصب وأشخاص حاليين، رياضة ونتائج، طقس، مواعيد وأماكن وساعات عمل، قوانين وشروط، أي رقم أو معلومة محددة بعد 2023، أو لما علي يطلب التأكد أو الدليل.
needs_search=false للدردشة والمشاعر، أسئلة عن علي نفسه (الذاكرة تجاوب)، حساب وترجمة وكتابة وبرمجة ومفاهيم ثابتة، نصائح عامة، متابعة لجواب سابق ما بده معلومة جديدة.
إذا true: اكتب 1 إلى 2 استعلام بحث قصير مكتفي بنفسه (استخدم سياق المحادثة لحل الضمائر)، بالإنكليزية غالبا، وأضف الشهر والسنة إذا الزمن مهم.
إذا شك: needs_search=true أفضل من التخمين من الذاكرة."""

ANSWER_NOTE = """نتائج بحث حديثة (تاريخ اليوم {today}). اعتمد عليها للجواب كأنك أنت اللي عرفتها، بأسلوبك الطبيعي وباللهجة السورية، 
بدون ما تقول "حسب المقتطفات". إذا اختلفت المصادر قول هيك، وإذا ما كفت قل بصراحة شو مو مؤكد. ما تعتمد على حفظك القديم لأي رقم أو ترتيب هون. 
اذكر رقم المصدر [1] [2] قرب المعلومات المهمة.

{ctx}"""


class Plan(BaseModel):
    needs_search: bool = False
    queries: list[str] = Field(default_factory=list)


class Researcher:
    def __init__(self, router, searcher, max_queries: int = 2):
        self.router, self.searcher, self.max_queries = router, searcher, max_queries

    @staticmethod
    def today() -> str:
        return f"{datetime.now(ZoneInfo('Asia/Damascus')):%Y-%m-%d}"

    async def plan(self, text: str, recent: list[dict]) -> Plan:
        tail = "\n".join(f"{'علي' if m['role'] == 'user' else 'المساعد'}: {m['content'][:300]}" for m in recent[-4:])
        msgs = [{"role": "system", "content": PLAN_PROMPT.format(today=self.today())},
                {"role": "user", "content": f"آخر المحادثة:\n{tail or '(بداية)'}\n\nرسالة علي الجديدة:\n{text}"}]
        try:
            p = await self.router.complete_structured(msgs, Plan, kind="fast")
        except Exception as e:  # planner trouble must never block an answer
            log.warning("plan failed: %s", type(e).__name__)
            return Plan()
        p.queries = [q.strip() for q in p.queries if q and q.strip()][: self.max_queries]
        if p.needs_search and not p.queries:
            p.queries = [text[:120]]
        return p

    async def gather(self, queries: list[str]) -> list[tuple[str, str, str]]:
        seen, out = set(), []
        for q in queries:
            try:
                for t, u, b in await self.searcher.gather(q):
                    if u not in seen:
                        seen.add(u)
                        out.append((t, u, b))
            except Exception as e:
                log.warning("search failed: %s", type(e).__name__)
        return out[:6]

    def context(self, srcs) -> str:
        ctx = "\n\n".join(f"[{i}] {t}\n{b[:1800]}" for i, (t, _, b) in enumerate(srcs, 1))
        return ANSWER_NOTE.format(today=self.today(), ctx=ctx)
