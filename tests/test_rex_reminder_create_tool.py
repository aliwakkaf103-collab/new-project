"""Synthetic tests for the approval-gated reminder.create local tool.

No network and no real keys.  The model proposes exactly {"text"} -- the
user's reminder sentence as they said it -- and the deterministic local
parser decides title/due/recurrence, so an approximate time can never
become a model-invented clock time.  Unparseable text is rejected before
any approval card exists.
"""
import pytest

from rex.model_brain import BrainResponse, ToolProposal
from rex.service import RexService
from rex.tools import (
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self):
        self.calls = []
        self.approvals = []

    def get_conversation_preferences(self, user_id):
        return {"enabled": False}

    def create_task(self, user_id, title, due_at, repeat_minutes=0, *,
                    now=None, recurrence=None, timezone_name=None,
                    idempotency_key=None, _manage_transaction=True):
        self.calls.append({
            "user_id": user_id, "title": title, "due_at": due_at,
            "repeat_minutes": repeat_minutes, "now": now,
            "recurrence": recurrence, "timezone_name": timezone_name,
            "idempotency_key": idempotency_key,
            "_manage_transaction": _manage_transaction,
        })
        return {"id": "t-new", "title": title, "due_at": due_at,
                "status": "pending"}

    def create_approval(self, user_id, action, payload, now):
        row = {"id": f"a{len(self.approvals) + 1}", "action": action,
               "payload": payload, "status": "pending"}
        self.approvals.append(row)
        return row


def test_reminder_create_is_write_tool_in_catalog():
    catalog = {item["id"]: item for item in tool_catalog()}
    assert "reminder.create" in WRITE_TOOLS
    assert catalog["reminder.create"]["kind"] == "write"
    assert catalog["reminder.create"]["live"] is False
    assert catalog["reminder.create"]["external_action"] is False


def test_normalize_text_uses_local_parser_not_model_clock():
    tool, args = normalize_tool_call(
        "reminder.create", {"text": "ذكرني بعد ساعة بالدواء"}, NOW)
    assert tool == "reminder.create"
    assert args["due_at"] == NOW + 3600
    assert "دواء" in args["title"]
    assert args["repeat_minutes"] == 0
    assert args["recurrence"] == "none"
    assert args["timezone"] == "Asia/Damascus"


def test_normalize_approximate_time_stays_local_decision():
    _tool, args = normalize_tool_call(
        "reminder.create", {"text": "ذكرني بكرا الصبح اتصل بأمي"}, NOW)
    # The parser's own daypart rule decides; the proposal carried no clock.
    assert args["due_at"] > NOW
    assert "اتصل" in args["title"]


def test_normalize_recurring_text():
    _tool, args = normalize_tool_call(
        "reminder.create", {"text": "ذكرني كل يوم اشرب مي"}, NOW)
    assert args["recurrence"] == "daily"
    assert args["repeat_minutes"] == 1440
    assert args["due_at"] > NOW


def test_normalized_form_round_trips_for_approval_execution():
    _tool, args = normalize_tool_call(
        "reminder.create", {"text": "ذكرني بعد ساعتين اتصل بأمي"}, NOW)
    assert normalize_tool_call("reminder.create", args, NOW) == (
        "reminder.create", args)


@pytest.mark.parametrize("arguments", [
    {},                                                     # nothing
    {"title": "الدواء", "time": "tomorrow 08:00"},          # invented clock shape
    {"text": "اتصل بأمي بكرا"},                             # no reminder trigger
    {"text": "ذكرني بشي ما"},                               # no parseable time
    {"text": "ذكرني بعد ساعة"},                             # time but no title
    {"text": ""},
    {"text": "ذكرني بعد ساعة بالدواء", "status": "pending"},
    {"title": "x", "due_at": NOW - 1, "repeat_minutes": 0,
     "recurrence": "none", "timezone": "Asia/Damascus"},    # past due
    {"title": "x", "due_at": NOW + 60, "repeat_minutes": 30,
     "recurrence": "none", "timezone": "Asia/Damascus"},    # repeat/recurrence clash
    {"title": "x", "due_at": NOW + 60, "repeat_minutes": True,
     "recurrence": "interval", "timezone": "Asia/Damascus"},
    {"title": "x", "due_at": NOW + 60, "repeat_minutes": 0,
     "recurrence": "monthly", "timezone": "Asia/Damascus"},
    {"title": "x", "due_at": NOW + 60, "repeat_minutes": 0,
     "recurrence": "none", "timezone": "Mars/Olympus"},
])
def test_normalize_rejects_fail_closed(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("reminder.create", arguments, NOW)


def test_execute_creates_task_with_idempotency_and_transaction_control():
    store = RecordingStore()
    envelope = execute_local_tool(
        store, "u1", "reminder.create",
        {"text": "ذكرني بعد ساعة بالدواء"}, NOW, manage_transaction=False)
    assert envelope["tool"] == "reminder.create"
    assert envelope["live"] is False and envelope["external_action"] is False
    assert len(store.calls) == 1
    call = store.calls[0]
    assert call["due_at"] == NOW + 3600
    assert call["_manage_transaction"] is False
    assert call["idempotency_key"].startswith("tool-")
    # Replaying the same approved payload reuses the same key.
    execute_local_tool(
        store, "u1", "reminder.create",
        {"text": "ذكرني بعد ساعة بالدواء"}, NOW, manage_transaction=False)
    assert store.calls[1]["idempotency_key"] == call["idempotency_key"]


class FakeBrain:
    def __init__(self, proposals):
        self.proposals = proposals

    def chat(self, text, privacy=None, caller_opt_in_private=False, **kw):
        return BrainResponse(
            text="بقترح أضيف التذكير وبدها موافقتك.",
            mode="live_free", live=True, provider="groq",
            model="openai/gpt-oss-120b", proposals=self.proposals)


def test_model_proposal_becomes_approval_with_normalized_payload():
    store = RecordingStore()
    proposal = ToolProposal(
        tool="reminder.create",
        arguments={"text": "ذكرني بعد ساعة بالدواء"},
        reason_ar="تذكير بالدواء", requires_approval=False)
    service = RexService(store, clock=lambda: NOW,
                         brain=FakeBrain([proposal]))
    out = service.chat("u1", "بدي ما أنسى الدواء، شو بتقترح؟")
    assert out["proposals"][0]["status"] == "pending_approval"
    # The local catalog, not the model's flag, decides approval.
    assert out["proposals"][0]["requires_approval"] is True
    assert out["approval_cards"][0]["executed"] is False
    payload_args = store.approvals[0]["payload"]["arguments"]
    assert payload_args["due_at"] == NOW + 3600
    assert "text" not in payload_args


def test_unparseable_proposal_rejected_without_dead_card():
    store = RecordingStore()
    proposal = ToolProposal(
        tool="reminder.create",
        arguments={"title": "الدواء", "time": "tomorrow 08:00"},
        reason_ar="تذكير", requires_approval=True)
    service = RexService(store, clock=lambda: NOW,
                         brain=FakeBrain([proposal]))
    out = service.chat("u1", "بدي ما أنسى الدواء، شو بتقترح؟")
    assert out["proposals"][0]["status"] == "rejected_local_review"
    assert out["approval_cards"] == []
    assert store.approvals == []
