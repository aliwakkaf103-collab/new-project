"""Regression tests for the D2 defect review fixes.

1. Chat completes a recurring task through its current occurrence; the series
   is never closed by a chat completion.
2. Courtesy phrases («مو مشكلة», «لا بأس», «لا تمام», «لا شكرا», "no problem")
   never trigger a clarification question and never mutate a saved memory,
   with conversation history both on and off.
3. «لا تنسى» is ordinary chat, not a negated-command no-op, and re-completing
   an already-completed goal reports the existing state instead of claiming a
   new action.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from rex.service import RexService
from rex.store import Store

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()

COURTESY_PHRASES = ["مو مشكلة", "لا بأس", "لا تمام", "لا شكرا", "no problem"]


def make_service(tmp_path, name, history=True):
    store = Store(tmp_path / f"{name}.db")
    user = store.create_user(name, "synthetic-password", now=NOW)
    if history:
        store.set_conversation_preferences(user["id"], True, 20, now=NOW)
    return store, user["id"], RexService(store, clock=lambda: NOW)


def test_recurring_task_completion_in_chat_is_occurrence_scoped(tmp_path):
    store, user_id, service = make_service(tmp_path, "recurring-complete")
    service.chat(user_id, "ذكّرني كل يوم اشرب مي")
    task = store.list_tasks(user_id)[0]
    assert task["status"] == "pending" and task["recurrence"] == "daily"
    original_due = task["due_at"]

    service.chat(user_id, "شو مهامي")
    completed = service.chat(user_id, "complete it")
    assert completed["followup"] is True
    assert completed["series_preserved"] is True
    assert "السلسلة مستمرة" in completed["text"]

    after = store.get_task(user_id, task["id"])
    assert after["status"] == "pending", "chat must not close a recurring series"
    assert float(after["due_at"]) > float(original_due), "series must advance"
    occurrences = store.list_task_occurrences(user_id, task["id"])
    statuses = sorted(item["status"] for item in occurrences)
    assert statuses == ["completed", "pending"]
    assert store.verify_audit(user_id)


def test_one_shot_task_completion_in_chat_still_resolves(tmp_path):
    store, user_id, service = make_service(tmp_path, "oneshot-complete")
    service.chat(user_id, "ذكّرني بعد ساعتين اشرب مي")
    task = store.list_tasks(user_id)[0]
    service.chat(user_id, "شو مهامي")
    completed = service.chat(user_id, "complete it")
    assert completed["task"]["status"] == "done"
    assert completed["series_preserved"] is False
    assert store.get_task(user_id, task["id"])["status"] == "done"


def test_courtesy_phrases_never_clarify_or_mutate(tmp_path):
    store, user_id, service = make_service(tmp_path, "courtesy-history-on")
    service.chat(user_id, "تذكر اللغة: العربية")
    before = store.list_memories(user_id)[0]["value"]
    for phrase in COURTESY_PHRASES:
        response = service.chat(user_id, phrase)
        assert response.get("clarification") is not True, phrase
        assert "اكتب التصحيح" not in response["text"], phrase
        assert store.list_memories(user_id)[0]["value"] == before, phrase
    assert len(store.list_memories(user_id)) == 1

    _, off_user, off_service = make_service(tmp_path, "courtesy-history-off", history=False)
    off_service.chat(off_user, "تذكر اللغة: العربية")
    for phrase in COURTESY_PHRASES:
        response = off_service.chat(off_user, phrase)
        assert response.get("clarification") is not True, phrase
        assert "اكتب التصحيح" not in response["text"], phrase
    assert off_service.store.list_memories(off_user)[0]["value"] == "العربية"


def test_genuine_corrections_still_apply(tmp_path):
    """The courtesy guard must not disable real corrections."""
    store, user_id, service = make_service(tmp_path, "genuine-correction")
    service.chat(user_id, "تذكر اللغة: العربية")
    corrected = service.chat(user_id, "لا، English")
    assert corrected["followup"] is True
    assert store.list_memories(user_id)[0]["value"] == "English"
    # A legacy single-token correction with a non-courtesy value still works.
    corrected_again = service.chat(user_id, "لا French")
    assert corrected_again["followup"] is True
    assert store.list_memories(user_id)[0]["value"] == "French"


def test_la_tunsa_is_ordinary_chat_not_a_negated_command(tmp_path):
    store, user_id, service = make_service(tmp_path, "la-tunsa")
    service.chat(user_id, "هدفي: تعلم العربية")
    response = service.chat(user_id, "لا تنسى")
    assert response.get("negated_action") is None
    assert "لم أنفذ" not in response["text"]
    assert response.get("clarification") is not True
    # No state changed: the goal stays active and nothing was deleted.
    assert store.list_goals(user_id)[0]["status"] == "active"
    # Genuine prohibitions remain safe no-ops.
    prohibited = service.chat(user_id, "لا تحذف الهدف")
    assert prohibited["changed"] is False
    assert prohibited["negated_action"] == "delete"
    assert store.list_goals(user_id)[0]["status"] == "active"


def test_goal_completion_wording_is_idempotent(tmp_path):
    store, user_id, service = make_service(tmp_path, "goal-idempotent")
    service.chat(user_id, "هدفي: تعلم العربية")
    first = service.chat(user_id, "أنجزها")
    assert "أنجزت" in first["text"]
    second = service.chat(user_id, "أنجزها")
    assert second.get("already_completed") is True
    assert "من مكتمل من قبل" in second["text"]
    assert "أنجزت" not in second["text"]
    # Direct named command reports the same honest state.
    direct = service.chat(user_id, "انجز هدف تعلم العربية")
    assert direct.get("already_completed") is True
    assert "من مكتمل من قبل" in direct["text"]
    assert store.list_goals(user_id)[0]["status"] == "completed"
