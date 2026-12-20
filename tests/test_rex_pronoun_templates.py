"""Deterministic replies address the user in second person (fictional data)."""
from rex.personal import build_local_brief
from rex.service import RexService
from rex.store import Store

NOW = 1_800_000_000.0


def _service(tmp_path):
    store = Store(tmp_path / "pronoun.db")
    user = store.create_user("fictional", "synthetic-password", now=NOW)
    return store, user["id"], RexService(store, clock=lambda: NOW)


def test_goals_reply_uses_second_person(tmp_path):
    _, uid, svc = _service(tmp_path)
    assert svc.chat(uid, "شو أهدافي")["text"] == "ما في أهداف محفوظة عندك هلق."
    svc.chat(uid, "هدفي: أتعلم كل يوم")
    text = svc.chat(uid, "شو أهدافي")["text"]
    assert text.startswith("أهدافك:\n")
    assert "أهدافي" not in text


def test_memory_reply_is_assistant_first_person(tmp_path):
    _, uid, svc = _service(tmp_path)
    svc.chat(uid, "تذكر اللغة: العربية")
    text = svc.chat(uid, "شو بتتذكر عني")["text"]
    assert text.startswith("المحفوظات عندي:\n")
    assert "لديك" not in text


def test_complete_goal_reply_marks_your_goal(tmp_path):
    _, uid, svc = _service(tmp_path)
    svc.chat(uid, "هدفي: أتعلم كل يوم")
    text = svc.chat(uid, "أنجز هدف أتعلم كل يوم")["text"]
    assert text == "علّمت هدفك كمكتمل: أتعلم كل يوم"


def test_brief_section_titles_second_person(tmp_path):
    store, uid, _ = _service(tmp_path)
    titles = [s["title"] for s in build_local_brief(store, uid, NOW)["sections"]]
    assert titles == [
        "أهدافك",
        "مهامك القادمة",
        "تذكيراتك",
        "مهامك الطويلة",
        "ملفاتك الأخيرة",
    ]
