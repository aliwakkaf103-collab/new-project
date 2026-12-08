"""Long tasks (3.2.4 long-task intent + 6.1.2 durable queue): when Ali delegates something that will take
a while («اشتغل عليها وخبرني لما تخلص»), the bot answers at once («اشتغلت عليها») and runs the job in the
background through the Team machinery, then notifies only when it finishes. Per chat: at most 2 running,
«شو المهام» lists them, «وقف المهمة 1» cancels, «أعد المهمة 1» re-runs a finished/stopped one. The registry
is a SQLite table (6.1.2): a redeploy no longer forgets tasks — a task that was running at shutdown is
marked interrupted and «أعد المهمة N» restarts it, and a task that finished without its notification being
sent gets notified on boot. Honest limit: an interrupted task restarts from zero (no mid-job checkpoint)."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Awaitable, Callable

from app.migrate import durable_connect, migrate, sql_step

log = logging.getLogger("longtask")

LIST_RE = re.compile(r"^(?:شو|وين|اعرض)\s+(?:المهام|المهام الشغالة|المهام الطويلة|شغلك)\s*[؟?]*$", re.I)
CANCEL_RE = re.compile(r"^(?:وقف|الغي|ألغِ|امسح)\s+(?:المهمة|الشغلة)\s*(\d+)?\s*[.!؟?]*$", re.I)
RETRY_RE = re.compile(r"^(?:أعد|اعد|رجع|رجّع|شغل|شغّل)\s+(?:المهمة|الشغلة)?\s*(\d+)(?:\s+من\s+جديد)?\s*[.!؟?]*$", re.I)
MAX_RUNNING, MAX_KEPT = 2, 10
STATE_AR = {"running": "شغالة", "done": "خلصت", "failed": "وقفت بمشكلة", "stopped": "موقوفة", "interrupted": "انقطعت بإعادة النشر"}


class LongTaskRunner:
    def __init__(self, team, db_path=":memory:", send: Callable[[int, str], Awaitable[None]] | None = None, clock=time.time):
        self.team, self.send, self._clock = team, send, clock
        self.db = durable_connect(db_path)
        migrate(self.db, "longtasks", [(1, sql_step("""
        CREATE TABLE IF NOT EXISTS longtasks(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER,
            request TEXT, status TEXT, result TEXT DEFAULT '', started REAL, finished REAL, notified INTEGER DEFAULT 0);"""))])
        self._live: dict[int, asyncio.Task] = {}  # row id -> asyncio task

    def _rows(self, chat_id: int) -> list[tuple]:
        return self.db.execute("SELECT id, request, status, result FROM longtasks WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                               (chat_id, MAX_KEPT)).fetchall()[::-1]

    def _set(self, row_id: int, status: str, result: str = "") -> None:
        with self.db:
            self.db.execute("UPDATE longtasks SET status=?, result=?, finished=? WHERE id=?",
                            (status, result, self._clock(), row_id))

    def running(self, chat_id: int) -> list[tuple]:
        return [r for r in self._rows(chat_id) if r[2] == "running"]

    def start(self, chat_id: int, request: str) -> str:
        if len(self.running(chat_id)) >= MAX_RUNNING:
            return f"عندك {MAX_RUNNING} مهام شغالة هلق. لما تخلص وحدة بشتغل التالية — «شو المهام» بيعرضلك ياهن."
        with self.db:
            cur = self.db.execute("INSERT INTO longtasks(chat_id, request, status, started) VALUES(?,?,?,?)",
                                  (chat_id, request[:300], "running", self._clock()))
        self._live[cur.lastrowid] = asyncio.create_task(self._run(chat_id, cur.lastrowid, request[:300]))
        return "تمام، اشتغلت عليها بالخلفية وبخبرك أول ما تخلص. «شو المهام» بتعرضلك الشغال، و«وقف المهمة 1» بتلغيها."

    async def _run(self, chat_id: int, row_id: int, request: str) -> None:
        status, result = "done", ""
        try:
            out = await self.team.try_handle(chat_id, "فريق: " + request)
            result = out or "الفريق ما رجع نتيجة هالمرة."
        except asyncio.CancelledError:
            status, result = "stopped", ""
            self._set(row_id, status, result)
            raise
        except Exception as e:
            log.warning("long task failed: %s", type(e).__name__)
            status, result = "failed", "المهمة وقفت بمشكلة تقنية قبل ما تكمل. جرب تعيدها بصياغة أضيق («أعد المهمة» بترجعها)، أو اسألني عن الموضوع عادي."
        self._set(row_id, status, result)
        if self.send is not None and result:
            try:
                await self.send(chat_id, f"خلصت المهمة: {request[:80]}\n\n{result}")
                with self.db:
                    self.db.execute("UPDATE longtasks SET notified=1 WHERE id=?", (row_id,))
            except Exception as e:
                log.warning("long task notify failed: %s", type(e).__name__)

    def resume(self) -> list[int]:
        """Boot recovery (6.1.2): running rows from a previous boot are stale -> interrupted; finished rows
        whose notification never went out get sent by the caller via drain_notifications. Returns nothing."""
        with self.db:
            self.db.execute("UPDATE longtasks SET status='interrupted' WHERE status='running'")
        return []

    async def drain_notifications(self) -> int:
        rows = self.db.execute("SELECT id, chat_id, request, result FROM longtasks WHERE status IN('done','failed') AND notified=0 AND result<>''").fetchall()
        sent = 0
        if self.send is None:
            return 0
        for rid, cid, req, res in rows:
            try:
                await self.send(cid, f"خلصت المهمة: {req[:80]}\n\n{res}")
                with self.db:
                    self.db.execute("UPDATE longtasks SET notified=1 WHERE id=?", (rid,))
                sent += 1
            except Exception as e:
                log.warning("long task boot notify failed: %s", type(e).__name__)
        return sent

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if LIST_RE.match(t):
            mine = self._rows(chat_id)
            if not mine:
                return "ما في مهام شغالة ولا مؤخرة. اطلب شغلة كبيرة وقلي «خبرني لما تخلص» وبشتغل عليها بالخلفية."
            lines = [f"{i}. ({STATE_AR.get(st, st)}) {req[:70]}" for i, (_id, req, st, _r) in enumerate(mine, 1)]
            return "مهامك:\n" + "\n".join(lines)
        m = CANCEL_RE.match(t)
        if m:
            running = self.running(chat_id)
            if not running:
                return "ما في مهمة شغالة لأوقفها."
            idx = int(m.group(1) or 1)
            if not 1 <= idx <= len(running):
                return f"في {len(running)} مهمة شغالة بس. اختار رقم منها."
            row_id, req = running[idx - 1][0], running[idx - 1][1]
            task = self._live.get(row_id)
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            self._set(row_id, "stopped")
            return f"وقفت المهمة: {req[:70]}"
        m = RETRY_RE.match(t)
        if m:
            mine = self._rows(chat_id)
            idx = int(m.group(1))
            if not 1 <= idx <= len(mine):
                return "ما في مهمة بهالرقم. «شو المهام» بتعرضلك ياهن بأرقامن."
            row_id, req, st, _r = mine[idx - 1]
            if st == "running":
                return "هاي المهمة شغالة هلق. «وقف المهمة» بتلغيها إذا بدك."
            return self.start(chat_id, req)
        return None
