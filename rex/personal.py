"""Deterministic, read-only personal briefs built from the current user's data."""
from __future__ import annotations

import time
from typing import Any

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

    proactive: list[dict[str, Any]] = []
    for row in tasks:
        if row["status"] == "pending" and row["due_at"] < now:
            proactive.append({
                "kind": "overdue_task", "reference_id": row["id"],
                "text": f"مهمة متأخرة: {row['title']} — راجعها الآن.",
            })
    for row in goals:
        if row["status"] == "active" and row["target_at"] is not None and row["target_at"] <= now + week:
            proactive.append({
                "kind": "goal_due", "reference_id": row["id"],
                "text": f"هدف قريب: {row['title']} — حدّث تقدمه.",
            })
    for row in reminder_items:
        if row["due_at"] <= now:
            proactive.append({
                "kind": "reminder", "reference_id": row["id"],
                "text": f"تذكير مستحق: {row['title']}.",
            })
    for row in long_tasks:
        if row["status"] == "paused":
            proactive.append({
                "kind": "paused_long_task", "reference_id": row["id"],
                "text": f"مهمة طويلة متوقفة: {row['title']} — تقدر تستأنفها.",
            })
    proactive = proactive[:20]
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
