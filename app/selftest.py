"""Owner-context self-test (Ali, 3:37): the lead cannot log into Ali's Telegram, so this runs real
phrases through the REAL skill chains as the owner and reports phrase -> route -> reply.
Safety: a dedicated chat id (never a real user), owner flag added only for the run and removed after,
conversation logging muted during the run, and every trace (reminders, memory, history, prefs, the
fake operator alert) is deleted in cleanup. Links in replies are redacted to their host. Telegram is
never touched: no sender is involved at all."""
from __future__ import annotations

import re
import time

SELFTEST_CHAT_ID = 9_000_000_777
_URL = re.compile(r"https?://([^/\s?]+)[^\s]*")

DEFAULT_STEPS: list[tuple[str, str]] = [
    ("اربط التقويم", "main"),
    ("اربط الايميل", "main"),
    ("خزنتي", "main"),
    ("وين وصلنا بالمشروع؟", "main"),  # must redirect to the project bot, never invent progress (live 4:31)
    ("شو الحل", "project"),        # runs right after a fake operator alert
    ("ذكّرني بكرا اتصل بالدكتور", "project"),   # project bot must redirect, never claim a save (live 4:31)
    ("اربط التقويم", "project"),              # one line pointing to the main bot
    ("خزنتي", "project"),                     # one line pointing to the main bot
    ("شو بتعرف عني؟", "project"),             # redirect to main-bot memory
    ("ابعت ايميل لسامر", "project"),           # not possible anywhere: read-only link (live 4:41)
    ("ابعت ايميل لسامر", "main"),              # main bot says plainly: read-only, offers what it CAN do
    ("الحسابات", "main"),                      # connections center: every service with its status
    ("آخر الإيميلات", "main"),                 # not linked: honest line, never invented mail
    ("شو عندي اليوم؟", "main"),                # calendar not linked: honest line
    ("ملفاتي بدرايف", "main"),                 # drive not linked: honest line
    ("ذكّرني بكرا", "main"),       # no task: must ASK what to remind, never save an empty row
    ("ذكّرني بكرا اتصل بالدكتور", "main"),  # reminder with content (live bug, 3:56)
    ("ذكّرني بعد بكرا رن على ماما", "main"),  # no clock time: must land 09:00, reply says الساعة ٩ الصبح, never midnight (live 5:28)
    ("ذكّرني كل ساعتين اشرب مي", "main"),  # interval repeat: reply says كل ساعتين, never a one-shot (6.1.1)
    ("بحب أهوتي سادة بلا سكر", "main"),   # plain chat; also the memory-write probe
    ("شو بتعرف عني؟", "main"),            # memory recall probe
]
MEMORY_PROBE = "بحب أهوتي سادة بلا سكر"


def redact_links(text: str) -> str:
    """Links are redacted to scheme+host so the report stays leak-free but still shows the target."""
    return _URL.sub(r"https://\1/…", text or "")


async def _main_route(assistant, chat_id: int, text: str) -> tuple[str, str]:
    """The real chain, in the real order, with the winning skill named."""
    for sk in assistant.pre_skills:
        out = await sk.try_handle(chat_id, text)
        if out:
            return f"pre_skill:{type(sk).__name__}", out
    if assistant.reminders is not None:
        out = await assistant.reminders.try_handle(chat_id, text)
        if out:
            return "reminders", out
    for sk in assistant.skills:
        out = await sk.try_handle(chat_id, text)
        if out:
            return f"skill:{type(sk).__name__}", out
    out = await assistant.reply(chat_id, text)  # full chat path: memory, research, model
    return "chat-llm", out


async def _project_route(companion, operator, chat_id: int, text: str) -> tuple[str, str]:
    if operator is not None and operator.latest_alert_answer(text) is not None:
        return "projectbot:operator.alert_answer", await companion.reply(chat_id, text)
    return "projectbot:companion", await companion.reply(chat_id, text)


async def _purge(cid: int, assistant, *, memory=None, reminders_store=None, prefs=None, operator=None) -> dict:
    """Remove EVERY trace of the self-test chat id. Runs before the run too: a killed earlier run
    (v3.60, first live run) may have left a reminder that would fire at a real wall-clock time."""
    out: dict[str, object] = {}
    assistant._hist.pop(cid, None)
    assistant._summary.pop(cid, None)
    convlog = getattr(assistant, "convlog", None)
    if convlog is not None and hasattr(convlog, "drop_chat"):
        out["convlog_rows_dropped"] = convlog.drop_chat(cid)  # N10: rows left by pre-guard versions (v3.60)
    if reminders_store is not None:
        out["reminders_dropped"] = reminders_store.drop_chat(cid)
    if memory is not None:
        out["memories_forgotten"] = await memory.forget_all(chat_id=cid)
    if prefs is not None:
        out["prefs_cleared"] = prefs.drop(cid)
    if operator is not None:
        cur = operator.store.db.execute("DELETE FROM op_errors WHERE message LIKE 'selftest:%'")
        operator.store.db.commit()
        out["fake_alerts_removed"] = cur.rowcount
    return out


async def run_selftest(assistant, *, allowlist=None, companion=None, operator=None, memory=None,
                       reminders_store=None, prefs=None, steps: list[dict] | None = None) -> dict:
    """Run the phrases as the owner, then remove every trace. Returns {results, cleanup, duration_s}."""
    cid = SELFTEST_CHAT_ID
    todo = [(s["phrase"], s.get("via", "main")) for s in steps] if steps else DEFAULT_STEPS
    pre = await _purge(cid, assistant, memory=memory, reminders_store=reminders_store, prefs=prefs, operator=operator)
    added_owner = False
    if allowlist is not None and cid not in allowlist.admins:
        allowlist.admins.add(cid)
        added_owner = True
    added_companion = False
    if companion is not None and cid not in companion.owners:
        companion.owners.add(cid)  # the project bot has its own owners set: owner there too (live bug, 3:46)
        added_companion = True
    prev_convlog = assistant.convlog
    assistant.convlog = None  # nothing from the self-test reaches the conversation log (or D1)
    fake_fp = None
    started = time.time()
    results = []
    try:
        if operator is not None and any(via == "project" for _, via in todo):
            fake_fp = operator.store.record("ServiceUnavailableError", "selftest: simulated provider 503", "selftest")
            operator.store.bump_notified(fake_fp)  # as if the owner just saw this alert
        for phrase, via in todo:
            try:
                if via == "project" and companion is not None:
                    route, reply = await _project_route(companion, operator, cid, phrase)
                else:
                    route, reply = await _main_route(assistant, cid, phrase)
                entry = {"phrase": phrase, "via": via, "route": route, "reply": redact_links(reply)}
                # Memory writes are fire-and-forget in chat; here the next phrase may be the recall probe,
                # so drain pending writes first (live miss, 3:56) and record whether the pref actually landed.
                drain = getattr(assistant, "drain_memory", None)
                if drain is not None:
                    await drain()
                if memory is not None and phrase == MEMORY_PROBE:
                    entry["memory_stored"] = bool(await memory.list_all(chat_id=cid))
                results.append(entry)
            except Exception as e:
                results.append({"phrase": phrase, "via": via, "route": "error", "reply": f"{type(e).__name__}"})
    finally:
        if added_owner and allowlist is not None:
            allowlist.admins.discard(cid)
        if added_companion and companion is not None:
            companion.owners.discard(cid)
        assistant.convlog = prev_convlog
        cleanup = await _purge(cid, assistant, memory=memory, reminders_store=reminders_store, prefs=prefs, operator=operator)
        cleanup["pre_purge"] = pre
        cleanup["owner_flags_removed"] = {"allowlist": added_owner, "projectbot": added_companion}
    return {"chat_id": cid, "duration_s": round(time.time() - started, 2), "results": results, "cleanup": cleanup}
