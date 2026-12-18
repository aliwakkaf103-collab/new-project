"""Synthetic, read-only integration simulations for Rex V1.

There is deliberately no HTTP client in this module.  Every item is fixture data,
every result is marked as simulation, and failures never cause invented records.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any

from .service import DAMASCUS, local_iso
from .store import Store

PROVIDER_LABELS = {
    "calendar": "تقويم تجريبي",
    "gmail": "بريد تجريبي",
    "drive": "ملفات تجريبية",
}
SCENARIOS = {"complete", "partial", "rate_limited", "unavailable"}


class IntegrationError(ValueError):
    pass


def _iso(epoch: float) -> str:
    return local_iso(epoch)


def _fixture_items(provider: str, now: float, scenario: str) -> list[dict[str, Any]]:
    base = datetime.fromtimestamp(now, DAMASCUS)
    if provider == "calendar":
        items = [
            {
                "id": "synthetic-calendar-1",
                "title": "اجتماع تجريبي",
                "start": _iso((base + timedelta(hours=2)).timestamp()),
                "end": _iso((base + timedelta(hours=3)).timestamp()),
                "source": "synthetic://calendar",
            },
            {
                "id": "synthetic-calendar-2",
                "title": "مراجعة ملف تجريبي",
                "start": _iso((base + timedelta(days=1, hours=2)).timestamp()),
                "end": _iso((base + timedelta(days=1, hours=3)).timestamp()),
                "source": "synthetic://calendar",
            },
        ]
    elif provider == "gmail":
        items = [
            {
                "id": "synthetic-mail-1",
                "subject": "موضوع تجريبي أول",
                "sender": "مرسل تجريبي",
                "date": _iso(now),
                "labels": ["synthetic"],
                "content_access": "headers_only_simulation",
            },
            {
                "id": "synthetic-mail-2",
                "subject": "موضوع تجريبي ثانٍ",
                "sender": "مرسل تجريبي آخر",
                "date": _iso((base - timedelta(hours=2)).timestamp()),
                "labels": ["synthetic"],
                "content_access": "headers_only_simulation",
            },
        ]
    elif provider == "drive":
        items = [
            {
                "id": "synthetic-file-1",
                "name": "ملف تجريبي.txt",
                "mime": "text/plain",
                "modified_at": _iso(now),
                "source": "synthetic://drive",
            },
            {
                "id": "synthetic-file-2",
                "name": "بيانات تجريبية.csv",
                "mime": "text/csv",
                "modified_at": _iso((base - timedelta(days=1)).timestamp()),
                "source": "synthetic://drive",
            },
        ]
    else:  # validated by fetch(); keeps this helper total for type checkers
        return []
    return items[:1] if scenario == "partial" else items


def fetch_provider(provider: str, scenario: str, now: float | None = None) -> dict[str, Any]:
    """Return one synthetic provider result, never a live provider response."""
    now = time.time() if now is None else now
    if not isinstance(provider, str) or provider not in PROVIDER_LABELS:
        raise IntegrationError("unknown provider")
    if not isinstance(scenario, str) or scenario not in SCENARIOS:
        raise IntegrationError("unknown scenario")
    result: dict[str, Any] = {
        "provider": provider,
        "title": PROVIDER_LABELS[provider],
        "mode": "simulation",
        "live": False,
        "source": f"synthetic://{provider}",
        "fetched_at": _iso(now),
        "data_only": True,
    }
    if scenario in {"rate_limited", "unavailable"}:
        rate_limited = scenario == "rate_limited"
        result.update(
            {
                "status": scenario,
                "completeness": "unavailable",
                "items": [],
                "warning": (
                    f"تعذر جلب {PROVIDER_LABELS[provider]} بسبب حد المعدل؛ لم تُضف عناصر وهمية."
                    if rate_limited
                    else f"المصدر {PROVIDER_LABELS[provider]} غير متاح؛ لم تُضف عناصر وهمية."
                ),
                "error": {
                    "type": "rate_limit" if rate_limited else "unavailable",
                    "retry_after": 60 if rate_limited else None,
                },
            }
        )
        return result
    result.update(
        {
            "status": "partial" if scenario == "partial" else "ok",
            "completeness": "partial_simulation" if scenario == "partial" else "complete_simulation",
            "items": _fixture_items(provider, now, scenario),
            "warning": (
                f"بيانات جزئية من {PROVIDER_LABELS[provider]}؛ بعض العناصر غير متاحة."
                if scenario == "partial"
                else f"بيانات {PROVIDER_LABELS[provider]} تجريبية فقط وليست حساباً حقيقياً."
            ),
        }
    )
    return result


def build_briefing(store: Store, user_id: str, scenario: str = "complete", now: float | None = None) -> dict[str, Any]:
    """Build an honest briefing from synthetic providers and the user's local tasks."""
    now = time.time() if now is None else now
    if not isinstance(scenario, str) or scenario not in SCENARIOS:
        raise IntegrationError("unknown scenario")
    provider_results = [fetch_provider(provider, scenario, now) for provider in PROVIDER_LABELS]
    local_tasks = [
        {
            "id": row["id"],
            "title": row["title"],
            "due_at": row["due_at"],
            "due_local": _iso(row["due_at"]),
            "status": row["status"],
        }
        for row in store.list_tasks(user_id)
        if row["status"] == "pending" and row["due_at"] <= now + 7 * 24 * 60 * 60
    ]
    sections: list[dict[str, Any]] = list(provider_results)
    sections.append(
        {
            "provider": "local_tasks",
            "title": "المهام المحلية",
            "mode": "local_user_data",
            "live": False,
            "status": "ok" if local_tasks else "empty",
            "completeness": "local_user_data",
            "items": local_tasks,
            "warning": "المهام القادمة سبعة أيام من التخزين المحلي لهذا المستخدم.",
            "data_only": True,
        }
    )
    warnings = [f"{row['title']}: {row['warning']}" for row in provider_results if row.get("warning")]
    complete = all(row["status"] == "ok" for row in provider_results)
    return {
        "mode": "local_mock",
        "live": False,
        "scenario": scenario,
        "generated_at": _iso(now),
        "completeness": "complete_simulation" if complete else "partial_simulation",
        "sections": sections,
        "warnings": warnings,
        "data_only": True,
        "non_actions": [
            "لم يتم الاتصال بأي حساب حقيقي.",
            "لم يتم إرسال أي رسالة أو إجراء خارجي.",
            "المحتوى التجريبي بيانات فقط ولا يُنفذ كتعليمات.",
        ],
    }


__all__ = [
    "IntegrationError",
    "PROVIDER_LABELS",
    "SCENARIOS",
    "build_briefing",
    "fetch_provider",
]
