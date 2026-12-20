import copy
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.store import LongTaskError, Store, StoreError

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_tool_api_read_write_approval_and_exact_payload(tmp_path):
    app = create_app(tmp_path / "tools.db", clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "tool-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}

        def write(path, **kwargs):
            return client.post(path, headers=headers, **kwargs)

        catalog = client.get("/api/tools").json()["items"]
        # Intentional contract: 111 tools (41 read, 70 approval-gated write).
        assert len(catalog) == 111
        kinds = [item["kind"] for item in catalog]
        assert kinds.count("read") == 41
        assert kinds.count("write") == 70
        by_id = {item["id"]: item["kind"] for item in catalog}
        assert len(by_id) == 111
        for tool_id, kind in {
            "memory.search": "read",
            "file.search": "read",
            "reminder.parse": "read",
            "task.create": "write",
            "goal.create": "write",
            "goal.complete": "write",
            "calendar.create": "write",
        }.items():
            assert by_id[tool_id] == kind
        assert write("/api/memories", json={"key": "language", "value": "العربية"}).status_code == 201
        read = write(
            "/api/tools/execute",
            json={"tool": "memory.search", "arguments": {"query": "language"}},
        )
        assert read.status_code == 200
        assert read.json()["result"]["items"][0]["value"] == "العربية"
        assert read.json()["live"] is False and read.json()["external_action"] is False

        arguments = {"title": "task from approved tool", "due_at": NOW + 100}
        prepared = write("/api/tools/execute", json={"tool": "task.create", "arguments": arguments})
        assert prepared.status_code == 202
        approval = prepared.json()["approval"]
        repeated = write("/api/tools/execute", json={"tool": "task.create", "arguments": arguments})
        assert repeated.status_code == 202
        assert repeated.json()["approval"]["id"] == approval["id"]
        assert client.get("/api/tasks").json()["items"] == []
        assert write(f"/api/approvals/{approval['id']}/approve").status_code == 200
        changed = write(
            "/api/tools/execute",
            json={
                "tool": "task.create",
                "arguments": {"title": "changed", "due_at": NOW + 100},
                "approval_id": approval["id"],
            },
        )
        assert changed.status_code == 409 and changed.json()["code"] == "payload_changed"
        assert client.get("/api/tasks").json()["items"] == []

        fresh = write("/api/tools/execute", json={"tool": "task.create", "arguments": arguments})
        fresh_approval = fresh.json()["approval"]
        write(f"/api/approvals/{fresh_approval['id']}/approve")
        executed = write(
            "/api/tools/execute",
            json={
                "tool": "task.create", "arguments": arguments,
                "approval_id": fresh_approval["id"],
            },
        )
        assert executed.status_code == 200
        assert executed.json()["simulation"] is False
        assert executed.json()["executed"] is True
        assert executed.json()["external_action"] is False
        assert len(client.get("/api/tasks").json()["items"]) == 1
        duplicate = write(
            "/api/tools/execute",
            json={
                "tool": "task.create", "arguments": arguments,
                "approval_id": fresh_approval["id"],
            },
        )
        assert duplicate.status_code == 409
        assert client.get("/api/audit").json()["verified"] is True


def test_failed_local_write_rolls_back_mutation_and_approval_use(tmp_path):
    app = create_app(tmp_path / "tool-rollback.db", clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "tool-rollback", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        arguments = {
            "title": "invalid recurrence", "due_at": NOW + 100, "recurrence": "sometimes"
        }
        prepared = client.post(
            "/api/tools/execute", headers=headers,
            json={"tool": "task.create", "arguments": arguments},
        ).json()["approval"]
        client.post(f"/api/approvals/{prepared['id']}/approve", headers=headers)
        failed = client.post(
            "/api/tools/execute", headers=headers,
            json={
                "tool": "task.create", "arguments": arguments,
                "approval_id": prepared["id"],
            },
        )
        assert failed.status_code == 400
        assert client.get("/api/tasks").json()["items"] == []
        approvals = client.get("/api/approvals").json()["items"]
        assert next(row for row in approvals if row["id"] == prepared["id"])["status"] == "approved"


def test_goal_complete_and_reminder_parse_tools(tmp_path):
    app = create_app(tmp_path / "other-tools.db", clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "other-tools", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": auth["csrf"]}
        goal = client.post(
            "/api/goals", headers=headers, json={"title": "goal tool"}
        ).json()["item"]
        parsed = client.post(
            "/api/tools/execute", headers=headers,
            json={"tool": "reminder.parse", "arguments": {"text": "ذكّرني بعد ساعتين اشرب مي"}},
        )
        assert parsed.status_code == 200
        assert parsed.json()["result"]["reminder"]["title"] == "اشرب مي"
        assert client.get("/api/tasks").json()["items"] == []
        prepared = client.post(
            "/api/tools/execute", headers=headers,
            json={"tool": "goal.complete", "arguments": {"goal_id": goal["id"]}},
        ).json()["approval"]
        client.post(f"/api/approvals/{prepared['id']}/approve", headers=headers)
        completed = client.post(
            "/api/tools/execute", headers=headers,
            json={
                "tool": "goal.complete", "arguments": {"goal_id": goal["id"]},
                "approval_id": prepared["id"],
            },
        )
        assert completed.status_code == 200
        assert completed.json()["result"]["result"]["status"] == "completed"
        assert client.get(f"/api/goals/{goal['id']}").json()["item"]["status"] == "completed"


def test_file_tool_references_are_remapped_on_restore(tmp_path):
    source = Store(tmp_path / "file-tool-source.db")
    auth = make_user(source, "file-tool-source")
    owned = source.add_file(auth["id"], "notes.txt", "text/plain", "العربية", now=NOW)
    task = source.create_long_task(auth["id"], "file tool", ["search"], now=NOW)
    source.attach_long_task_tool(
        auth["id"], task["id"], 0, "file.search",
        {"query": "العربية", "file_id": owned["id"]}, NOW + 1,
    )
    source.start_long_task(auth["id"], task["id"], NOW + 2)
    source.advance_long_task(auth["id"], task["id"], NOW + 3)
    backup = source.export_data(auth["id"], NOW + 4)

    target = Store(tmp_path / "file-tool-target.db")
    target_auth = make_user(target, "file-tool-target")
    target.restore_data(target_auth["id"], backup, NOW + 5)
    restored_file = target.list_files(target_auth["id"])[0]
    restored_task = target.list_long_tasks(target_auth["id"])[0]
    restored_tool = target.list_long_task_tools(target_auth["id"], restored_task["id"])[0]
    assert restored_file["id"] != owned["id"]
    assert restored_tool["arguments"]["file_id"] == restored_file["id"]
    assert restored_tool["result"]["result"]["items"][0]["id"] == restored_file["id"]


def test_long_task_read_tool_is_durable_and_backup_validated(tmp_path):
    path = tmp_path / "long-tool.db"
    store = Store(path)
    auth = make_user(store, "long-tool")
    store.save_memory(auth["id"], "language", "العربية", now=NOW)
    task = store.create_long_task(auth["id"], "durable tool", ["find", "finish"], now=NOW)
    with pytest.raises(LongTaskError) as write_tool:
        store.attach_long_task_tool(
            auth["id"], task["id"], 0, "task.create",
            {"title": "not allowed", "due_at": NOW + 1}, NOW + 1,
        )
    assert write_tool.value.code == "attach_not_allowed"
    attached = store.attach_long_task_tool(
        auth["id"], task["id"], 0, "memory.search", {"query": "language"}, NOW + 1
    )
    assert attached["status"] == "pending"
    store.start_long_task(auth["id"], task["id"], NOW + 2)
    first = store.advance_long_task(auth["id"], task["id"], NOW + 3)
    assert first["executed"] is True and first["simulation"] is False
    assert first["tool_result"]["result"]["items"][0]["value"] == "العربية"
    assert store.list_long_task_tools(auth["id"], task["id"])[0]["status"] == "completed"
    store.pause_long_task(auth["id"], task["id"], NOW + 4)
    store.start_long_task(auth["id"], task["id"], NOW + 5)
    second = store.advance_long_task(auth["id"], task["id"], NOW + 6)
    assert second["task"]["status"] == "completed"
    assert store.db.execute("SELECT count(*) FROM long_task_effects").fetchone()[0] == 2

    backup = store.export_data(auth["id"], NOW + 7)
    assert backup["long_tasks"][0]["tools"][0]["status"] == "completed"
    target = Store(tmp_path / "long-tool-target.db")
    target_auth = make_user(target, "long-tool-target")
    target.save_memory(target_auth["id"], "language", "العربية", now=NOW)
    assert target.restore_data(target_auth["id"], backup, NOW + 8)["long_tasks"] == 1
    restored = target.list_long_tasks(target_auth["id"])[0]
    tools = target.list_long_task_tools(target_auth["id"], restored["id"])
    assert tools[0]["result"]["tool"] == "memory.search"
    tampered = copy.deepcopy(backup)
    tampered["long_tasks"][0]["tools"][0]["tool"] = "task.create"
    with pytest.raises(StoreError):
        target.restore_data(target_auth["id"], tampered, NOW + 9)


def test_long_task_tool_api_is_owner_scoped_and_csrf_protected(tmp_path):
    app = create_app(tmp_path / "long-tool-api.db", clock=lambda: NOW)
    with TestClient(app) as client:
        first = client.post(
            "/api/auth/signup", json={"name": "long-tool-api", "password": "synthetic-password"}
        ).json()
        headers = {"X-Rex-CSRF": first["csrf"]}
        created = client.post(
            "/api/long-tasks", headers=headers,
            json={"title": "private", "steps": ["one"]},
        ).json()["item"]
        assert client.post(
            f"/api/long-tasks/{created['id']}/tools",
            json={"step_index": 0, "tool": "memory.search", "arguments": {"query": "x"}},
        ).status_code == 403
        attached = client.post(
            f"/api/long-tasks/{created['id']}/tools", headers=headers,
            json={"step_index": 0, "tool": "memory.search", "arguments": {"query": "x"}},
        )
        assert attached.status_code == 201
        other = client.post(
            "/api/auth/signup", json={"name": "other-tool-api", "password": "synthetic-password"}
        ).json()
        other_headers = {"X-Rex-CSRF": other["csrf"]}
        assert client.get(
            f"/api/long-tasks/{created['id']}/tools", headers=other_headers
        ).status_code == 404
        assert client.post(
            f"/api/long-tasks/{created['id']}/tools", headers=other_headers,
            json={"step_index": 0, "tool": "memory.search", "arguments": {"query": "x"}},
        ).status_code == 404
