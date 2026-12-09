import asyncio
import logging
import time
from pathlib import Path

from app.operator import Diagnosis, ErrorHandler, ErrorStore, Operator, fingerprint, source_excerpts


def boom(n):
    raise ValueError(f"bad value {n}")


class R:
    def __init__(self, d):
        self.d, self.calls = d, 0

    async def complete_structured(self, messages, model, kind="fast", **kw):
        self.calls += 1
        self.last = messages
        return self.d


def raise_logged(store, n=1, exc=boom):
    lg = logging.getLogger("t.operator.case")
    h = ErrorHandler(store)
    lg.addHandler(h)
    try:
        for i in range(n):
            try:
                exc(i)
            except Exception:
                lg.exception("failed with key gsk_abcdefghijklmnopqrstuv")
    finally:
        lg.removeHandler(h)


def test_fingerprint_stable_across_numbers():
    s = ErrorStore()
    raise_logged(s, 3)
    assert len(s.recent()) == 1 and s.recent()[0]["count"] == 3


def test_secrets_scrubbed_in_store():
    s = ErrorStore()
    raise_logged(s)
    e = s.recent()[0]
    assert "gsk_abcdefghijkl" not in e["message"] + e["trace"]


def test_operator_own_logs_ignored():
    s = ErrorStore()
    lg = logging.getLogger("operator")
    h = ErrorHandler(s)
    lg.addHandler(h)
    lg.error("x")
    lg.removeHandler(h)
    assert s.recent() == []


def test_tick_diagnoses_once_and_notifies_once(tmp_path):
    s = ErrorStore()
    raise_logged(s)
    r = R(Diagnosis(kind="code", cause="قيمة سيئة", files=["app/x.py"], fix="تحقق من القيمة", risk="low"))
    op = Operator(r, s, Path("."), 7)
    sent = []

    async def send(cid, text):
        sent.append((cid, text))

    assert asyncio.run(op.tick(send)) == 1 and sent[0][0] == 7
    assert "ما غيّرت شي" in sent[0][1] and "قيمة سيئة" in sent[0][1]
    assert asyncio.run(op.tick(send)) == 0 and r.calls == 1


def test_environment_error_gets_no_fix():
    s = ErrorStore()

    def rl(_):
        raise RuntimeError("429 quota exceeded")
    raise_logged(s, 1, rl)
    op = Operator(R(Diagnosis(kind="code", cause="c", fix="patch it")), s, Path("."), 1)
    d = asyncio.run(op.diagnose(s.recent()[0]))
    assert d.kind == "environment" and d.fix == ""


def test_recurrence_renotifies_at_threshold():
    s = ErrorStore()
    raise_logged(s)
    op = Operator(R(Diagnosis(kind="code", cause="c")), s, Path("."), 1)
    sent = []

    async def send(cid, t):
        sent.append(t)
    asyncio.run(op.tick(send))
    raise_logged(s, 6)
    asyncio.run(op.tick(send))
    assert len(sent) == 2 and "ما زال يتكرر" in sent[1]


def test_pause_and_status_commands():
    s = ErrorStore()
    op = Operator(R(None), s, Path("."), 1)
    assert "أوقفت" in op.command("أوقف المشغّل") and op.paused
    assert asyncio.run(op.tick(lambda *a: None)) == 0
    assert "شغّلت" in op.command("شغّل المشغّل") and not op.paused
    assert "المشغّل" in op.command("المشغّل") and op.command("شو الأخبار") is None


def test_daily_cap(monkeypatch):
    import app.operator as m
    monkeypatch.setattr(m, "MAX_DIAG_PER_DAY", 1)
    s = ErrorStore()
    raise_logged(s)
    raise_logged(s, 1, lambda _: (_ for _ in ()).throw(KeyError("other")))
    r = R(Diagnosis(kind="code", cause="c"))
    op = Operator(r, s, Path("."), 1)

    async def send(*a):
        pass
    asyncio.run(op.tick(send))
    assert r.calls == 1


def test_source_excerpt_reads_app_files():
    root = Path(__file__).parent.parent
    tb = 'File "/x/app/projectbot.py", line 10, in f\n'
    assert "projectbot.py" in source_excerpts(tb, root)
    assert fingerprint("E", tb, "m 1") == fingerprint("E", tb, "m 2")


def test_missing_module_goes_to_libadd_and_records_merged_pr(monkeypatch):
    monkeypatch.setattr("app.freeze.SELF_MERGE", True)  # unfrozen in this test: the machinery itself is still exercised
    s = ErrorStore()

    def rl(_):
        raise ModuleNotFoundError("No module named 'qrcode'")
    raise_logged(s, 1, rl)
    r = R(Diagnosis(kind="code", cause="مكتبة ناقصة", files=["app/x.py"], fix="أضف المكتبة", risk="low"))

    class FakeLA:
        def __init__(self):
            self.calls = []

        async def propose(self, fp, mod):
            self.calls.append((fp, mod))
            return "أضفتها بنفسي", {"url": "https://github.com/x/y/pull/3", "number": 3, "merged": True, "merge_sha": "sha9"}

    la = FakeLA()
    op = Operator(r, s, Path("."), 7, libadd=la)
    sent = []

    async def send(cid, text):
        sent.append(text)
    assert asyncio.run(op.tick(send)) == 2  # diagnosis note + libadd note
    assert la.calls and la.calls[0][1] == "qrcode"
    assert any("أضفتها بنفسي" in x for x in sent)
    row = s.pr(la.calls[0][0])
    assert row["state"] == "merged" and row["merge_sha"] == "sha9" and row["merged_at"]



def _mk_op(tmp_path):
    return Operator(R(None), ErrorStore(tmp_path / "e.db"), Path("."), 7)


def test_alert_answer_explains_and_maps_fix(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("ServiceUnavailableError", "llm 503 unavailable", "trace")
    quoted = f"لقيت مشكلة بالبوت: ServiceUnavailableError. رقم المشكلة: {fp}. ما غيّرت شي بالبوت."
    ans = op.alert_answer(quoted, "فيك تصلحو؟")
    assert ans and fp in ans and "ServiceUnavailableError" in ans


def test_alert_answer_environment_nothing_to_fix(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("ServiceUnavailableError", "llm 503", "trace")
    d = Diagnosis(kind="environment", cause="المزود معطل", files=[], fix="", risk="low")
    op.store.set_diag(fp, d, "diagnosed")
    ans = op.alert_answer(f"رقم المشكلة: {fp}", "فيك تصلحو")
    assert "مش خلل بالكود" in ans and "بخبرك" in ans


def test_alert_answer_open_pr_points_to_approve(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("TypeError", "bad sig", "trace")
    op.store.db.execute("INSERT INTO op_prs(fp,number,url,state) VALUES(?,7,'https://x/pr/7','open')", (fp,))
    op.store.db.commit()
    ans = op.alert_answer(f"رقم المشكلة: {fp}", "فيك تصلحو")
    assert f"اعتمد الإصلاح {fp}" in ans


def test_alert_answer_no_match_returns_none(tmp_path):
    op = _mk_op(tmp_path)
    assert op.alert_answer("مرحبا كيفك", "شو الأخبار") is None


def _capture():
    sent = []

    async def send(_cid, text):
        sent.append(text)
    return send, sent


def test_single_transient_attempt_never_alerts(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("APITimeoutError", "request timed out", "trace")
    send, sent = _capture()
    asyncio.run(op.tick(send))
    assert sent == []  # one transient attempt is noise
    op.store.record("APITimeoutError", "request timed out", "trace")
    op.store.record("APITimeoutError", "request timed out", "trace")  # 3rd occurrence
    asyncio.run(op.tick(send))
    assert any(fp in s for s in sent)


def test_all_providers_failed_alerts_on_first_occurrence(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("AllProvidersFailed", "every provider down", "trace")
    send, sent = _capture()
    asyncio.run(op.tick(send))
    assert any(fp in s for s in sent)  # retries+fallback already exhausted: this is real


def test_alert_answer_ack_once_then_silent(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("TypeError", "bad sig", "trace")
    quoted = f"رقم المشكلة: {fp}"
    first = op.alert_answer(quoted, "اوك")
    assert first and "تسلم" in first
    assert op.alert_answer(quoted, "يسلمو") is None  # repeated acks: no template repeat
    assert op.alert_answer(quoted, "فيك تصلحو؟") is not None  # fix question still answers


def test_alert_answer_non_question_falls_through(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("TypeError", "bad sig", "trace")
    assert op.alert_answer(f"رقم المشكلة: {fp}", "اليوم الجو حلو") is None
    assert op.alert_answer(f"رقم المشكلة: {fp}", "شو المشكلة؟") is not None


def test_latest_alert_answer_without_reply_to(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("ServiceUnavailableError", "llm 503", "trace")
    op.store.bump_notified(fp)  # the owner actually saw this alert
    ans = op.latest_alert_answer("شو الحل")
    assert ans and fp in ans  # about THAT alert, not the changelog
    assert op.latest_alert_answer("كيفك اليوم") is None  # not a fix question


def test_latest_alert_answer_requires_seen_and_recent(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("TypeError", "bad", "trace")
    assert op.latest_alert_answer("شو الحل") is None  # never alerted: nothing to answer about
    op.store.bump_notified(fp)
    op.store.db.execute("UPDATE op_errors SET last=? WHERE fp=?", (time.time() - 7200, fp))
    op.store.db.commit()
    assert op.latest_alert_answer("شو الحل") is None  # stale alert, ordinary conversation


def test_alert_never_mixes_english_prose(tmp_path):
    op = _mk_op(tmp_path)
    e = op.store.get(op.store.record("ServiceUnavailableError", "llm 503", "trace"))
    d = Diagnosis(kind="environment", cause="upstream provider ServiceUnavailableError, retry later", files=[], fix="", risk="low")
    out = op.summary(e, d)
    assert "upstream provider" not in out and "retry later" not in out
    assert "السبب:" in out  # replaced by an Arabic explanation


def test_transient_alert_says_fallback_healed(tmp_path):
    async def healthy():
        return True
    op = Operator(R(Diagnosis(kind="environment", cause="المزود معطل")), ErrorStore(tmp_path / "e.db"), Path("."), 7, health=healthy)
    fp = op.store.record("ServiceUnavailableError", "llm 503 unavailable", "trace")
    for _ in range(2):
        op.store.record("ServiceUnavailableError", "llm 503 unavailable", "trace")
    send, sent = _capture()
    asyncio.run(op.tick(send))
    msg = next(s for s in sent if fp in s)
    assert "البديل" in msg and "ماشية" in msg


def test_transient_alert_says_all_down_when_unhealthy(tmp_path):
    async def down():
        return False
    op = Operator(R(Diagnosis(kind="environment", cause="المزود معطل")), ErrorStore(tmp_path / "e.db"), Path("."), 7, health=down)
    fp = op.store.record("ServiceUnavailableError", "llm 503", "trace")
    for _ in range(2):
        op.store.record("ServiceUnavailableError", "llm 503", "trace")
    send, sent = _capture()
    asyncio.run(op.tick(send))
    msg = next(s for s in sent if fp in s)
    assert "كل المزودين فشلوا" in msg


def test_incident_answer_known_fp_grounded(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("RateLimitError", "gemini-4-hydrogen 429", "trace")
    ans = op.incident_answer(f"شو صار بالحادثة {fp}؟")
    assert ans and "RateLimitError" in ans and "gemini-4-hydrogen 429" in ans and fp in ans


def test_incident_answer_known_fp_bare_id(tmp_path):
    op = _mk_op(tmp_path)
    fp = op.store.record("TypeError", "bad sig", "trace")
    ans = op.incident_answer(f"incident {fp}")
    assert ans and "TypeError" in ans


def test_incident_answer_unknown_fp_honest_not_recorded(tmp_path):
    op = _mk_op(tmp_path)
    ans = op.incident_answer("شو صار بالحادثة bf21ae125aad؟")
    assert ans and "ما لقيت" in ans and "bf21ae125aad" in ans and "ما رح أخترع" in ans


def test_incident_answer_unknown_fp_plain_question_falls_through(tmp_path):
    op = _mk_op(tmp_path)
    assert op.incident_answer("شوف هالكومت bf21ae125aad شو رأيك") is None
    assert op.incident_answer("مرحبا كيفك") is None
