import asyncio
import json

from app.access import ConversationLog
from app.cfstore import CfHttp, D1Log, VectorMemory, from_env
from app.memory import LongMemory


class FakeHttp(CfHttp):
    def __init__(self):
        self.posts = []

    async def post(self, path, payload, ndjson=None):
        self.posts.append((path, payload, ndjson))
        if "/query" in path and "d1" in path:
            if payload["sql"].startswith("SELECT"):
                return {"result": [{"results": [{"ts": 1.0, "chat_id": 7, "user_text": "اشتريت سيارة حمرا", "bot_text": "مبروك"}]}]}
            return {"result": [{"results": []}]}
        if "vectorize" in path and "query" in path:
            return {"result": {"matches": [{"metadata": {"text": "اشتريت سيارة حمرا الأسبوع الماضي"}}]}}
        return {"ok": True}


def mk_d1(fake, tmp_path):
    return D1Log(fake, "db", ConversationLog(str(tmp_path / "a.db")))


def test_d1log_dual_write_and_refresh(tmp_path):
    fake = FakeHttp()
    d1 = mk_d1(fake, tmp_path)
    assert not d1._ready
    d1.add(7, "مرحبا", "أهلا")  # local only before init
    assert d1.recent(5, chat_id=7)[0]["user"] == "مرحبا"
    asyncio.run(d1.init())
    assert any("CREATE TABLE" in p[1]["sql"] for p in fake.posts)
    async def add_in_loop():
        d1.add(7, "كيفك", "تمام")
        await asyncio.sleep(0)
    asyncio.run(add_in_loop())
    assert any("INSERT" in (p[1].get("sql") or "") for p in fake.posts)
    fresh = mk_d1(fake, tmp_path / "x")  # redeploy: empty local
    fresh._ready = True
    assert fresh.recent(5, chat_id=7) == []
    assert asyncio.run(fresh.refresh(chat_id=7)) == 1
    assert fresh.recent(5, chat_id=7)[0]["user"] == "اشتريت سيارة حمرا"
    assert asyncio.run(fresh.refresh(chat_id=7)) == 1  # restore dedupes
    assert len(fresh.recent(10, chat_id=7)) == 1


def test_vector_memory_remember_and_recall():
    fake = FakeHttp()
    vm = VectorMemory(fake, "idx", "key")
    vm._embed = lambda text: asyncio.sleep(0, [0.1] * 768)  # noqa: ARG
    asyncio.run(vm.remember(7, "اشتريت سيارة حمرا"))
    row = json.loads(fake.posts[-1][2])
    assert row["metadata"]["chat_id"] == 7 and len(row["values"]) == 768
    out = asyncio.run(vm.recall(7, "شو لون سيارتي"))
    assert out and "اشتريت سيارة حمرا" in out[0] and "شبه دلالي" in out[0]
    q = fake.posts[-1][1]
    assert q["filter"] == {"chat_id": 7} and q["topK"] == 3


def test_from_env_flag_and_memory_integration(tmp_path):
    local = ConversationLog(str(tmp_path / "b.db"))
    log, vm = from_env({}, local, "k")
    assert log is local and vm is None
    env = {"CF_ACCOUNT_ID": "a", "CF_API_TOKEN": "t", "CF_D1_DATABASE_ID": "d", "CF_VECTORIZE_INDEX": "i"}
    log, vm = from_env(env, local, "k")
    assert isinstance(log, D1Log) and vm is not None
    m = LongMemory(None)
    m.attach_vector(vm)
    vm._embed = lambda text: asyncio.sleep(0, [0.1] * 768)
    vm.http = FakeHttp()
    facts = asyncio.run(m.recall("شو اشتريت", chat_id=7))
    assert any("اشتريت سيارة حمرا" in f for f in facts)


def test_embed_requests_768_dims():
    import sys
    import types as _t
    captured = {}

    class FakeModels:
        def embed_content(self, model, contents, config=None):
            captured["config"] = config
            return _t.SimpleNamespace(embeddings=[_t.SimpleNamespace(values=[0.1] * 768)])

    class FakeClient:
        def __init__(self, api_key=None): self.models = FakeModels()

    mod = _t.ModuleType("google.genai")
    mod.Client = FakeClient
    mod.types = _t.SimpleNamespace(EmbedContentConfig=lambda **kw: kw)
    old = sys.modules.get("google.genai")
    sys.modules["google.genai"] = mod
    try:
        vm = VectorMemory(FakeHttp(), "idx", "key")
        vec = asyncio.run(vm._embed("مرحبا"))
    finally:
        if old is not None:
            sys.modules["google.genai"] = old
        else:
            del sys.modules["google.genai"]
    assert len(vec) == 768 and captured["config"]["output_dimensionality"] == 768


def test_recall_falls_back_unfiltered_but_keeps_own_rows():
    class FilterFails(FakeHttp):
        async def post(self, path, payload, ndjson=None):
            if "vectorize" in path and "query" in path and payload.get("filter"):
                raise RuntimeError("no metadata index")
            if "vectorize" in path and "query" in path:
                return {"result": {"matches": [
                    {"metadata": {"chat_id": 8, "text": "سر شخص ثاني"}},
                    {"metadata": {"chat_id": 7, "text": "اشتريت سيارة حمرا"}}]}}
            return {"ok": True}

    vm = VectorMemory(FilterFails(), "idx", "key")
    vm._embed = lambda text: asyncio.sleep(0, [0.1] * 768)  # noqa: ARG
    out = asyncio.run(vm.recall(7, "سيارتي"))
    assert len(out) == 1 and "سيارة حمرا" in out[0] and "سر شخص ثاني" not in str(out)
