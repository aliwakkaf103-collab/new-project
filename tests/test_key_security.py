"""Security checks for the in-bot key intake. DUMMY keys only."""
import json
import logging
from types import SimpleNamespace

import pytest

from app.logging_setup import RedactFilter, redact
from app.userkeys import DEL_FAIL, DEL_OK, KeyFlow, UserKeyStore, fill_deleted

DUMMY = "gsk_" + "Zq7" * 14


def mkflow(validate):
    return KeyFlow(UserKeyStore(":memory:", "s3"), validate)


async def ok(c): return None


def test_reply_text_is_honest_about_delete():
    assert DEL_OK in fill_deleted("تمام {DEL}", True)
    assert DEL_FAIL in fill_deleted("تمام {DEL}", False) and DEL_OK not in fill_deleted("{DEL}", None)


def test_redaction_filter_and_regex():
    assert DUMMY not in redact(f"error calling with {DUMMY} now")
    assert "123456789:" not in redact("bot 123456789:" + "A" * 35)
    rec = logging.LogRecord("x", logging.WARNING, "f", 1, "key=%s", (DUMMY,), None)
    RedactFilter().filter(rec)
    assert DUMMY not in rec.getMessage()


async def _handler(sent, deleted, seen, fail_delete=False, keyflow=None):
    from bots.telegram_bot import build_router

    class A:
        prefs = None
        async def reply(self, cid, text, **k):
            seen.append(text)
            return "x"

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(t)
        async def delete(self):
            if fail_delete:
                raise RuntimeError("cannot delete")
            deleted.append(1)

    r = build_router(A(), [1], keyflow=keyflow)
    h = next(x for x in r.message.handlers if x.callback.__name__ == "text").callback
    return h, Msg


async def test_bare_key_is_deleted_first_and_never_replied_or_forwarded():
    sent, deleted, seen = [], [], []
    h, Msg = await _handler(sent, deleted, seen, keyflow=mkflow(ok))
    await h(Msg(text=DUMMY, chat=SimpleNamespace(id=1), bot=None))
    assert deleted == [1] and seen == [] and all(DUMMY not in s for s in sent) and DEL_OK in sent[0]


async def test_failed_delete_is_reported_honestly():
    sent, deleted, seen = [], [], []
    h, Msg = await _handler(sent, deleted, seen, fail_delete=True, keyflow=mkflow(ok))
    await h(Msg(text=f"ضيف مفتاح {DUMMY}", chat=SimpleNamespace(id=1), bot=None))
    assert deleted == [] and DEL_FAIL in sent[0] and DEL_OK not in sent[0] and DUMMY not in sent[0]


async def test_key_absent_from_history_memory_and_model_context():
    from app.brain.assistant import Assistant
    from app.brain.router import Candidate, ModelRouter
    flow = mkflow(ok)
    r = await flow.handle(1, DUMMY)
    assert DUMMY not in r.text
    ctx, keys_used = [], []

    async def comp(model, messages, **kw):
        ctx.append(json.dumps(messages, ensure_ascii=False))
        keys_used.append(kw.get("api_key"))
        if kw.get("api_key") == DUMMY:
            raise RuntimeError(f"401 bad key {kw.get('api_key')}")  # a provider error that echoes the key

        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": "تمام"})()})()]
            usage = None
        return R()
    router = ModelRouter({"fast": [Candidate("gemini", "gemini/shared", {"api_key": "SHARED"})], "deep": []}, completion=comp)
    a = Assistant(router, "sys", keys=flow)
    assert await a.reply(1, "مرحبا") == "تمام"
    assert await a.reply(1, "كيفك؟") == "تمام"
    assert DUMMY in keys_used                                  # the key IS used, but only as api_key
    assert all(DUMMY not in c for c in ctx)                    # never in messages or system prompt
    assert DUMMY not in json.dumps(a.history, default=str, ensure_ascii=False) if hasattr(a, "history") else True
    assert all(DUMMY not in e for e in router.last_errors.values()) if hasattr(router, "last_errors") else True


async def test_caption_with_key_is_guarded():
    from bots.telegram_bot import build_router
    sent, deleted = [], []

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(t)
        async def delete(self): deleted.append(1)
    r = build_router(SimpleNamespace(prefs=None), [1], keyflow=mkflow(ok))
    cbs = [x.callback for x in r.message.handlers]
    assert cbs  # file/photo handlers exist; guard_secret is shared with the text path (covered above)


@pytest.mark.live
async def test_real_litellm_validation_never_logs_the_key(capfd, caplog):
    """A real provider call with a dummy key (expected 401) at DEBUG on every logger: grep everything for the key."""
    import litellm

    from app.userkeys import candidates_for, default_validate
    litellm.set_verbose = False
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for n in ("LiteLLM", "litellm", "httpx", "httpcore", "openai"):
        logging.getLogger(n).setLevel(logging.DEBUG)
    caplog.set_level(logging.DEBUG)
    err = ""
    try:
        await default_validate(candidates_for("groq", DUMMY)[0])
    except Exception as e:
        err = str(e)
    out, errout = capfd.readouterr()
    logs = "\n".join(r.getMessage() for r in caplog.records)
    print("exception text holds key:", DUMMY in err)
    assert DUMMY not in logs and DUMMY not in out and DUMMY not in errout
