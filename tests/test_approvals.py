"""Item 6: inline-button approvals — sensitive actions execute only from the button, once, fresh, same chat."""
import sqlite3
import time

from app.access import AllowList, WhitelistSkill
from app.approvals import MARKER, Approvals, whitelist_executor


def make(tmp_path, ttl=900):
    db = sqlite3.connect(str(tmp_path / "t.db"), check_same_thread=False)
    allow = AllowList(str(tmp_path / "allow.db"), [], [1])
    ap = Approvals(db, {"whitelist": whitelist_executor(allow)}, ttl=ttl)
    return ap, allow


def aid_of(text):
    return text.rsplit(MARKER, 1)[1].rstrip("]")


def test_approve_executes_once(tmp_path):
    ap, allow = make(tmp_path)
    sk = WhitelistSkill(allow, ap)
    import asyncio
    out = asyncio.run(sk.try_handle(1, "ضيف 55555"))
    assert 555 not in allow.ids  # nothing happens from text alone
    assert MARKER in out
    aid = aid_of(out)
    ok = ap.resolve(aid, 1, approved=True)
    assert "ضفت 55555" in ok and 55555 in allow.ids
    again = ap.resolve(aid, 1, approved=True)
    assert "من قبل" in again  # one-shot: no replay


def test_deny_runs_nothing(tmp_path):
    ap, allow = make(tmp_path)
    wrapped = ap.wrap(1, "whitelist", "add:777", "prompt")
    assert "ألغيت" in ap.resolve(aid_of(wrapped), 1, approved=False)
    assert 777 not in allow.ids


def test_wrong_chat_and_expiry(tmp_path):
    ap, allow = make(tmp_path, ttl=0.01)
    wrapped = ap.wrap(1, "whitelist", "add:888", "prompt")
    aid = aid_of(wrapped)
    # one-shot design: the first resolve consumes the row, so expiry is tested via a fresh wrap
    ap2, allow2 = make(tmp_path / "second" if False else tmp_path, ttl=900)
    w2 = ap2.wrap(2, "whitelist", "add:999", "prompt")
    assert "مو لهالمحادثة" in ap2.resolve(aid_of(w2), 1, approved=True)
    assert 999 not in allow2.ids
    time.sleep(0.02)
    assert "انتهت صلاحية" in ap.resolve(aid, 1, approved=True)
    assert 888 not in allow.ids


def test_admin_removal_still_blocked(tmp_path):
    ap, allow = make(tmp_path)
    wrapped = ap.wrap(1, "whitelist", "del:1", "prompt")
    assert "ما بينشال" in ap.resolve(aid_of(wrapped), 1, approved=True)
    assert 1 in allow.admins


def test_split_marker():
    visible, aid = Approvals.split("نص ظاهر\n[[PENDING:abcd1234]]")
    assert visible == "نص ظاهر" and aid == "abcd1234"
    assert Approvals.split("بلا ماركر") == ("بلا ماركر", None)


def test_no_approvals_keeps_old_direct_behavior(tmp_path):
    allow = AllowList(str(tmp_path / "a.db"), [], [1])
    sk = WhitelistSkill(allow)  # approvals=None: tests/legacy path stays immediate
    import asyncio
    out = asyncio.run(sk.try_handle(1, "ضيف 44444"))
    assert 44444 in allow.ids and "ضفت" in out
