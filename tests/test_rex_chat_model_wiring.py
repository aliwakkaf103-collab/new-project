"""Synthetic wiring tests: local commands first, model only as fallback.

No network and no real keys: the brain is a fake with the RexModelBrain
response shape. Run with the Rex suite: pytest -q tests/test_rex_*.py
"""
from rex.model_brain import BrainResponse, ToolProposal
from rex.service import RexService


class StubStore:
    def __init__(self):
        self.goals = []
        self.approvals = []

    def get_conversation_preferences(self, user_id):
        return {"enabled": False}

    def create_goal(self, user_id, title, now=None):
        row = {"id": "g1", "title": title, "status": "active", "progress": 0}
        self.goals.append(row)
        return row

    def list_goals(self, user_id):
        return list(self.goals)

    def get_goal(self, user_id, goal_id):
        return next((r for r in self.goals if r["id"] == goal_id), None)

    def list_memories(self, user_id, query=None):
        rows = [{"memory_key": "الاسم", "value": "علاء",
                 "category": "fact", "updated_at": 1.0}]
        if query:
            rows = [r for r in rows if query in r["memory_key"]]
        return rows

    def create_approval(self, user_id, action, payload, now):
        row = {"id": f"a{len(self.approvals) + 1}", "action": action,
               "payload": payload, "status": "pending"}
        self.approvals.append(row)
        return row


class FakeBrain:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def chat(self, text, privacy=None, caller_opt_in_private=False, **kw):
        self.calls.append(text)
        return self.response


def live_brain(text="أهلًا، أنا ريكس.", proposals=None):
    return FakeBrain(BrainResponse(
        text=text, mode="live_free", live=True, provider="groq",
        model="openai/gpt-oss-120b", proposals=proposals or []))


def degraded_brain(reason):
    return FakeBrain(BrainResponse(
        text="local", mode="local_mock", live=False,
        degradation_reason=reason, retry_after_seconds=60))


def test_local_command_takes_precedence_over_model():
    brain = live_brain()
    service = RexService(StubStore(), clock=lambda: 1000.0, brain=brain)
    out = service.chat("u1", "هدفي: تعلم العربية")
    assert out["mode"] == "local_mock" and out["live"] is False
    assert brain.calls == []


def test_model_path_for_non_command_chat():
    brain = live_brain()
    service = RexService(StubStore(), clock=lambda: 1000.0, brain=brain)
    out = service.chat("u1", "شو رأيك بالطقس اليوم؟")
    assert out["mode"] == "live_free" and out["live"] is True
    assert brain.calls


def test_no_credential_degrades_honestly():
    service = RexService(StubStore(), clock=lambda: 1000.0, environ={})
    out = service.chat("u1", "احكيلي نكتة")
    assert out["mode"] == "local_mock" and out["live"] is False
    assert out["degradation_reason"] == "no_credential"


def test_write_proposal_becomes_approval_card_not_execution():
    store = StubStore()
    proposal = ToolProposal(
        tool="task.create",
        arguments={"title": "اشرب مي", "due_at": "2026-12-19T09:00:00"},
        reason_ar="تذكير", requires_approval=True)
    service = RexService(store, clock=lambda: 1000.0,
                         brain=live_brain(proposals=[proposal]))
    # Non-command phrasing: must reach the model fallback, not the
    # deterministic reminder parser.
    out = service.chat("u1", "بدي حسّن صحتي واشرب مي أكتر، شو بتقترح؟")
    assert out["mode"] == "live_free" and out["live"] is True
    assert out["approval_cards"][0]["approval_required"] is True
    assert out["approval_cards"][0]["executed"] is False
    assert store.approvals and store.approvals[0]["action"] == "local_tool:task.create"
    assert out["proposals"][0]["executable_by_model"] is False
    # The approval payload carries the locally normalized arguments (the
    # same shape the tool endpoint validates), not the model's raw dict,
    # so approving it can actually match and execute later.
    payload_args = store.approvals[0]["payload"]["arguments"]
    assert isinstance(payload_args["due_at"], float)
    assert payload_args["title"] == "اشرب مي"
    assert out["proposals"][0]["status"] == "pending_approval"
    assert out["proposals"][0]["review"]["approved"] is True
    assert out["proposals"][0]["review"]["cross_review"]["mutual_veto"] is True
    assert {
        item["specialist"]
        for item in out["proposals"][0]["review"]["specialists"]
    } == {"safety", "domain"}


def test_rate_limited_degrades_to_local():
    service = RexService(StubStore(), clock=lambda: 1000.0,
                         brain=degraded_brain("rate_limited_429"))
    out = service.chat("u1", "شو الأخبار؟")
    assert out["mode"] == "local_mock" and out["live"] is False
    assert out["degradation_reason"] == "rate_limited_429"


def test_proposal_without_local_executor_is_rejected_not_dead_approval():
    # reminder.cancel is a legitimate model intent, but the local tool
    # catalog has no executor for it yet; creating an approval would
    # promise an execution that can never happen.
    store = StubStore()
    proposal = ToolProposal(
        tool="reminder.cancel", arguments={"query": "تذكير المي"},
        reason_ar="إلغاء تذكير", requires_approval=True)
    service = RexService(store, clock=lambda: 1000.0,
                         brain=live_brain(proposals=[proposal]))
    # Non-command phrasing: must reach the model fallback, not the
    # deterministic goal command (which starts with «هدفي»).
    out = service.chat("u1", "حابب طوّر حالي بالإنكليزي هالسنة، شو رأيك؟")
    assert out["mode"] == "live_free" and out["live"] is True
    assert out["approval_cards"] == []
    assert store.approvals == []
    assert out["proposals"][0]["status"] == "rejected_local_review"
    assert out["proposals"][0]["review"]["approved"] is False
    assert out["proposals"][0]["review"]["findings"]


def test_invalid_write_arguments_rejected_without_approval():
    store = StubStore()
    proposal = ToolProposal(
        tool="task.create", arguments={"title": "بدون وقت"},
        reason_ar="مهمة", requires_approval=True)
    service = RexService(store, clock=lambda: 1000.0,
                         brain=live_brain(proposals=[proposal]))
    out = service.chat("u1", "شو بتقترح لتنظيم يومي؟")
    assert out["approval_cards"] == [] and store.approvals == []
    assert out["proposals"][0]["status"] == "rejected_local_review"


def test_model_cannot_waive_approval_for_write_tool():
    store = StubStore()
    store.goals.append({"id": "g1", "title": "هدف", "status": "active",
                        "progress": 0})
    proposal = ToolProposal(
        tool="goal.complete", arguments={"goal_id": "g1"},
        reason_ar="إنجاز", requires_approval=False)  # model lies; catalog decides
    service = RexService(store, clock=lambda: 1000.0,
                         brain=live_brain(proposals=[proposal]))
    out = service.chat("u1", "خلصت هدفي، شو الخطوة الجاية؟")
    assert out["proposals"][0]["requires_approval"] is True
    assert out["approval_cards"][0]["executed"] is False
    assert store.approvals[0]["action"] == "local_tool:goal.complete"


def test_read_only_proposal_normalized_without_approval_card():
    store = StubStore()
    proposal = ToolProposal(
        tool="memory.search", arguments={"query": "  قهوة  "},
        reason_ar="بحث", requires_approval=True)  # spurious flag is corrected
    service = RexService(store, clock=lambda: 1000.0,
                         brain=live_brain(proposals=[proposal]))
    out = service.chat("u1", "شو بتعرف عن ذوقي؟")
    assert out["approval_cards"] == [] and store.approvals == []
    assert out["proposals"][0]["status"] == "read_only"
    assert out["proposals"][0]["requires_approval"] is False
    assert out["proposals"][0]["arguments"] == {"query": "قهوة"}


def test_specialist_veto_blocks_approval_when_helpers_present(monkeypatch):
    import sys
    import types

    fake = types.ModuleType("rex.specialists")
    fake.review_local_proposal = lambda tool, arguments, now: {
        "review_approved": False,
        "findings": ["safety: veto for test"],
        "normalized": None,
        "cross_review": {"safety_veto": True, "domain_veto": False, "mutual_veto": True},
        "specialists": [{"specialist": "safety", "approved": False}],
    }
    monkeypatch.setitem(sys.modules, "rex.specialists", fake)
    store = StubStore()
    proposal = ToolProposal(
        tool="task.create",
        arguments={"title": "اشرب مي", "due_at": "2026-12-19T09:00:00"},
        reason_ar="تذكير", requires_approval=True)
    service = RexService(store, clock=lambda: 1000.0,
                         brain=live_brain(proposals=[proposal]))
    out = service.chat("u1", "شو بتقترح لصحتي؟")
    assert out["approval_cards"] == [] and store.approvals == []
    assert out["proposals"][0]["status"] == "rejected_local_review"
    assert "veto" in out["proposals"][0]["review"]["findings"][0]
    assert out["proposals"][0]["review"]["cross_review"]["safety_veto"] is True
    assert out["proposals"][0]["review"]["specialists"][0]["specialist"] == "safety"



def test_memory_correct_existing_key_becomes_approval_card():
    store = StubStore()
    proposal = ToolProposal(
        tool="memory.correct",
        arguments={"key": "الاسم", "value": "علي"},
        reason_ar="تصحيح الاسم", requires_approval=False)  # catalog decides
    service = RexService(store, clock=lambda: 1000.0,
                         brain=live_brain(proposals=[proposal]))
    out = service.chat("u1", "اسمي علي مو علاء، شو رأيك؟")
    assert out["proposals"][0]["status"] == "pending_approval"
    assert out["proposals"][0]["requires_approval"] is True
    assert out["approval_cards"][0]["executed"] is False
    assert store.approvals[0]["action"] == "local_tool:memory.correct"
    assert store.approvals[0]["payload"]["arguments"] == {
        "key": "الاسم", "value": "علي"}


def test_memory_correct_unknown_key_rejected_not_dead_approval():
    store = StubStore()
    proposal = ToolProposal(
        tool="memory.correct",
        arguments={"key": "المدينة", "value": "دمشق"},
        reason_ar="تصحيح مدينة", requires_approval=True)
    service = RexService(store, clock=lambda: 1000.0,
                         brain=live_brain(proposals=[proposal]))
    out = service.chat("u1", "ساكن بدمشق مو بحلب، شو رأيك؟")
    assert out["approval_cards"] == [] and store.approvals == []
    assert out["proposals"][0]["status"] == "rejected_local_review"
    assert any("not found" in f
               for f in out["proposals"][0]["review"]["findings"])
