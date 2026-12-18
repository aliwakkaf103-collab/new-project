"""Deterministic, read-only personal briefs built from the current user's data."""
from __future__ import annotations

import time
from typing import Any

from .missed_promises import MISSED_PROMISE_SNOOZE_OPTIONS
from .service import local_iso
from .store import Store


def _section(title: str, items: list[dict[str, Any]], warning: str) -> dict[str, Any]:
    return {
        "title": title,
        "items": items[:20],
        "status": "ok" if items else "empty",
        "completeness": "local_user_data",
        "mode": "local_user_data",
        "live": False,
        "data_only": True,
        "warning": warning,
    }


def build_local_brief(store: Store, user_id: str, now: float | None = None) -> dict[str, Any]:
    """Build a bounded brief without mutations, network access, or external actions."""
    now = time.time() if now is None else now
    week = 7 * 24 * 60 * 60
    goals = store.list_goals(user_id)
    tasks = store.list_tasks(user_id)
    notifications = store.list_notifications(user_id)
    long_tasks = store.list_long_tasks(user_id)
    files = store.list_files(user_id)

    goal_items = [
        {
            "id": row["id"], "title": row["title"], "status": row["status"],
            "progress": row["progress"],
            "target_local": local_iso(row["target_at"]) if row["target_at"] is not None else None,
        }
        for row in goals if row["status"] == "active"
    ]
    task_items = [
        {
            "id": row["id"], "title": row["title"], "status": row["status"],
            "due_at": row["due_at"], "due_local": local_iso(row["due_at"], row.get("timezone", "Asia/Damascus")),
        }
        for row in tasks
        if row["status"] == "pending" and row["due_at"] <= now + week
    ]
    reminder_items = [
        {
            "id": row["id"], "title": row["title"], "status": row["status"],
            "due_at": row["due_at"], "due_local": local_iso(row["due_at"]),
        }
        for row in notifications
        if row["status"] in {"unread", "snoozed"} and row["due_at"] <= now + 24 * 60 * 60
        and (row["status"] != "snoozed" or (row.get("snoozed_until") or 0) <= now)
    ]
    long_items = [
        {
            "id": row["id"], "title": row["title"], "status": row["status"],
            "current_step": row["current_step"], "total_steps": len(row["steps"]),
        }
        for row in long_tasks if row["status"] in {"pending", "running", "paused"}
    ]
    file_items = [
        {
            "id": row["id"], "name": row["name"], "format": row["format"] or "text",
            "size_bytes": row["size_bytes"], "safety_status": row["safety_status"],
        }
        for row in files[:5]
    ]
    sections = [
        _section("أهدافي", goal_items, "أهداف نشطة محفوظة محلياً لهذا المستخدم."),
        _section("مهامي القادمة", task_items, "المهام خلال سبعة أيام، بما فيها المتأخرة."),
        _section("تذكيراتي", reminder_items, "تذكيرات محلية مستحقة أو مستحقة خلال يوم."),
        _section("مهامي الطويلة", long_items, "حالة المهام الطويلة القابلة للاستئناف."),
        _section("ملفاتي الأخيرة", file_items, "بيانات الملفات فقط؛ لم يُستخرج نص جديد لهذا الملخص."),
    ]

    # Occurrence-backed prompts replace the old independent task/reminder
    # prompts, preventing one commitment from appearing twice.  Fetch only
    # visible prompts so acknowledged/snoozed rows do not consume page slots.
    missed_page = store.missed_promise_page(
        user_id, now, visible_only=True, limit=20
    )
    missed_proactive: list[dict[str, Any]] = []
    for item in missed_page["items"]:
        legacy_kind = "reminder" if item["notification_id"] is not None else "overdue_task"
        missed_proactive.append({
            "kind": legacy_kind,
            "prompt_kind": "missed_promise",
            "missed_promise": True,
            "overdue": True,
            "promise_id": item["id"],
            "reference_id": item["source_id"],
            "task_id": item["task_id"],
            "occurrence_key": item["occurrence_key"],
            "due_at": item["due_at"],
            "status": item["status"],
            "text": (
                f"تذكير مستحق: {item['title']}."
                if legacy_kind == "reminder"
                else f"مهمة متأخرة: {item['title']} — راجعها الآن."
            ),
            "actions": ["acknowledge", "snooze"],
            "snooze_options": list(MISSED_PROMISE_SNOOZE_OPTIONS),
            "external_action": False,
            "external_delivery": False,
            "data_only": True,
            "live": False,
        })
    goal_proactive = [
        {
            "kind": "goal_due", "reference_id": row["id"],
            "text": f"هدف قريب: {row['title']} — حدّث تقدمه.",
        }
        for row in goals
        if row["status"] == "active" and row["target_at"] is not None
        and row["target_at"] <= now + week
    ]
    paused_proactive = [
        {
            "kind": "paused_long_task", "reference_id": row["id"],
            "text": f"مهمة طويلة متوقفة: {row['title']} — تقدر تستأنفها.",
        }
        for row in long_tasks if row["status"] == "paused"
    ]
    # Round-robin the bounded groups so a large missed-promise backlog cannot
    # starve goal or paused-task prompts from the established 20-item cap.
    groups = (missed_proactive, goal_proactive, paused_proactive)
    positions = [0, 0, 0]
    proactive: list[dict[str, Any]] = []
    while len(proactive) < 20:
        added = False
        for index, group in enumerate(groups):
            if positions[index] < len(group):
                proactive.append(group[positions[index]])
                positions[index] += 1
                added = True
                if len(proactive) == 20:
                    break
        if not added:
            break
    return {
        "mode": "local_mock",
        "live": False,
        "generated_at": local_iso(now),
        "completeness": "local_only",
        "sections": sections,
        "proactive": proactive,
        "data_only": True,
        "non_actions": [
            "الملخص مبني فقط على بيانات هذا المستخدم المحلية.",
            "لم يتم الاتصال بحساب حقيقي أو إرسال إجراء خارجي.",
            "لا يوجد نموذج حي؛ هذه توصيات محلية محددة مسبقاً من الحالة المحفوظة.",
        ],
    }


def local_brief_text(brief: dict[str, Any]) -> str:
    lines = ["ملخصك الشخصي المحلي:"]
    if brief["proactive"]:
        lines.extend(f"• {item['text']}" for item in brief["proactive"])
    else:
        lines.append("• ما في إجراءات مستعجلة هلق. أضف هدفاً أو مهمة عند الحاجة.")
    lines.append("• كل شيء محلي ولم يتم تنفيذ أي إجراء خارجي.")
    return "\n".join(lines)


__all__ = ["build_local_brief", "local_brief_text"]
