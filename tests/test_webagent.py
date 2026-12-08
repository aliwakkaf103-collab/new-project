import asyncio

from app.webagent import Action, WebAgentSkill


class FakeBox:
    def __init__(self, key):
        self.actions = []

    async def open(self): pass
    async def open_url(self, url): self.url = url
    async def screenshot(self): return b"PNG"
    async def do(self, a): self.actions.append(a.action)
    async def close(self): pass


class FakeRouter:
    def __init__(self, actions):
        self.actions = list(actions)

    async def complete_structured(self, msgs, model, kind=None):
        assert kind == "vision" and "image_url" in str(msgs)
        return self.actions.pop(0) if self.actions else Action(action="done", note="خلصت")


def mk(actions, owner=True, key="k"):
    return WebAgentSkill(FakeRouter(actions), key, lambda cid: owner, factory=FakeBox)


def test_screenshot_flow_any_user():
    sk = mk([])
    out = asyncio.run(sk.try_handle(5, "سكرينشوت لموقع https://example.com"))
    assert "لقطة الشاشة" in out and "example.com" in out and "بيانات" in out
    assert sk.take_file(5) == ("screenshot.png", b"PNG")
    assert sk.take_file(5) is None
    assert "ابعتلي الرابط" in asyncio.run(mk([]).try_handle(5, "صورلي الموقع"))


def test_task_owner_only_and_approval_and_loop():
    assert asyncio.run(mk([], owner=False).try_handle(5, "مهمة عالمتصفح: سجل بموقع x")) is None
    sk = mk([Action(action="click", x=1, y=2, note="فتح الصفحة"), Action(action="done", note="وصلت للنتيجة")])
    out = asyncio.run(sk.try_handle(1, "مهمة عالمتصفح: افتح https://example.com وجيب السعر"))
    assert "اي" in out and "ما بكتب كلمات سر" in out
    out = asyncio.run(sk.try_handle(1, "اي"))
    assert "وصلت للنتيجة" in out and "الخطوات: 1" in out
    assert sk.take_file(1) == ("final.png", b"PNG")


def test_sensitive_action_pauses_for_approval():
    sk = mk([Action(action="click", note="إرسال النموذج", sensitive=True)])
    asyncio.run(sk.try_handle(1, "مهمة عالمتصفح: عبي الفورم"))
    out = asyncio.run(sk.try_handle(1, "اي"))
    assert "بدها موافقتك" in out
    out = asyncio.run(sk.try_handle(1, "لا"))
    assert "أوقفت المهمة" in out
    sk2 = mk([Action(action="click", note="إرسال", sensitive=True)])
    asyncio.run(sk2.try_handle(1, "مهمة عالمتصفح: عبي الفورم"))
    asyncio.run(sk2.try_handle(1, "اي"))
    out = asyncio.run(sk2.try_handle(1, "اي"))
    assert "نفذت الخطوة المعتمدة" in out


def test_daily_cap_and_no_key_and_decline():
    sk = mk([], key="")
    assert "مفتاح E2B" in asyncio.run(sk.try_handle(1, "مهمة عالمتصفح: شي"))
    sk = mk([])
    for _ in range(3):
        asyncio.run(sk.try_handle(1, "مهمة عالمتصفح: شي"))
        asyncio.run(sk.try_handle(1, "لا"))
    assert "3 مهام" in asyncio.run(sk.try_handle(1, "مهمة عالمتصفح: شي"))
    out = asyncio.run(mk([]).try_handle(1, "شو الطقس"))
    assert out is None
