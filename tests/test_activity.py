"""Item 11: «شو عملت اليوم» — the owner gets an honest count of replies + the admin actions taken."""
import asyncio

from app.access import AllowList, ConversationLog
from app.activity import ActivityLog, ActivitySkill
from app.approvals import Approvals, whitelist_executor
from app.killswitch import KillSwitch


def make(tmp_path):
    act = ActivityLog(str(tmp_path / "app.db"))
    conv = ConversationLog(str(tmp_path / "app.db"))
    return act, conv


def test_record_and_since(tmp_path):
    act, _ = make(tmp_path)
    act.record("killswitch", "توقف")
    act.record("whitelist", "ضمّان 5")
    rows = act.since(0)
    assert [r[1] for r in rows] == ["killswitch", "whitelist"]
    assert act.since(99999999999.0) == []


def test_detail_is_redacted_and_capped(tmp_path):
    act, _ = make(tmp_path)
    act.record("x", "sk-" + "a" * 500)
    detail = act.since(0)[0][2]
    assert len(detail) <= 200


def test_record_never_raises(tmp_path):
    act, _ = make(tmp_path)
    act._db.close()  # broken db: logging must not break the action it records
    act.record("killswitch", "توقف")


def test_day_start_is_midnight():
    import time
    start = ActivityLog.day_start()
    lt = time.localtime(start)
    assert (lt.tm_hour, lt.tm_min, lt.tm_sec) == (0, 0, 0)
    assert time.time() - start < 24 * 3600


def test_skill_owner_summary(tmp_path):
    act, conv = make(tmp_path)
    conv.add(1, "مرحبا", "أهلين")
    conv.add(1, "كيفك", "تمام")
    act.record("killswitch", "توقف")
    sk = ActivitySkill(act, conv, lambda cid: cid == 1)
    out = asyncio.run(sk.try_handle(1, "شو عملت اليوم؟"))
    assert "2 رسالة" in out and "مفتاح الإيقاف" in out
    assert asyncio.run(sk.try_handle(1, "شو الحال")) is None  # not the question


def test_skill_refuses_non_owner(tmp_path):
    act, conv = make(tmp_path)
    sk = ActivitySkill(act, conv, lambda cid: cid == 1)
    out = asyncio.run(sk.try_handle(2, "شو عملت اليوم"))
    assert "للمالك بس" in out


def test_skill_empty_day(tmp_path):
    act, conv = make(tmp_path)
    sk = ActivitySkill(act, conv, lambda cid: True)
    out = asyncio.run(sk.try_handle(1, "ماذا فعلت اليوم"))
    assert "0 رسالة" in out and "ولا إجراء" in out


def test_wiring_records_actions(tmp_path):
    act, _ = make(tmp_path)
    ks = KillSwitch(str(tmp_path / "app.db"), activity=act)
    ks.set(True)
    allow = AllowList(str(tmp_path / "app.db"), [], [1], activity=act)
    allow.add(42)
    import sqlite3
    db = sqlite3.connect(":memory:", check_same_thread=False)
    ap = Approvals(db, {"whitelist": whitelist_executor(allow)}, activity=act)
    wrapped = ap.wrap(1, "whitelist", "add:43", "prompt")
    payload = wrapped.rsplit("[[PENDING:", 1)[1].rstrip("]")
    aid, nonce = payload.split(":")
    ap.resolve(aid, nonce, 1, approved=True)
    kinds = [r[1] for r in act.since(0)]
    # decision + the executed change both land in the log
    assert kinds == ["killswitch", "whitelist", "approval", "whitelist"], kinds


def test_convlog_count_since(tmp_path):
    _, conv = make(tmp_path)
    conv.add(1, "a", "b")
    conv.add(2, "c", "d")
    assert conv.count_since(0) == 2
    assert conv.count_since(99999999999.0) == 0
