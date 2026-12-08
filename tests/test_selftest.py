from types import SimpleNamespace

from app.access import AllowList
from app.conversation import PrefStore
from app.operator import ErrorStore, Operator
from app.reminders import ReminderStore
from app.selftest import SELFTEST_CHAT_ID as CID
from app.selftest import redact_links, run_selftest


class R:
    def __init__(self, d=None):
        self.d = d

    async def complete_structured(self, messages, model, kind="fast", **kw):
        return self.d


class OwnerSkill:
    def __init__(self, is_owner, reminders):
        self.is_owner, self.reminders = is_owner, reminders

    async def try_handle(self, chat_id, text):
        if not self.is_owner(chat_id):
            return None
        if text == "خزنتي":
            return "افتح https://vault.example/add?t=topsecret123 وحط السر هناك"
        if text.startswith("ذكّرني"):
            self.reminders.add(chat_id, "اختبار", 9999999999.0)
            return "تمام، بذكّرك."
        return None


class FakeMemory:
    def __init__(self):
        self.forgotten = []

    async def forget_all(self, chat_id=None):
        self.forgotten.append(chat_id)
        return 2

    async def list_all(self, chat_id=None):
        return []


class FakeCompanion:
    def __init__(self, operator):
        self.operator = operator
        self.owners = {1}

    async def reply(self, chat_id, text, reply_to=None):
        if reply_to and (ans := self.operator.alert_answer(reply_to, text)):
            return ans
        if (ans := self.operator.latest_alert_answer(text)) is not None:
            return ans
        return "جواب عادي"


def _assistant(allow, reminders):
    sk = OwnerSkill(lambda cid: cid in allow.admins, reminders)

    async def reply(chat_id, text, **kw):
        return "رد النموذج"

    return SimpleNamespace(pre_skills=[sk], skills=[], reminders=None, convlog=None,
                           _hist={}, _summary={}, reply=reply)


async def test_routes_named_links_redacted(tmp_path):
    allow = AllowList(":memory:", [1], [1])
    reminders = ReminderStore(":memory:")
    out = await run_selftest(_assistant(allow, reminders), allowlist=allow,
                             steps=[{"phrase": "خزنتي", "via": "main"}, {"phrase": "مرحبا", "via": "main"}])
    by = {r["phrase"]: r for r in out["results"]}
    assert by["خزنتي"]["route"] == "pre_skill:OwnerSkill"
    assert "topsecret123" not in by["خزنتي"]["reply"] and "vault.example" in by["خزنتي"]["reply"]
    assert by["مرحبا"]["route"] == "chat-llm" and by["مرحبا"]["reply"] == "رد النموذج"


async def test_cleanup_removes_every_trace(tmp_path):
    allow = AllowList(":memory:", [1], [1])
    reminders = ReminderStore(":memory:")
    memory = FakeMemory()
    prefs = PrefStore(str(tmp_path / "p.json"))
    op = Operator(R(), ErrorStore(":memory:"), ".", 1)
    companion = FakeCompanion(op)
    out = await run_selftest(_assistant(allow, reminders), allowlist=allow, companion=companion, operator=op,
                             memory=memory, reminders_store=reminders, prefs=prefs,
                             steps=[{"phrase": "ذكّرني بكرا", "via": "main"}, {"phrase": "شو الحل", "via": "project"}])
    by = {r["phrase"]: r for r in out["results"]}
    assert by["شو الحل"]["route"] == "projectbot:operator.alert_answer"
    assert "selftest" in by["شو الحل"]["reply"]  # about the fake alert, not the changelog
    assert out["cleanup"]["reminders_dropped"] == 1 and reminders.pending() == []
    assert memory.forgotten.count(CID) == 2  # pre-purge + post-run purge
    assert CID not in allow.admins and CID not in companion.owners
    assert op.store.recent() == []  # fake alert row deleted
    assert prefs.get(CID) == {"length": "normal", "voice": "auto", "tts": None, "saver": False}


async def test_memory_probe_reports_whether_the_pref_landed(tmp_path):
    allow = AllowList(":memory:", [1], [1])
    out = await run_selftest(_assistant(allow, ReminderStore(":memory:")), allowlist=allow, memory=FakeMemory(),
                             steps=[{"phrase": "بحب أهوتي سادة بلا سكر", "via": "main"}])
    assert out["results"][0]["memory_stored"] is False  # FakeMemory stores nothing: report says so honestly


def test_redact_links_keeps_host_only():
    assert redact_links("روح على https://accounts.google.com/o/oauth2?state=abc123 وكبس") == \
        "روح على https://accounts.google.com/… وكبس"
    assert redact_links("بلا روابط") == "بلا روابط"
