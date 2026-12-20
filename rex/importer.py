"""Bounded, offline JSON/JSONL import preview and confirmed local apply."""
from __future__ import annotations

import json
import math
import secrets
import time
from collections import Counter
from typing import Any

from .provenance import ProvenanceError, identity
from .scheduling import DEFAULT_TIMEZONE

MAX_IMPORT_CONTENT_BYTES = 1_000_000
MAX_IMPORT_ITEMS = 200
MAX_IMPORT_BATCH_ITEMS = 200
_MAX_REPEAT_MINUTES = 7 * 24 * 60


def _error(message: str, code: str = "invalid_import") -> ProvenanceError:
    return ProvenanceError(message, code)


def _text(value: Any, label: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise _error(f"invalid {label}")
    result = value.strip()
    if not result or len(result) > maximum or "\x00" in result:
        raise _error(f"invalid {label}")
    return result


def _number(value: Any, label: str, *, minimum: float | None = None, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise _error(f"invalid {label}")
    result = float(value)
    if minimum is not None and result < minimum or maximum is not None and result > maximum:
        raise _error(f"invalid {label}")
    return result


def _integer(value: Any, label: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise _error(f"invalid {label}")
    return value


def _check_keys(item: dict[str, Any], allowed: set[str]) -> None:
    if any(key not in allowed for key in item):
        raise _error("unsupported import field")


def _items_from_json(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict) and ("memories" in raw or "tasks" in raw):
        items = []
        for kind in ("memories", "tasks"):
            values = raw.get(kind, [])
            if not isinstance(values, list):
                raise _error(f"invalid {kind} section")
            for value in values:
                if not isinstance(value, dict):
                    raise _error("invalid import item")
                items.append({**value, "type": "memory" if kind == "memories" else "task"})
    elif isinstance(raw, dict) and isinstance(raw.get("items"), list):
        items = raw["items"]
    elif isinstance(raw, dict):
        items = [raw]
    else:
        raise _error("import must be an object or array")
    if len(items) > MAX_IMPORT_ITEMS or any(not isinstance(item, dict) for item in items):
        raise _error("invalid import item count or shape")
    return items


def parse_import(content: str, format_name: str) -> list[dict[str, Any]]:
    """Parse open JSON/JSONL without changing any Arabic string content."""
    if not isinstance(content, str) or not content.strip():
        raise _error("import content is required")
    if len(content.encode("utf-8")) > MAX_IMPORT_CONTENT_BYTES:
        raise _error("import content exceeds the safety bound")
    if format_name not in {"json", "jsonl"}:
        raise _error("import format must be json or jsonl")
    try:
        if format_name == "json":
            return _items_from_json(json.loads(content))
        items = []
        for line in content.splitlines():
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise _error("JSONL rows must be objects")
            items.append(value)
        if len(items) > MAX_IMPORT_ITEMS:
            raise _error("import item limit exceeded")
        return items
    except (json.JSONDecodeError, TypeError) as exc:
        raise _error("invalid JSON import") from exc


def _kind(item: dict[str, Any]) -> str:
    raw = item.get("type", item.get("kind"))
    if raw is not None and not isinstance(raw, str):
        raise _error("import item type is required")
    if raw in {"memory", "memories"}:
        return "memory"
    if raw in {"task", "tasks"}:
        return "task"
    if raw is None and "value" in item and ("key" in item or "memory_key" in item):
        return "memory"
    if raw is None and "title" in item and "due_at" in item:
        return "task"
    raise _error("import item type is required")


def _memory(item: dict[str, Any], now: float) -> dict[str, Any]:
    _check_keys(item, {
        "type", "kind", "key", "memory_key", "value", "source", "confidence",
        "category", "person", "source_turn", "origin", "consent", "confirmed_at",
        "created_at", "updated_at", "revision", "review_reason",
    })
    key = _text(item.get("key", item.get("memory_key")), "memory key", 120)
    value = _text(item.get("value"), "memory value", 10_000)
    source = _text(item.get("source", "import"), "memory source", 200)
    confidence = _number(item.get("confidence", 1), "memory confidence", minimum=0, maximum=1)
    category = _text(item.get("category", "fact"), "memory category", 80)
    person = item.get("person")
    if person is not None:
        person = _text(person, "memory person", 120)
    source_turn = item.get("source_turn")
    if source_turn is not None:
        source_turn = _text(source_turn, "memory source turn", 200)
    consent = item.get("consent", False)
    if not isinstance(consent, bool):
        raise _error("invalid memory consent")
    confirmed_at = item.get("confirmed_at")
    if confirmed_at is None and consent:
        confirmed_at = now
    if confirmed_at is not None:
        confirmed_at = _number(confirmed_at, "memory confirmation time", minimum=0)
    return {
        "key": key, "value": value, "source": source, "confidence": confidence,
        "category": category, "person": person, "source_turn": source_turn,
        "origin": "imported", "consent": consent, "confirmed_at": confirmed_at,
    }


def _task(item: dict[str, Any], now: float) -> dict[str, Any]:
    _check_keys(item, {
        "type", "kind", "id", "title", "due_at", "status", "repeat_minutes",
        "recurrence", "timezone", "recurrence_anchor", "created_at", "updated_at",
        "last_fired_at", "list_name", "priority", "position", "idempotency_key",
        "completed_at", "review_reason", "occurrences",
    })
    if item.get("status", "pending") != "pending":
        raise _error("only pending tasks can be imported")
    if item.get("occurrences"):
        raise _error("occurrence import is not supported")
    title = _text(item.get("title"), "task title", 500)
    raw_due = item.get("due_at")
    if isinstance(raw_due, bool) or not isinstance(raw_due, (str, int, float)):
        raise _error("invalid task due_at")
    try:
        from .service import parse_datetime
        due_at = parse_datetime(raw_due, now)
    except Exception as exc:
        raise _error("invalid task due_at") from exc
    if not math.isfinite(due_at):
        raise _error("invalid task due_at")
    repeat = _integer(item.get("repeat_minutes", 0), "task repeat", minimum=0, maximum=_MAX_REPEAT_MINUTES)
    recurrence = item.get("recurrence")
    if recurrence is not None and (not isinstance(recurrence, str) or len(recurrence) > 30):
        raise _error("invalid task recurrence")
    timezone_name = _text(item.get("timezone", DEFAULT_TIMEZONE), "task timezone", 100)
    list_name = _text(item.get("list_name", "personal"), "task list", 80)
    priority = _integer(item.get("priority", 0), "task priority", minimum=-100, maximum=100)
    position = item.get("position")
    if position is not None:
        position = _integer(position, "task position", minimum=0, maximum=1_000_000)
    idempotency_key = item.get("idempotency_key")
    if idempotency_key is not None:
        idempotency_key = _text(idempotency_key, "task idempotency key", 200)
    return {
        "title": title, "due_at": due_at, "repeat_minutes": repeat,
        "recurrence": recurrence, "timezone": timezone_name, "list_name": list_name,
        "priority": priority, "position": position, "idempotency_key": idempotency_key,
    }


def _normalise(item: dict[str, Any], index: int, now: float) -> dict[str, Any]:
    try:
        kind = _kind(item)
        data = _memory(item, now) if kind == "memory" else _task(item, now)
        return {"index": index, "type": kind, "item": data}
    except ProvenanceError as exc:
        return {"index": index, "type": item.get("type", item.get("kind", "unknown")), "action": "invalid", "error": str(exc)}


def _memory_identity(item: dict[str, Any]) -> str:
    return "memory:" + identity(item["key"])


def _task_identity(item: dict[str, Any]) -> str:
    return f"task:{identity(item['title'])}:{float(item['due_at']):.6f}"


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _memory_comparison(item: dict[str, Any]) -> dict[str, Any]:
    return {
        key: item.get(key) for key in (
            "key", "value", "source", "confidence", "category", "person", "source_turn", "consent"
        )
    }


def _task_comparison(item: dict[str, Any]) -> dict[str, Any]:
    return {
        key: item.get(key) for key in (
            "title", "due_at", "repeat_minutes", "recurrence", "timezone", "list_name",
            "priority", "idempotency_key",
        )
    }


def _existing_memory(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": row["memory_key"], "value": row["value"], "source": row["source"],
        "confidence": row["confidence"], "category": row["category"], "person": row["person"],
        "source_turn": row["source_turn"], "consent": row["consent"],
    }


def _existing_task(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row.get(key) for key in (
        "title", "due_at", "repeat_minutes", "recurrence", "timezone", "list_name",
        "priority", "idempotency_key",
    )}


class ImportMixin:
    """Store methods for previewing and applying a bounded local import."""

    def preview_import(
        self, user_id: str, content: str, format_name: str = "json",
        now: float | None = None,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        raw_items = parse_import(content, format_name)
        existing_memories = {identity(row["memory_key"]): row for row in self.list_memories(user_id)}
        existing_tasks = self.list_tasks(user_id)
        existing_by_title = {_task_identity(_existing_task(row)): row for row in existing_tasks}
        existing_by_key = {
            identity(row["idempotency_key"]): row for row in existing_tasks if row.get("idempotency_key")
        }
        actions: list[dict[str, Any]] = []
        seen: dict[str, dict[str, Any]] = {}
        for index, raw in enumerate(raw_items):
            normalised = _normalise(raw, index, now)
            if normalised.get("action") == "invalid":
                actions.append(normalised)
                continue
            kind = normalised["type"]
            data = normalised["item"]
            identity_key = _memory_identity(data) if kind == "memory" else _task_identity(data)
            if identity_key in seen:
                previous = seen[identity_key]
                action = "duplicate" if _canonical(previous["item"]) == _canonical(data) else "conflict"
                actions.append({
                    "index": index, "type": kind, "action": action, "item": data,
                    "identity": identity_key,
                    "reason": "identical incoming item" if action == "duplicate" else "incoming identity conflict",
                })
                continue
            action: dict[str, Any] = {
                "index": index, "type": kind, "item": data, "identity": identity_key,
            }
            if kind == "memory":
                existing = existing_memories.get(identity(data["key"]))
                if existing is None:
                    action["action"] = "create" if data["consent"] else "blocked"
                    if not data["consent"]:
                        action["reason"] = "explicit memory consent is required"
                elif _memory_comparison(_existing_memory(existing)) == _memory_comparison(data):
                    action["action"] = "skip"
                    action["reason"] = "identical existing memory"
                else:
                    action["action"] = "conflict"
                    action["reason"] = "existing memory differs; manual resolution required"
                    action["existing"] = _existing_memory(existing)
            else:
                existing = existing_by_title.get(identity_key)
                if data.get("idempotency_key"):
                    existing = existing or existing_by_key.get(identity(data["idempotency_key"]))
                if existing is None:
                    action["action"] = "create"
                elif _task_comparison(_existing_task(existing)) == _task_comparison(data):
                    action["action"] = "skip"
                    action["reason"] = "identical existing task"
                else:
                    action["action"] = "conflict"
                    action["reason"] = "existing task differs; manual resolution required"
                    action["existing"] = _existing_task(existing)
            seen[identity_key] = action
            actions.append(action)
        counts = Counter(action["action"] for action in actions)
        preview = {"items": actions, "counts": dict(sorted(counts.items()))}
        batch_id = secrets.token_urlsafe(12)
        with self.lock, self.db:
            self.db.execute(
                """
                INSERT INTO import_batches(id,user_id,preview_json,created_at,status)
                VALUES(?,?,?,?,'preview')
                """,
                (batch_id, user_id, _canonical(preview), now),
            )
            self._audit_locked(
                user_id, "import.previewed", {"batch_id": batch_id, "item_count": len(actions)}, now
            )
        return {
            "batch_id": batch_id, **preview, "mode": "local_mock", "live": False,
            "external_action": False,
        }

    def apply_import(
        self, user_id: str, batch_id: str, now: float | None = None, *, confirm: bool = False,
    ) -> dict[str, Any]:
        if confirm is not True:
            raise _error("confirmed import apply required", "confirmation_required")
        now = float(time.time() if now is None else now)
        with self.lock, self._tx():
            batch = self.db.execute(
                "SELECT * FROM import_batches WHERE id=? AND user_id=?", (batch_id, user_id)
            ).fetchone()
            if batch is None:
                raise _error("import batch not found", "not_found")
            if batch["status"] != "preview":
                raise _error("import batch was already applied", "import_already_applied")
            try:
                preview = json.loads(batch["preview_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise _error("invalid stored import preview") from exc
            actions = preview.get("items", [])
            if not isinstance(actions, list) or len(actions) > MAX_IMPORT_BATCH_ITEMS:
                raise _error("invalid stored import preview")
            created_memories = created_tasks = skipped = conflicts = 0
            existing_tasks = self.list_tasks(user_id)
            for action in actions:
                if not isinstance(action, dict) or action.get("action") != "create":
                    skipped += 1
                    continue
                kind = action.get("type")
                data = action.get("item")
                if kind == "memory" and isinstance(data, dict):
                    if self._memory_row_locked(user_id, data["key"]) is not None:
                        conflicts += 1
                        continue
                    self.save_memory(
                        user_id, data["key"], data["value"], data["source"], data["confidence"],
                        now, category=data["category"], person=data["person"],
                        source_turn=data["source_turn"], origin="imported", consent=True,
                        confirmed_at=data.get("confirmed_at") or now,
                        _audit_event="memory.imported", _manage_transaction=False,
                    )
                    created_memories += 1
                elif kind == "task" and isinstance(data, dict):
                    duplicate = any(
                        _task_identity(_existing_task(row)) == action.get("identity")
                        or (
                            data.get("idempotency_key") and row.get("idempotency_key")
                            and identity(row["idempotency_key"]) == identity(data["idempotency_key"])
                        )
                        for row in existing_tasks
                    )
                    if duplicate:
                        conflicts += 1
                        continue
                    created = self.create_task(
                        user_id, data["title"], data["due_at"], data["repeat_minutes"], now=now,
                        recurrence=data["recurrence"], timezone_name=data["timezone"],
                        list_name=data["list_name"], priority=data["priority"],
                        position=data["position"], idempotency_key=data["idempotency_key"],
                        _manage_transaction=False,
                    )
                    existing_tasks.append(created)
                    created_tasks += 1
                else:
                    skipped += 1
            self.db.execute(
                "UPDATE import_batches SET status='applied',applied_at=? WHERE id=? AND user_id=?",
                (now, batch_id, user_id),
            )
            self._audit_locked(
                user_id, "import.applied",
                {
                    "batch_id": batch_id, "created_memories": created_memories,
                    "created_tasks": created_tasks, "skipped": skipped, "conflicts": conflicts,
                },
                now,
            )
        return {
            "batch_id": batch_id, "applied": True, "created_memories": created_memories,
            "created_tasks": created_tasks, "skipped": skipped, "conflicts": conflicts,
            "mode": "local_mock", "live": False, "external_action": False,
        }


__all__ = [
    "MAX_IMPORT_CONTENT_BYTES", "MAX_IMPORT_ITEMS", "ImportMixin", "parse_import",
]
