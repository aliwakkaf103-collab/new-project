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
    ("شو الحل", "project"),        # runs right after a fake operator alert
    ("ذكّرني بكرا", "main"),
    ("بحب أهوتي سادة بلا سكر", "main"),   # plain chat; also the memory-write probe
    ("شو بتعرف عني؟", "main"),            # memory recall probe
]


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


async def run_selftest(assistant, *, allowlist=None, companion=None, operator=None, memory=None,
                       reminders_store=None, prefs=None, steps: list[dict] | None = None) -> dict:
    """Run the phrases as the owner, then remove every trace. Returns {results, cleanup, duration_s}."""
    cid = SELFTEST_CHAT_ID
    todo = [(s["phrase"], s.get("via", "main")) for s in steps] if steps else DEFAULT_STEPS
    added_owner = False
    if allowlist is not None and cid not in allowlist.admins:
        allowlist.admins.add(cid)
        added_owner = True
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
                results.append({"phrase": phrase, "via": via, "route": route, "reply": redact_links(reply)})
            except Exception as e:
                results.append({"phrase": phrase, "via": via, "route": "error", "reply": f"{type(e).__name__}"})
    finally:
        cleanup: dict[str, object] = {}
        if added_owner and allowlist is not None:
            allowlist.admins.discard(cid)
        assistant.convlog = prev_convlog
        assistant._hist.pop(cid, None)
        assistant._summary.pop(cid, None)
        if reminders_store is not None:
            cleanup["reminders_dropped"] = reminders_store.drop_chat(cid)
        if memory is not None:
            cleanup["memories_forgotten"] = await memory.forget_all(chat_id=cid)
        if prefs is not None:
            cleanup["prefs_cleared"] = prefs.drop(cid)
        if fake_fp is not None and operator is not None:
            operator.store.db.execute("DELETE FROM op_errors WHERE fp=?", (fake_fp,))
            operator.store.db.commit()
            cleanup["fake_alert_removed"] = True
        cleanup["owner_flag_removed"] = added_owner
    return {"chat_id": cid, "duration_s": round(time.time() - started, 2), "results": results, "cleanup": cleanup}
