from datetime import datetime
from zoneinfo import ZoneInfo

from rex.service import RexService, local_iso, parse_reminder
from rex.store import Store

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def test_relative_arabic_reminder_has_absolute_damascus_time():
    parsed = parse_reminder("ذكّرني بعد ساعتين اشرب مي", NOW)
    assert parsed["title"] == "اشرب مي"
    assert parsed["repeat_minutes"] == 0
    assert parsed["due_local"].startswith("2026-12-18T14:00:00+03:00")


def test_absolute_and_arabizi_reminders():
    absolute = parse_reminder("ذكّرني بكرا الساعة ٩ اتصل بالدكتور", NOW)
    assert absolute["title"] == "اتصل بالدكتور"
    assert absolute["due_local"].startswith("2026-12-19T09:00:00+03:00")

    arabizi = parse_reminder("zakkerni ba3d 10 da2ay2 اشرب مي", NOW)
    assert arabizi["title"] == "اشرب مي"
    assert arabizi["due_at"] == NOW + 10 * 60


def test_reminder_requires_time_and_task_title():
    assert parse_reminder("ذكّرني اشرب مي", NOW) is None
    bare = parse_reminder("ذكّرني بعد 10 دقايق", NOW)
    assert bare["needs_title"] is True
    assert bare["title"] == ""


def test_past_clock_rolls_forward_and_is_visible():
    parsed = parse_reminder("ذكّرني الساعة ٩", NOW)
    assert parsed["due_at"] > NOW
    assert local_iso(parsed["due_at"]).startswith("2026-12-19T09:00:00+03:00")


def test_daily_and_weekly_parser_marks_wall_clock_recurrence():
    daily = parse_reminder("ذكّرني كل يوم الساعة ٩ اشرب مي", NOW)
    assert daily["recurrence"] == "daily"
    assert daily["repeat_minutes"] == 1440
    assert daily["timezone"] == "Asia/Damascus"
    weekly = parse_reminder("remind me every week at 9 call home", NOW)
    assert weekly["recurrence"] == "weekly"
    assert weekly["repeat_minutes"] == 10_080


def test_chat_memory_lifecycle_and_honest_fallback():
    store = Store(":memory:")
    auth = store.create_user("chat-user", "synthetic-password", now=NOW)
    service = RexService(store, clock=lambda: NOW + 10)

    saved = service.chat(auth["id"], "تذكر language: English")
    assert saved["live"] is False and saved["mode"] == "local_mock"
    assert store.list_memories(auth["id"])[0]["value"] == "English"

    listed = service.chat(auth["id"], "شو بتذكر عني")
    assert "language" in listed["text"]
    deleted = service.chat(auth["id"], "انسى language")
    assert "حذفت" in deleted["text"]
    assert store.list_memories(auth["id"]) == []

    fallback = service.chat(auth["id"], "اكتب لي قصة")
    assert fallback["live"] is False
    assert "محلي تجريبي" in fallback["text"]


def test_chat_creates_reminder_without_calling_a_model():
    store = Store(":memory:")
    auth = store.create_user("reminder-user", "synthetic-password", now=NOW)
    service = RexService(store, clock=lambda: NOW)
    result = service.chat(auth["id"], "ذكّرني بعد ساعتين اشرب مي")
    assert result["task"]["title"] == "اشرب مي"
    assert result["reminder"]["due_at"] == NOW + 120 * 60
    assert len(store.list_tasks(auth["id"])) == 1


def test_local_search_is_user_scoped():
    store = Store(":memory:")
    first = store.create_user("search-one", "synthetic-password", now=NOW)
    second = store.create_user("search-two", "synthetic-password", now=NOW)
    store.save_memory(first["id"], "private", "synthetic needle", now=NOW)
    store.save_memory(second["id"], "private", "other value", now=NOW)
    service = RexService(store, clock=lambda: NOW)
    assert len(service.search(first["id"], "needle")) == 1
    assert service.search(second["id"], "needle") == []
