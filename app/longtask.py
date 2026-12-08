"""Long tasks (3.2.4 long-task intent, groundwork for 6.1.2): when Ali delegates something that will take
a while («اشتغل عليها وخبرني لما تخلص»), the bot answers at once («اشتغلت عليها») and runs the job in the
background through the Team machinery, then sends the result when it finishes. Per chat: at most 2 tasks
running, «شو المهام» lists them, «وقف المهمة 1» cancels. Honest limit: the registry is in memory, so a
restart loses running tasks (the changelog says so); durable queuing is 6.1.2."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import defaultdict
from typing import Awaitable, Callable

log = logging.getLogger("longtask")

LIST_RE = re.compile(r"^(?:شو|وين|اعرض)\s+(?:المهام|المهام الشغالة|المهام الطويلة|شغلك)\s*[؟?]*$", re.I)
CANCEL_RE = re.compile(r"^(?:وقف|الغي|ألغِ|امسح)\s+(?:المهمة|الشغلة)\s*(\d+)?\s*[.!؟?]*$", re.I)
MAX_RUNNING, MAX_KEPT = 2, 10


class LongTaskRunner:
    def __init__(self, team, send: Callable[[int, str], Awaitable[None]] | None = None, clock=time.time):
        self.team, self.send, self._clock = team, send, clock
        self._tasks: dict[int, list[dict]] = defaultdict(list)  # chat -> [{request, task, started, done, result}]

    def _prune(self, chat_id: int) -> None:
        self._tasks[chat_id] = self._tasks[chat_id][-MAX_KEPT:]

    def running(self, chat_id: int) -> list[dict]:
        return [t for t in self._tasks[chat_id] if not t["done"]]

    def start(self, chat_id: int, request: str) -> str:
        if len(self.running(chat_id)) >= MAX_RUNNING:
            return f"عندك {MAX_RUNNING} مهام شغالة هلق. لما تخلص وحدة بشتغل التالية — «شو المهام» بيعرضلك ياهن."
        entry = {"request": request[:300], "task": None, "started": self._clock(), "done": False, "result": ""}
        self._tasks[chat_id].append(entry)
        self._prune(chat_id)
        entry["task"] = asyncio.create_task(self._run(chat_id, entry))
        return "تمام، اشتغلت عليها بالخلفية وبخبرك أول ما تخلص. «شو المهام» بتعرضلك الشغال، و«وقف المهمة 1» بتلغيها."

    async def _run(self, chat_id: int, entry: dict) -> None:
        try:
            out = await self.team.try_handle(chat_id, "فريق: " + entry["request"])
            entry["result"] = out or "الفريق ما رجع نتيجة هالمرة."
        except asyncio.CancelledError:
            entry["result"] = "موقوفة"
            raise
        except Exception as e:
            log.warning("long task failed: %s", type(e).__name__)
            entry["result"] = "المهمة وقفت بمشكلة تقنية قبل ما تكمل. جرب تعيدها بصياغة أضيق، أو اسألني عن الموضوع عادي."
        finally:
            entry["done"] = True
        if self.send is not None and entry["result"] != "موقوفة":
            try:
                await self.send(chat_id, f"خلصت المهمة: {entry['request'][:80]}\n\n{entry['result']}")
            except Exception as e:
                log.warning("long task notify failed: %s", type(e).__name__)

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if LIST_RE.match(t):
            mine = self._tasks.get(chat_id) or []
            if not mine:
                return "ما في مهام شغالة ولا مؤخرة. اطلب شغلة كبيرة وقلي «خبرني لما تخلص» وبشتغل عليها بالخلفية."
            lines = []
            for i, e in enumerate(mine, 1):
                state = "شغالة" if not e["done"] else ("موقوفة" if e["result"] == "موقوفة" else "خلصت")
                lines.append(f"{i}. ({state}) {e['request'][:70]}")
            return "مهامك:\n" + "\n".join(lines)
        m = CANCEL_RE.match(t)
        if m:
            running = self.running(chat_id)
            if not running:
                return "ما في مهمة شغالة لأوقفها."
            idx = int(m.group(1) or 1)
            if not 1 <= idx <= len(running):
                return f"في {len(running)} مهمة شغالة بس. اختار رقم منها."
            victim = running[idx - 1]
            victim["task"].cancel()
            try:
                await victim["task"]
            except asyncio.CancelledError:
                pass
            victim["done"], victim["result"] = True, "موقوفة"
            return f"وقفت المهمة: {victim['request'][:70]}"
        return None
