"""Synthetic wiring tests: local commands first, model only as fallback.

No network and no real keys: the brain is a fake with the RexModelBrain
response shape. Run with the Rex suite: pytest -q tests/test_rex_*.py
"""
from types import SimpleNamespace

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
        tool="task.create", arguments={"title": "اشرب مي"},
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


def test_rate_limited_degrades_to_local():
    service = RexService(StubStore(), clock=lambda: 1000.0,
                         brain=degraded_brain("rate_limited_429"))
    out = service.chat("u1", "شو الأخبار؟")
    assert out["mode"] == "local_mock" and out["live"] is False
    assert out["degradation_reason"] == "rate_limited_429"


def test_goal_create_proposal_becomes_approval_card():
    store = StubStore()
    proposal = ToolProposal(
        tool="goal.create", arguments={"title": "تعلم إنكليزي"},
        reason_ar="هدف جديد", requires_approval=True)
    service = RexService(store, clock=lambda: 1000.0,
                         brain=live_brain(proposals=[proposal]))
    # Non-command phrasing: must reach the model fallback, not the
    # deterministic goal command (which starts with «هدفي»).
    out = service.chat("u1", "حابب طوّر حالي بالإنكليزي هالسنة، شو رأيك؟")
    assert out["mode"] == "live_free" and out["live"] is True
    assert out["approval_cards"][0]["approval_required"] is True
    assert out["approval_cards"][0]["executed"] is False
    assert store.approvals[0]["action"] == "local_tool:goal.create"
