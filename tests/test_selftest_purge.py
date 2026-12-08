"""N10: self-test cleanup covers the conversation log (local + D1 mirror) and D1 refresh never
resurrects the self-test chat."""
import asyncio

from app.access import ConversationLog
from app.cfstore import D1Log
from app.selftest import SELFTEST_CHAT_ID, _purge


class FakeAssistant:
    def __init__(self, convlog):
        self._hist = {SELFTEST_CHAT_ID: [{"role": "user", "content": "x"}]}
        self._summary = {SELFTEST_CHAT_ID: "s"}
        self.convlog = convlog


def run(coro):
    return asyncio.run(coro)


def test_conversation_log_drop_chat():
    import os
    import tempfile
    path = os.path.join(tempfile.mkdtemp(), "c.db")
    log = ConversationLog(path)
    log.add(SELFTEST_CHAT_ID, "selftest phrase", "reply")
    log.add(1234, "real user", "real reply")
    assert log.recent(10, chat_id=SELFTEST_CHAT_ID)
    dropped = log.drop_chat(SELFTEST_CHAT_ID)
    assert dropped == 1
    assert not log.recent(10, chat_id=SELFTEST_CHAT_ID)
    assert log.recent(10, chat_id=1234)


def test_purge_cleans_convlog():
    import os
    import tempfile
    path = os.path.join(tempfile.mkdtemp(), "c.db")
    log = ConversationLog(path)
    log.add(SELFTEST_CHAT_ID, "old v3.60 leftover", "reply")
    out = run(_purge(SELFTEST_CHAT_ID, FakeAssistant(log)))
    assert out["convlog_rows_dropped"] == 1
    assert not log.recent(10, chat_id=SELFTEST_CHAT_ID)


def test_d1_refresh_skips_selftest_chat():
    import os
    import tempfile
    path = os.path.join(tempfile.mkdtemp(), "c.db")
    local = ConversationLog(path)
    d1 = D1Log(http=None, db_id="x", local=local)
    d1._ready = True

    async def fake_exec(sql, params):
        return [{"ts": 1.0, "chat_id": SELFTEST_CHAT_ID, "user_text": "fake", "bot_text": "fake"},
                {"ts": 2.0, "chat_id": 42, "user_text": "real", "bot_text": "real"}]
    d1._exec = fake_exec
    restored = run(d1.refresh())
    assert restored == 1
    rows = local.recent(10)
    assert all(r["chat_id"] != SELFTEST_CHAT_ID for r in rows)
    assert any(r["chat_id"] == 42 for r in rows)
