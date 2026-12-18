"""Synthetic tests for task.reopen / task.rename / goal.update tools.

No network and no real keys. Covers exactly-one selectors, future-only
reopen due_at, distinct new_title, active-only goal edits with at least
one change (explicit target_at null clears), status-gated resolution,
no-op rejection in review and at execution, owner isolation, and
service review resolving titles to exact ids before any approval.
"""
import pytest

from rex.tools import (
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0
FUTURE = NOW + 86400


class RecordingStore:
    def __init__(self):
        self.tasks = [
            {"id": "t1", "user_id": "u1", "title": "شراء حليب",
             "status": "pending", "due_at": FUTURE},
            {"id": "t2", "user_id": "u1", "title": "اتصال بالطبيب",
             "status": "done", "due_at": NOW - 100},
            {"id": "t3", "user_id": "u1", "title": "حجز تذكرة",
             "status": "cancelled", "due_at": NOW - 100},
            {"id": "t4", "user_id": "u1", "title": "اتصال بالمدرسة",
             "status": "done", "due_at": NOW - 100},
            {"id": "t9", "user_id": "u2", "title": "اتصال بالطبيب",
             "status": "done", "due_at": NOW - 100},
        ]
        self.goals = [
            {"id": "g1", "user_id": "u1", "title": "تعلم إنكليزي",
             "description": "يومي", "target_at": FUTURE,
             "status": "active", "progress": 40},
            {"id": "g3", "user_id": "u1", "title": "قراءة كتاب",
             "description": "", "target_at": None,
             "status": "completed", "progress": 100},
            {"id": "g9", "user_id": "u2", "title": "تعلم إنكليزي",
             "description": "", "target_at": None,
             "status": "active", "progress": 5},
        ]
        self.task_calls = []
        self.goal_calls = []

    def get_task(self, user_id, task_id):
        return next((dict(r) for r in self.tasks
                     if r["id"] == task_id and r["user_id"] == user_id), None)

    def list_tasks(self, user_id, now=None):
        return [dict(r) for r in self.tasks if r["user_id"] == user_id]

    def update_task(self, user_id, task_id, now=None,
                    _manage_transaction=True, **changes):
        self.task_calls.append({"task_id": task_id, "changes": changes,
                                "_manage_transaction": _manage_transaction})
        row = next((r for r in self.tasks
                    if r["id"] == task_id and r["user_id"] == user_id), None)
        if row is None:
            return None
        row.update(changes)
        return dict(row)

    def get_goal(self, user_id, goal_id):
        return next((dict(r) for r in self.goals
                     if r["id"] == goal_id and r["user_id"] == user_id), None)

    def list_goals(self, user_id, status=None):
        return [dict(r) for r in self.goals
                if r["user_id"] == user_id
                and (status is None or r["status"] == status)]

    def update_goal(self, user_id, goal_id, changes, now=None,
                    _manage_transaction=True):
        self.goal_calls.append({"goal_id": goal_id, "changes": changes,
                                "_manage_transaction": _manage_transaction})
        row = next(r for r in self.goals
                   if r["id"] == goal_id and r["user_id"] == user_id)
        row.update(changes)
        return dict(row)


def test_edit_tools_are_write_tools_in_catalog():
    catalog = {item["id"]: item for item in tool_catalog()}
    for tool in ("task.reopen", "task.rename", "goal.update"):
        assert tool in WRITE_TOOLS
        assert catalog[tool]["kind"] == "write"
        assert catalog[tool]["live"] is False
        assert catalog[tool]["external_action"] is False


@pytest.mark.parametrize("tool,arguments,expected", [
    ("task.reopen", {"title": "اتصال بالطبيب", "due_at": FUTURE},
     {"title": "اتصال بالطبيب", "due_at": FUTURE}),
    ("task.rename", {"task_id": " t1 ", "new_title": " شراء خبز "},
     {"task_id": "t1", "new_title": "شراء خبز"}),
    ("goal.update", {"title": "تعلم إنكليزي", "new_title": "تعلم إنكليزي يوميًا"},
     {"title": "تعلم إنكليزي", "new_title": "تعلم إنكليزي يوميًا"}),
    ("goal.update", {"goal_id": "g1", "target_at": None},
     {"goal_id": "g1", "target_at": None}),
    ("goal.update", {"goal_id": "g1", "description": ""},
     {"goal_id": "g1", "description": ""}),
])
def test_normalize_valid(tool, arguments, expected):
    assert normalize_tool_call(tool, arguments, NOW) == (tool, expected)


@pytest.mark.parametrize("tool,arguments", [
    ("task.reopen", {"title": "اتصال بالطبيب"}),
    ("task.reopen", {"title": "اتصال بالطبيب", "due_at": NOW - 1}),
    ("task.reopen", {"title": "اتصال بالطبيب", "task_id": "t2",
                     "due_at": FUTURE}),
    ("task.reopen", {"title": "اتصال بالطبيب", "due_at": True}),
    ("task.rename", {"task_id": "t1"}),
    ("task.rename", {"task_id": "t1", "new_title": "  "}),
    ("task.rename", {"task_id": "t1", "title": "شراء حليب",
                     "new_title": "شراء خبز"}),
    ("task.rename", {"task_id": "t1", "new_title": "شراء خبز",
                     "status": "done"}),
    ("goal.update", {"goal_id": "g1"}),
    ("goal.update", {"goal_id": "g1", "status": "archived"}),
    ("goal.update", {"goal_id": "g1", "progress": 50}),
    ("goal.update", {"goal_id": "g1", "new_title": ""}),
    ("goal.update", {"goal_id": "g1", "target_at": "not-a-date-xyz"}),
    ("goal.update", {"goal_id": "g1", "title": "تعلم إنكليزي",
                     "new_title": "جديد"}),
])
def test_normalize_rejects(tool, arguments):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, arguments, NOW)


def test_reopen_done_task_by_title():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "task.reopen",
                             {"title": "اتصال بالطبيب", "due_at": FUTURE},
                             NOW, manage_transaction=False)
    assert out["result"]["status"] == "pending"
    assert out["result"]["due_at"] == FUTURE
    assert store.task_calls[0]["_manage_transaction"] is False


def test_reopen_cancelled_by_id():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "task.reopen",
                             {"task_id": "t3", "due_at": FUTURE}, NOW)
    assert out["result"]["status"] == "pending"


@pytest.mark.parametrize("arguments", [
    {"task_id": "t1", "due_at": FUTURE},          # already open
    {"task_id": "t9", "due_at": FUTURE},          # foreign
    {"title": "اتصال", "due_at": FUTURE},         # ambiguous finished
    {"title": "غير موجودة", "due_at": FUTURE},   # missing
])
def test_reopen_fails_closed(arguments):
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "task.reopen", arguments, NOW)
    assert store.task_calls == []


def test_rename_open_task():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "task.rename",
                             {"title": "شراء حليب", "new_title": "شراء خبز"},
                             NOW, manage_transaction=False)
    assert out["result"]["title"] == "شراء خبز"
    assert out["result"]["status"] == "pending"


@pytest.mark.parametrize("arguments", [
    {"task_id": "t2", "new_title": "جديد"},              # finished
    {"task_id": "t1", "new_title": "شراء حليب"},         # no-op
    {"title": "غير موجودة", "new_title": "جديد"},       # missing
])
def test_rename_fails_closed(arguments):
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "task.rename", arguments, NOW)
    assert store.task_calls == []


def test_goal_update_title_and_clear_target():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "goal.update",
        {"title": "تعلم إنكليزي", "new_title": "إنكليزي يوميًا",
         "target_at": None}, NOW, manage_transaction=False)
    assert out["result"]["title"] == "إنكليزي يوميًا"
    assert out["result"]["target_at"] is None
    assert store.goal_calls[0]["changes"] == {
        "title": "إنكليزي يوميًا", "target_at": None}
    assert store.goal_calls[0]["_manage_transaction"] is False


@pytest.mark.parametrize("arguments", [
    {"goal_id": "g3", "new_title": "جديد"},        # completed, not active
    {"goal_id": "g9", "new_title": "جديد"},        # foreign
    {"goal_id": "g1", "new_title": "تعلم إنكليزي"},  # no-op
    {"goal_id": "g1", "description": "يومي"},       # no-op
    {"title": "غير موجود", "new_title": "جديد"},   # missing
])
def test_goal_update_fails_closed(arguments):
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "goal.update", arguments, NOW)
    assert store.goal_calls == []


class _Proposal:
    def __init__(self, tool, arguments):
        self.tool = tool
        self.arguments = arguments
        self.reason_ar = "سبب"
        self.requires_approval = False


def _service(store):
    from rex.service import RexService
    svc = RexService.__new__(RexService)
    svc.store = store
    store.approvals = []

    def create_approval(user_id, kind, payload, now):
        store.approvals.append(payload)
        return {"id": "a1", "kind": kind, "payload": payload}
    store.create_approval = create_approval
    return svc


def test_review_resolves_reopen_title_to_exact_id():
    store = RecordingStore()
    item, card = _service(store)._review_model_proposal(
        "u1", _Proposal("task.reopen",
                        {"title": "اتصال بالطبيب", "due_at": FUTURE}), NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {"task_id": "t2", "due_at": FUTURE}
    assert card is not None
    assert any("status=done" in f for f in item["review"]["findings"])


def test_review_rejects_open_reopen_and_noop_rename():
    store = RecordingStore()
    svc = _service(store)
    item, card = svc._review_model_proposal(
        "u1", _Proposal("task.reopen",
                        {"title": "شراء حليب", "due_at": FUTURE}), NOW)
    assert item["status"] == "rejected_local_review" and card is None
    item, card = svc._review_model_proposal(
        "u1", _Proposal("task.rename",
                        {"title": "شراء حليب", "new_title": "شراء حليب"}),
        NOW)
    assert item["status"] == "rejected_local_review" and card is None
    assert store.approvals == []


def test_review_goal_update_resolves_and_rejects_noop():
    store = RecordingStore()
    svc = _service(store)
    item, card = svc._review_model_proposal(
        "u1", _Proposal("goal.update",
                        {"title": "تعلم إنكليزي", "target_at": None}), NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {"goal_id": "g1", "target_at": None}
    item, card = svc._review_model_proposal(
        "u1", _Proposal("goal.update",
                        {"goal_id": "g1", "description": "يومي"}), NOW)
    assert item["status"] == "rejected_local_review" and card is None
    assert len(store.approvals) == 1


def test_prompt_lists_edit_tools():
    from rex.model_brain import SYRIAN_SYSTEM_PROMPT
    from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE
    for tool in ("task.reopen", "task.rename", "goal.update"):
        assert tool in BRAIN_WRITE
        assert tool in SYRIAN_SYSTEM_PROMPT
