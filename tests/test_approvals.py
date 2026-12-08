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


def aid_nonce_of(text):
    payload = text.rsplit(MARKER, 1)[1].rstrip("]")
    aid, nonce = payload.split(":")
    return aid, nonce


def test_approve_executes_once(tmp_path):
    ap, allow = make(tmp_path)
    sk = WhitelistSkill(allow, ap)
    import asyncio
    out = asyncio.run(sk.try_handle(1, "ضيف 55555"))
    assert 555 not in allow.ids  # nothing happens from text alone
    assert MARKER in out
    aid, nonce = aid_nonce_of(out)
    ok = ap.resolve(aid, nonce, 1, approved=True)
    assert "ضفت 55555" in ok and 55555 in allow.ids
    again = ap.resolve(aid, nonce, 1, approved=True)
    assert "من قبل" in again  # one-shot: no replay


def test_deny_runs_nothing(tmp_path):
    ap, allow = make(tmp_path)
    wrapped = ap.wrap(1, "whitelist", "add:777", "prompt")
    aid, nonce = aid_nonce_of(wrapped)
    assert "ألغيت" in ap.resolve(aid, nonce, 1, approved=False)
    assert 777 not in allow.ids


def test_wrong_chat_and_expiry(tmp_path):
    ap, allow = make(tmp_path, ttl=0.01)
    wrapped = ap.wrap(1, "whitelist", "add:888", "prompt")
    aid, nonce = aid_nonce_of(wrapped)
    # one-shot design: the first resolve consumes the row, so expiry is tested via a fresh wrap
    ap2, allow2 = make(tmp_path / "second" if False else tmp_path, ttl=900)
    w2 = ap2.wrap(2, "whitelist", "add:999", "prompt")
    aid2, nonce2 = aid_nonce_of(w2)
    assert "مو لهالمحادثة" in ap2.resolve(aid2, nonce2, 1, approved=True)
    assert 999 not in allow2.ids
    time.sleep(0.02)
    assert "انتهت صلاحية" in ap.resolve(aid, nonce, 1, approved=True)
    assert 888 not in allow.ids


def test_admin_removal_still_blocked(tmp_path):
    ap, allow = make(tmp_path)
    wrapped = ap.wrap(1, "whitelist", "del:1", "prompt")
    aid, nonce = aid_nonce_of(wrapped)
    assert "ما بينشال" in ap.resolve(aid, nonce, 1, approved=True)
    assert 1 in allow.admins


def test_split_marker():
    visible, aid, nonce = Approvals.split("نص ظاهر\n[[PENDING:abcd1234:0123456789abcdef]]")
    assert visible == "نص ظاهر" and aid == "abcd1234" and nonce == "0123456789abcdef"
    assert Approvals.split("بلا ماركر") == ("بلا ماركر", None, None)
    assert Approvals.split("نص\n[[PENDING:abcd1234]]")[1] is None  # legacy 8-char marker no longer parses


def test_wrong_nonce_refused(tmp_path):
    ap, allow = make(tmp_path)
    wrapped = ap.wrap(1, "whitelist", "add:424242", "prompt")
    aid, nonce = aid_nonce_of(wrapped)
    bad = "0" * 16 if nonce != "0" * 16 else "1" * 16
    assert "ما عاد صالح" in ap.resolve(aid, bad, 1, approved=True)
    assert 424242 not in allow.ids
    assert "من قبل" in ap.resolve(aid, nonce, 1, approved=True)  # consumed by the bad attempt


def test_tampered_arg_refused(tmp_path):
    ap, allow = make(tmp_path)
    wrapped = ap.wrap(1, "whitelist", "add:313131", "prompt")
    aid, nonce = aid_nonce_of(wrapped)
    ap.db.execute("UPDATE approvals SET arg='add:666666' WHERE id=?", (aid,))
    ap.db.commit()
    assert "تغيّرت تفاصيل" in ap.resolve(aid, nonce, 1, approved=True)
    assert 666666 not in allow.ids and 313131 not in allow.ids


def test_no_approvals_keeps_old_direct_behavior(tmp_path):
    allow = AllowList(str(tmp_path / "a.db"), [], [1])
    sk = WhitelistSkill(allow)  # approvals=None: tests/legacy path stays immediate
    import asyncio
    out = asyncio.run(sk.try_handle(1, "ضيف 44444"))
    assert 44444 in allow.ids and "ضفت" in out
