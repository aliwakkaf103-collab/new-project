"""Synthetic + real-SQLite tests for longtask.step_remove."""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
from rex.store import Store
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    resolve_step_removable_longtask,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self):
        self.rows = {
            "l1": {"id": "l1", "title": "تجهيز السفر", "status": "paused",
                   "current_step": 1, "total_steps": 3, "progress": 33,
                   "steps": ["حجز", "شنطة", "تأمين"]},
            "l2": {"id": "l2", "title": "بحث السوق", "status": "completed",
                   "current_step": 1, "total_steps": 1, "progress": 100,
                   "steps": ["a"]},
            "l3": {"id": "l3", "title": "خطة مكررة", "status": "pending",
                   "current_step": 0, "total_steps": 3, "progress": 0,
                   "steps": ["x", "x", "y"]},
        }
        self.removes = []
        self.attached = {"l1": [{"step_index": 2, "tool": "task.list"}]}

    def list_long_task_tools(self, user_id, task_id):
        return list(self.attached.get(task_id, []))

    def get_long_task(self, user_id, task_id):
        row = self.rows.get(task_id)
        return dict(row) if row else None

    def list_long_tasks(self, user_id):
        return [dict(row) for row in self.rows.values()]

    def remove_long_task_step(self, user_id, task_id, step_index, step,
                              now=None, expected_total_steps=None,
                              _manage_transaction=True):
        self.removes.append((user_id, task_id, step_index, step,
                             expected_total_steps, _manage_transaction))
        row = self.rows[task_id]
        if expected_total_steps is not None and \
                len(row["steps"]) != expected_total_steps:
            raise ToolError("conflict", "conflict")
        row["steps"] = [s for i, s in enumerate(row["steps"])
                        if i != step_index]
        row["total_steps"] = len(row["steps"])
        return dict(row)


def test_catalogued_write_everywhere():
    assert "longtask.step_remove" in WRITE_TOOLS
    assert "longtask.step_remove" not in READ_ONLY_TOOLS
    assert "longtask.step_remove" in BRAIN_WRITE_TOOLS
    assert "longtask.step_remove" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["longtask.step_remove"] == "write"


def test_argument_forms_strict():
    good = normalize_tool_call(
        "longtask.step_remove",
        {"title": "تجهيز السفر", "step": "  شنطة  "}, NOW)[1]
    assert good == {"title": "تجهيز السفر", "step": "شنطة"}
    pinned = normalize_tool_call(
        "longtask.step_remove",
        {"longtask_id": "l1", "step_index": 1, "step": "شنطة",
         "expected_total_steps": 3}, NOW)[1]
    assert pinned == {"longtask_id": "l1", "step_index": 1,
                      "step": "شنطة", "expected_total_steps": 3}
    for bad in ({"title": "x"},
                {"title": "x", "step": ""},
                {"title": "x", "step": "y" * 201},
                {"title": "x", "step": "y", "step_index": 1},
                {"longtask_id": "l1", "step_index": True, "step": "y",
                 "expected_total_steps": 3},
                {"longtask_id": "l1", "step_index": 1, "step": "y",
                 "expected_total_steps": 1},
                {"step": "y"}):
        with pytest.raises(ToolError):
            normalize_tool_call("longtask.step_remove", bad, NOW)


def test_resolver_rejects_completed_missing_ambiguous():
    store = RecordingStore()
    row, index = resolve_step_removable_longtask(
        store, "u1", {"longtask_id": "l1"}, "شنطة")
    assert (row["id"], index) == ("l1", 1)
    for selector, step in (({"longtask_id": "l1"}, "حجز"),
                           ({"longtask_id": "l1"}, "غير موجودة"),
                           ({"longtask_id": "l2"}, "a"),
                           ({"longtask_id": "l3"}, "x"),
                           ({"longtask_id": "l1"}, "تأمين"),
                           ({"longtask_id": "nope"}, "x")):
        with pytest.raises(ToolError):
            resolve_step_removable_longtask(store, "u1", selector, step)


def test_execute_pinned_removes():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "longtask.step_remove",
        {"longtask_id": "l1", "step_index": 1, "step": "شنطة",
         "expected_total_steps": 3}, NOW)["result"]
    assert result["total_steps"] == 2
    assert result["removed_step"] == "شنطة"
    assert result["step_index"] == 1
    assert result["status"] == "paused"
    assert result["current_step"] == 1
    assert store.rows["l1"]["steps"] == ["حجز", "تأمين"]


def test_execute_bare_and_stale_fail_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "longtask.step_remove",
            {"title": "تجهيز السفر", "step": "شنطة"}, NOW)
    store.rows["l1"]["steps"].append("جديدة")
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "longtask.step_remove",
            {"longtask_id": "l1", "step_index": 1, "step": "شنطة",
             "expected_total_steps": 3}, NOW)
    assert store.removes == []


def test_real_sqlite_remove_shifts_attached_and_backup(tmp_path):
    store = Store(str(tmp_path / "rex.db"))
    user = store.create_user("u@example.com", "pw", now=NOW)
    uid = user["id"] if isinstance(user, dict) else user
    task = store.create_long_task(
        uid, "خطة", ["أ", "ب", "ج", "د"], now=NOW)
    tid = task["id"]
    store.attach_long_task_tool(uid, tid, 3, "memory.search", {"query": "x"}, now=NOW)
    # Review-time resolver rejects the attached step visibly, so no
    # dead approval card is created for a removal that cannot run.
    with pytest.raises(ToolError):
        resolve_step_removable_longtask(
            store, uid, {"longtask_id": tid}, "د")
    with pytest.raises(Exception):
        store.remove_long_task_step(
            uid, tid, 3, "د", now=NOW, expected_total_steps=4)
    updated = store.remove_long_task_step(
        uid, tid, 1, "ب", now=NOW, expected_total_steps=4)
    assert updated["steps"] == ["أ", "ج", "د"]
    tools = store.list_long_task_tools(uid, tid)
    assert [t["step_index"] for t in tools] == [2]
    exported = store.export_data(uid)
    other = Store(str(tmp_path / "rex2.db"))
    user2 = other.create_user("v@example.com", "pw", now=NOW)
    uid2 = user2["id"] if isinstance(user2, dict) else user2
    other.restore_data(uid2, exported)
    restored = other.list_long_tasks(uid2)
    assert restored and restored[0]["steps"] == ["أ", "ج", "د"]
