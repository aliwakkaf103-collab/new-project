"""Synthetic + real-SQLite tests for the read-only file.summarise tool.

Gap: the deterministic extractive summary existed only through the
API, so a chat request to summarise one owned file («لخّص ملف كذا»)
had no executor and was rejected in local review. The tool resolves
exactly one owned file, bounds every projected list/text (the
summariser's figure/recommendation lists are unbounded), and never
leaks the source hash or user id, deletes, retains, or executes
instructions inside the file.
"""
import pytest

from rex.model_brain import READ_TOOLS, SYRIAN_SYSTEM_PROMPT
from rex.store import Store
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0
BODY = (
    "المشروع بيبدأ بشهر آذار. الميزانية الإجمالي: 5000 دولار. "
    "ينصح بمراجعة العقد قبل التوقيع. التأمين: 300 دولار. "
    "المبلغ: 4500 دولار. الإجمالي: 5200 دولار. "
    + " ".join(f"يجب تنفيذ الخطوة رقم {i} بعناية." for i in range(30))
)


class RecordingStore:
    def __init__(self):
        self.files = [
            {"id": "f1", "user_id": "u1", "name": "عقد الشغل.txt",
             "mime": "text/plain", "format": "text",
             "size_bytes": len(BODY.encode()), "created_at": NOW - 2000,
             "safety_status": "safe", "content": BODY,
             "sha256": "deadbeef", "content_encoding": "utf8"},
            {"id": "f2", "user_id": "u1", "name": "عقد الشغل النهائي.txt",
             "mime": "text/plain", "format": "text",
             "size_bytes": 5, "created_at": NOW - 1000,
             "safety_status": "safe", "content": "OTHER",
             "sha256": "cafe", "content_encoding": "utf8"},
        ]

    def get_file(self, user_id, file_id):
        if user_id != "u1":
            return None
        return next((r for r in self.files if r["id"] == file_id), None)

    def list_files(self, user_id):
        return list(self.files) if user_id == "u1" else []


def test_catalog_and_brain_wiring():
    assert "file.summarise" in READ_ONLY_TOOLS
    assert "file.summarise" not in WRITE_TOOLS
    assert "file.summarise" in READ_TOOLS
    assert READ_TOOLS == READ_ONLY_TOOLS
    entry = next(e for e in tool_catalog() if e["id"] == "file.summarise")
    assert entry["kind"] == "read"
    assert "file.summarise" in SYRIAN_SYSTEM_PROMPT


def test_normalize_defaults_and_fail_closed():
    tool, args = normalize_tool_call(
        "file.summarise", {"name": "عقد الشغل.txt"}, NOW)
    assert tool == "file.summarise"
    assert args == {"name": "عقد الشغل.txt", "max_items": 5,
                    "focus": None, "language": "auto"}
    for bad in (
        {}, {"name": "x", "user_id": "u2"}, {"name": "x", "confirm": True},
        {"name": "x", "max_items": 0}, {"name": "x", "max_items": 21},
        {"name": "x", "max_items": True}, {"name": "x", "query": "y"},
        {"file_id": "f1", "name": "x"}, {"name": "x", "delete": True},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("file.summarise", bad, NOW)


def test_summarise_projection_is_bounded_and_leak_free():
    store = RecordingStore()
    envelope = execute_local_tool(
        store, "u1", "file.summarise",
        {"name": "عقد الشغل.txt", "max_items": 3}, NOW)
    result = envelope["result"]
    assert envelope["live"] is False
    assert result["name"] == "عقد الشغل.txt"
    assert len(result["summary"]) == 3
    assert all(len(item["text"]) <= 500 for item in result["summary"])
    assert result["summary_length"]["requested"] == 3
    assert result["summary_length"]["truncated"] is True
    # Unbounded summariser lists are capped in the projection.
    assert len(result["recommendations"]) <= 20
    assert len(result["figures"]) <= 50
    assert result["possible_contradictions"], "conflicting totals flagged"
    assert result["instructions_executed"] is False
    assert result["data_only"] is True
    dumped = str(result)
    assert "deadbeef" not in dumped
    assert "u1" not in dumped
    assert "sha256" not in dumped
    # Nothing mutated: both files still there, content untouched.
    assert [f["id"] for f in store.files] == ["f1", "f2"]
    assert store.files[0]["content"] == BODY


def test_missing_ambiguous_and_foreign_fail_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "file.summarise",
                           {"name": "موجود؟.txt"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "file.summarise",
                           {"query": "عقد الشغل"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, "u2", "file.summarise",
                           {"file_id": "f1"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(store, "u2", "file.summarise",
                           {"name": "عقد الشغل.txt"}, NOW)


def test_real_sqlite_round_trip(tmp_path):
    store = Store(str(tmp_path / "rex.db"))
    user = store.create_user("owner", "correct horse battery", now=NOW)
    other = store.create_user("other", "correct horse battery", now=NOW)
    saved = store.add_file(
        user["id"], "ملاحظات.txt", "text/plain",
        "أول نقطة مهمة. ثاني نقطة أهم. يجب الحضور بكير.",
        now=NOW, format_name="text")
    envelope = execute_local_tool(
        store, user["id"], "file.summarise",
        {"name": "ملاحظات.txt", "max_items": 2}, NOW)
    result = envelope["result"]
    assert result["id"] == saved["id"]
    assert len(result["summary"]) == 2
    assert result["summary"][0]["citation"]
    assert user["id"] not in str(result)
    with pytest.raises(ToolError):
        execute_local_tool(store, other["id"], "file.summarise",
                           {"file_id": saved["id"]}, NOW)
    # Read-only: the file is still stored afterwards.
    assert store.get_file(user["id"], saved["id"]) is not None


def test_focus_weights_verbatim_passages_and_language_labels():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "file.summarise",
        {"name": "عقد الشغل.txt", "max_items": 2,
         "focus": "التأمين", "language": "en"}, NOW)["result"]
    assert result["focus_applied"] is True
    assert result["language"] == "en"
    assert result["labels"]["summary"] == "Summary"
    # Focused verbatim passage ranks first; nothing is generated.
    assert "التأمين" in result["summary"][0]["text"]
    assert all(item["text"] in BODY for item in result["summary"])
    arabic = execute_local_tool(
        store, "u1", "file.summarise",
        {"name": "عقد الشغل.txt", "max_items": 1,
         "language": "ar"}, NOW)["result"]
    assert arabic["labels"]["summary"] == "الملخص"
    assert arabic["focus_applied"] is False
    auto = execute_local_tool(
        store, "u1", "file.summarise",
        {"name": "عقد الشغل.txt", "max_items": 1}, NOW)["result"]
    assert auto["language"] == "ar"


def test_focus_and_language_fail_closed():
    for bad in (
        {"name": "x", "focus": ""}, {"name": "x", "focus": "a" * 201},
        {"name": "x", "focus": 3}, {"name": "x", "focus": "a\nb"},
        {"name": "x", "language": "fr"}, {"name": "x", "language": 1},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call("file.summarise", bad, NOW)
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u2", "file.summarise",
                           {"name": "عقد الشغل.txt", "focus": "التأمين"},
                           NOW)
    # A stated focus with no usable term fails closed rather than
    # silently returning an unfocused summary.
    for useless in ("a", "!!", "ب", "1 2"):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "file.summarise",
                               {"name": "عقد الشغل.txt",
                                "focus": useless}, NOW)


def test_repeated_focus_term_does_not_outweigh_distinct_topics():
    # Repeating one focus term must not outweigh a focus naming
    # several distinct topics: with de-duplication both passages
    # score one distinct term, so document order decides and the
    # earlier budget passage ranks first.
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "file.summarise",
        {"name": "عقد الشغل.txt", "max_items": 1,
         "focus": "التأمين التأمين التأمين الميزانية"}, NOW)["result"]
    assert "الميزانية" in result["summary"][0]["text"]


def test_unhashable_language_and_focus_cap_fail_closed():
    # Unhashable model JSON must raise ToolError, not TypeError.
    for bad_language in (["ar"], {"code": "ar"}):
        with pytest.raises(ToolError):
            normalize_tool_call(
                "file.summarise",
                {"name": "x", "language": bad_language}, NOW)
    store = RecordingStore()
    # More than 20 distinct focus terms fails closed instead of
    # silently ignoring the terms past the cap.
    many = " ".join(f"term{i:02d}" for i in range(21))
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "file.summarise",
                           {"name": "عقد الشغل.txt", "focus": many}, NOW)
    # A well-formed focus matching nothing reports focus_applied
    # False rather than claiming the summary was focused.
    result = execute_local_tool(
        store, "u1", "file.summarise",
        {"name": "عقد الشغل.txt", "max_items": 1,
         "focus": "zebraunicorn"}, NOW)["result"]
    assert result["focus_applied"] is False
    # Returned labels are a copy: mutating them must not poison
    # later summaries.
    result["labels"]["summary"] = "MUTATED"
    again = execute_local_tool(
        store, "u1", "file.summarise",
        {"name": "عقد الشغل.txt", "max_items": 1,
         "language": "en"}, NOW)["result"]
    assert again["labels"]["summary"] == "Summary"
