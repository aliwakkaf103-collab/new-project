"""Synthetic + real-SQLite tests for followup.local missed promises.

Gap: the store's follow_up already derives visible missed-promise
prompts from overdue task occurrences, but the chat tool discarded
them and reported promises_tracked: false with a zero count, so a
question about what was missed («شو فاتني») silently hid tracked
missed promises. The tool now projects them like tasks/reminders
(title/status/due only), counts them honestly, and keeps
acknowledged/snoozed prompts hidden. Read-only: nothing is
acknowledged, snoozed, completed, or sent.
"""
import json

import pytest

from rex.model_brain import READ_TOOLS, SYRIAN_SYSTEM_PROMPT
from rex.store import Store
from rex.tools import (
    READ_ONLY_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0


def _store(tmp_path):
    store = Store(str(tmp_path / "rex.db"))
    user = store.create_user("owner@example.com", "pw", now=NOW - 90_000)
    other = store.create_user("other@example.com", "pw", now=NOW - 90_000)
    return store, user["id"], other["id"]


def _run(store, uid, args=None):
    return execute_local_tool(
        store, uid, "followup.local", args or {}, NOW)["result"]


def _overdue(store, uid, title, due_at):
    return store.create_task(uid, title, due_at, now=due_at - 3600)


def test_catalog_and_prompt_wiring():
    assert "followup.local" in READ_ONLY_TOOLS
    assert "followup.local" in READ_TOOLS
    entry = next(e for e in tool_catalog() if e["id"] == "followup.local")
    assert entry["kind"] == "read"
    assert "الوعود الفائتة" in entry["description"]
    assert "الوعود غير متتبعة" not in SYRIAN_SYSTEM_PROMPT
    assert "followup.local" in SYRIAN_SYSTEM_PROMPT


def test_normalize_defaults_and_fail_closed():
    _tool, args = normalize_tool_call("followup.local", {}, NOW)
    assert args == {"days": 7, "limit": 20}
    for bad in ({"user_id": "x"}, {"days": 0}, {"days": 91},
                {"limit": 0}, {"limit": 51}, {"confirm": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("followup.local", bad, NOW)


def test_missed_promises_projected_without_leaks(tmp_path):
    store, uid, other = _store(tmp_path)
    _overdue(store, uid, "اتصل بأمي", NOW - 3600)
    _overdue(store, other, "شغل غيري", NOW - 3600)
    result = _run(store, uid)
    assert result["promises_tracked"] is True
    assert result["counts"]["promises"] == 1
    assert result["promises"] == [{
        "title": "اتصل بأمي", "title_truncated": False,
        "status": "pending", "due_at": NOW - 3600,
    }]
    blob = json.dumps(result, ensure_ascii=False)
    assert "شغل غيري" not in blob
    for leaked in ("occurrence_key", "task_id", "user_id",
                   "missed:", "idempotency"):
        assert leaked not in blob
    # Foreign owner sees only their own missed promise.
    foreign = _run(store, other)
    assert foreign["counts"]["promises"] == 1
    assert foreign["promises"][0]["title"] == "شغل غيري"


def test_acknowledged_and_snoozed_prompts_stay_hidden(tmp_path):
    store, uid, _other = _store(tmp_path)
    _overdue(store, uid, "وعد مؤكد", NOW - 7200)
    _overdue(store, uid, "وعد مؤجل", NOW - 3600)
    _overdue(store, uid, "وعد ظاهر", NOW - 1800)
    items = {i["title"]: i for i in store.list_missed_promises(uid, NOW)}
    store.acknowledge_missed_promise(uid, items["وعد مؤكد"]["id"], NOW)
    store.snooze_missed_promise(uid, items["وعد مؤجل"]["id"], 30, NOW)
    result = _run(store, uid)
    assert [p["title"] for p in result["promises"]] == ["وعد ظاهر"]
    assert result["counts"]["promises"] == 1
    # The read itself acknowledged/snoozed/completed nothing.
    again = _run(store, uid)
    assert again["promises"] == result["promises"]
    assert store.list_tasks(uid, now=NOW)


def test_window_limit_and_truncation(tmp_path):
    store, uid, _other = _store(tmp_path)
    _overdue(store, uid, "قديم برا النافذة", NOW - 40 * 86_400)
    for index in range(3):
        _overdue(store, uid, f"فات {index}", NOW - 3600 - index)
    result = _run(store, uid, {"days": 7, "limit": 2})
    assert result["counts"]["promises"] == 3
    assert len(result["promises"]) == 2
    assert result["truncated"] is True
    wide = _run(store, uid, {"days": 90, "limit": 50})
    assert wide["counts"]["promises"] == 4
    assert wide["truncated"] is False


def test_empty_window_is_honest(tmp_path):
    store, uid, _other = _store(tmp_path)
    result = _run(store, uid)
    assert result["promises"] == []
    assert result["counts"] == {"tasks": 0, "reminders": 0,
                                 "promises": 0}
    assert result["promises_tracked"] is True
    assert result["truncated"] is False
    assert result["live"] is False
    assert result["external_delivery"] is False
