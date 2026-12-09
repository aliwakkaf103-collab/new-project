import logging

from fastapi.testclient import TestClient

from app.brain.router import Candidate, ModelRouter
from app.config import Settings
from app.logging_setup import RedactFilter
from app.main import create_app
from tests.test_telegram import FakeBot

TOKEN = "T0k3n" + "x9Qz" * 15


def build(token=TOKEN):
    async def comp(model, messages, **kw):
        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": "رد البوت"})()})()]
            usage = None
        return R()
    s = Settings(telegram_webhook_secret="sec", admin_api_token=token, _env_file=None)
    return TestClient(create_app(s, ModelRouter({"fast": [Candidate("p", "m")], "deep": [Candidate("p", "m")]}, completion=comp), FakeBot()))


def test_rejects_without_or_with_wrong_token():
    c = build()
    for h in ({}, {"Authorization": "Bearer wrong"}, {"X-Admin-Token": "nope"}, {"X-Internal-Secret": "sec"}):
        assert c.get("/admin/status", headers=h).status_code == 401
        assert c.post("/admin/ask", json={"message": "hi"}, headers=h).status_code == 401


def test_status_and_ask_with_both_header_styles():
    c = build()
    r = c.get("/admin/status", headers={"Authorization": f"Bearer {TOKEN}"})
    j = r.json()
    assert r.status_code == 200 and "checks" in j and "usage" in j and TOKEN not in r.text
    # generic model question; «شو يعني X» is claimed by WikiSkill (8.3.3)
    r = c.post("/admin/ask", json={"message": "اشرحلي نظرية النسبية"}, headers={"X-Admin-Token": TOKEN})
    assert r.status_code == 200 and r.json()["reply"] == "رد البوت"


def test_disabled_without_token_and_bad_input():
    assert build("").get("/admin/status").status_code == 503
    c = build()
    h = {"X-Admin-Token": TOKEN}
    assert c.post("/admin/ask", json={"message": ""}, headers=h).status_code == 422
    assert c.post("/admin/ask", json={"message": "x" * 2001}, headers=h).status_code == 422


def test_token_is_scrubbed_from_logs_and_errors():
    c = build()
    rec = logging.LogRecord("x", logging.WARNING, "f", 1, "oops %s", (TOKEN,), None)
    RedactFilter().filter(rec)
    assert TOKEN not in rec.getMessage()
    r = c.post("/admin/ask", json={"message": "hi"}, headers={"X-Admin-Token": "wrong" + TOKEN})
    assert r.status_code == 401 and TOKEN not in r.text


def test_users_lists_the_whitelist_only_with_the_admin_token(tmp_path):
    s = Settings(data_dir=str(tmp_path), telegram_webhook_secret="sec", admin_api_token=TOKEN, telegram_allowed_user_ids=[11, 22], telegram_admin_user_id=11, _env_file=None)

    async def comp(model, messages, **kw):
        raise AssertionError("no model call")
    c = TestClient(create_app(s, ModelRouter({"fast": [Candidate("p", "m")], "deep": [Candidate("p", "m")]}, completion=comp), FakeBot()))
    assert c.get("/admin/users").status_code == 401
    assert c.get("/admin/users", headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = c.get("/admin/users", headers={"Authorization": f"Bearer {TOKEN}"}).json()
    assert r["count"] == 2
    assert {(u["chat_id"], u["role"]) for u in r["users"]} == {(11, "owner"), (22, "user")}
    assert all("name" in u for u in r["users"])


def test_selftest_endpoint_requires_token_and_runs():
    c = build()
    assert c.post("/admin/selftest", headers={}).status_code == 401
    r = c.post("/admin/selftest", json={}, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200 and TOKEN not in r.text
    job = r.json()
    assert job["job_id"]
    import time as _t
    for _ in range(120):  # background job: poll until done
        jr = c.get(f"/admin/selftest/{job['job_id']}", headers={"Authorization": f"Bearer {TOKEN}"}).json()
        if jr["status"] != "running":
            break
        _t.sleep(0.5)
    assert jr["status"] == "done", jr
    j = jr["result"]
    phrases = [x["phrase"] for x in j["results"]]
    assert "اربط التقويم" in phrases and "خزنتي" in phrases and "شو الحل" in phrases
    by = {x["phrase"]: x for x in j["results"]}
    assert by["اربط التقويم"]["route"].startswith(("pre_skill:ConnectSkill", "pre_skill:CalendarSkill"))  # N2: ConnectSkill routes it to the calendar skill
    assert by["خزنتي"]["route"] == "pre_skill:VaultSkill"
    assert all(x["route"] for x in j["results"])
    assert j["cleanup"]["owner_flags_removed"]["allowlist"] is True
    assert "topsecret" not in r.text and "?t=" not in r.text  # one-time tokens never leak


def test_admin_rate_limit_closes_after_failures():
    c = build()
    for _ in range(10):
        assert c.get("/admin/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
    # 11th attempt — even with the RIGHT token — is refused during the cooldown (fail-closed)
    assert c.get("/admin/status", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 429


def test_probe_models_owner_only_and_reports_each_model():
    class E429(Exception):
        status_code = 429

    async def comp(model, messages, **kw):
        if model == "bad":
            raise E429("quota exceeded for this model")
        class R:
            choices = [type("C", (), {"message": type("M", (), {"content": "hi"})()})()]
            usage = None
        return R()
    s = Settings(telegram_webhook_secret="sec", admin_api_token=TOKEN, _env_file=None)
    rt = ModelRouter({"fast": [Candidate("p", "good"), Candidate("p", "bad")], "deep": [Candidate("p", "good")]}, completion=comp)
    c = TestClient(create_app(s, rt, FakeBot()))
    assert c.post("/admin/probe-models").status_code == 401
    j = c.post("/admin/probe-models", headers={"X-Admin-Token": TOKEN}).json()
    by = {m["model"]: m for m in j["models"]}
    assert by["p:good"]["status"] == "works" and by["p:bad"]["status"] == "429"
    assert "quota exceeded" in by["p:bad"]["message"] and j["working"] == 1 and j["total"] == 2
    assert TOKEN not in str(j)


def test_status_exposes_reply_time_stats():
    c = build()
    r = c.get("/admin/status", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200 and r.json()["reply_ms"] == {"count": 0}
