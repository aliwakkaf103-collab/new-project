from types import SimpleNamespace as NS

import pytest

from app.brain.assistant import Assistant
from app.persona import PERSONA
from app.profiles import Profiles
from app.toolreg import CURRENT_CHAT, Tool, ToolChoice, ToolRegistry, build_tools
from tests.test_extras import R

OWNER, FRIEND = 1, 2


class CR(R):
    def __init__(self, text="NEED", choice=None):
        super().__init__(text)
        self.choice = choice

    async def complete_structured(self, msgs, model, kind="fast", **k):
        self.last_prompt = msgs[0]["content"]
        return self.choice


def reg():
    seen = []

    async def echo(cid, req):
        seen.append((cid, req))
        return f"echo:{cid}:{req}"

    async def secret(cid, req):
        seen.append(("secret", cid))
        return "owner stuff"

    async def none(cid, req):
        return None

    async def boom(cid, req):
        raise RuntimeError("x")

    r = ToolRegistry(is_owner=lambda c: c == OWNER)
    for t in (Tool("echo", "echoes", echo), Tool("secret", "owner only", secret, owner_only=True), Tool("empty", "x", none), Tool("boom", "x", boom)):
        r.register(t)
    return r, seen


async def test_call_runs_through_fastmcp_as_the_given_user_only():
    r, seen = reg()
    tools = {t.name for t in await _list(r)}
    assert tools == {"echo", "secret", "empty", "boom"}
    assert await r.call(FRIEND, "echo", "مرحبا") == f"echo:{FRIEND}:مرحبا"
    assert await r.call(OWNER, "echo", "x") == f"echo:{OWNER}:x"
    assert CURRENT_CHAT.get() == 0  # context restored


async def _list(r):
    from fastmcp import Client
    async with Client(r.mcp) as c:
        return await c.list_tools()


async def test_owner_only_hidden_and_refused_for_friends():
    r, seen = reg()
    assert "secret" not in {t.name for t in r.allowed(FRIEND)} and "secret" in {t.name for t in r.allowed(OWNER)}
    assert await r.call(FRIEND, "secret", "x") is None and ("secret", FRIEND) not in seen
    assert await r.call(OWNER, "secret", "x") == "owner stuff"
    c = CR(choice=ToolChoice(tool="secret", request="x"))
    assert await r.try_tool(c, FRIEND, "x") is None  # model picking a hidden tool is ignored
    assert "secret" not in c.last_prompt


async def test_failures_unknown_and_empty_results_return_none():
    r, _ = reg()
    assert await r.call(OWNER, "boom", "x") is None and await r.call(OWNER, "empty", "x") is None and await r.call(OWNER, "nope", "x") is None
    assert await r.try_tool(CR(choice=ToolChoice(tool="none")), OWNER, "x") is None
    assert await r.try_tool(CR(choice=None), OWNER, "x") is None
    with pytest.raises(ValueError):
        r.register(Tool("echo", "dup", lambda c, q: None))


async def test_chat_id_cannot_be_supplied_by_the_model():
    r, seen = reg()
    from fastmcp import Client
    async with Client(r.mcp) as c:
        t = next(t for t in await c.list_tools() if t.name == "echo")
        assert list(t.input_schema["properties"]) == ["request"]


async def test_assistant_uses_a_tool_instead_of_escalating_and_still_escalates_when_none_fits():
    r, seen = reg()
    esc = []

    class E:
        async def gap(self, cid, text, need):
            esc.append(cid)
            return "new", "cr-x"

    router = CR("[[NEED_CAPABILITY: do it]]", ToolChoice(tool="echo", request="سجل شي"))
    p = Profiles(":memory:", {OWNER})
    a = Assistant(router, PERSONA, escalator=E(), tools=r, profiles=p)
    out = await a.reply(FRIEND, "سجل لي ملاحظة بكرا")
    assert out == f"echo:{FRIEND}:سجل شي" and esc == []
    router.choice = ToolChoice(tool="none")
    await a.reply(FRIEND, "سجل لي ملاحظة بكرا")
    assert esc == [FRIEND]


async def test_build_tools_wires_real_skills_per_user():
    class Rem:
        async def try_handle(self, cid, t):
            return f"rem:{cid}"

    class Notes:
        def __init__(self):
            self.d = {}

        def add(self, cid, t):
            self.d.setdefault(cid, []).append(t)
            return len(self.d[cid])

        def list(self, cid):
            return list(enumerate(self.d.get(cid, []), 1))

    class WL:
        async def try_handle(self, cid, t):
            return "wl"

    n = Notes()
    p = Profiles(":memory:", {OWNER})
    stub = NS(try_handle=Rem().try_handle)
    reg_ = build_tools(p, stub, stub, stub, n, stub, NS(), R("x"), WL())
    assert await reg_.call(FRIEND, "set_reminder", "x") == f"rem:{FRIEND}"
    assert await reg_.call(FRIEND, "add_note", "فكرة") == "سجلت الملاحظة رقم 1."
    assert "فكرة" in await reg_.call(FRIEND, "list_notes", "") and await reg_.call(OWNER, "list_notes", "") == "ما عندك ملاحظات."
    assert await reg_.call(FRIEND, "manage_whitelist", "ضيف 5") is None and await reg_.call(OWNER, "manage_whitelist", "ضيف 5") == "wl"
