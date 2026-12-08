"""Kill switch (review item 11): flag in app.db, owner-only toggle phrases, survives reopen."""

from app.killswitch import KILL_OFF, KILL_ON, MAINTENANCE_LINE, KillSwitch


def test_default_off():
    k = KillSwitch(":memory:")
    assert k.enabled() is False
    assert k.changed_at() is None


def test_toggle_roundtrip():
    k = KillSwitch(":memory:", clock=lambda: 100.0)
    k.set(True)
    assert k.enabled() is True
    assert k.changed_at() == 100.0
    k.set(False)
    assert k.enabled() is False


def test_persists_across_reopen(tmp_path):
    p = tmp_path / "app.db"
    KillSwitch(p).set(True)
    k2 = KillSwitch(p)  # new connection, same file: the flag must survive (redeploy case)
    assert k2.enabled() is True
    assert k2.changed_at() is not None


def test_shared_file_with_other_stores(tmp_path):
    # the flag lives in the same app.db as the whitelist; another store's tables must not disturb it
    import sqlite3
    p = tmp_path / "app.db"
    k = KillSwitch(p)
    k.set(True)
    raw = sqlite3.connect(p)
    raw.execute("CREATE TABLE IF NOT EXISTS allowed(user_id INTEGER PRIMARY KEY)")
    raw.commit()
    raw.close()
    assert KillSwitch(p).enabled() is True


def test_toggle_phrases():
    assert KILL_ON.search("أوقف البوت")
    assert KILL_ON.search("اوقف البوت")
    assert KILL_ON.search("وقف البوت!")
    assert KILL_OFF.search("شغّل البوت")
    assert KILL_OFF.search("شغل البوت")
    assert KILL_OFF.search("رجّع البوت؟")
    assert KILL_OFF.search("رجع البوت")


def test_toggle_phrases_anchored():
    # loose talk must not trip the switch
    assert not KILL_ON.search("أوقف البوت عن جد")
    assert not KILL_ON.search("ليش أوقف البوت")
    assert not KILL_OFF.search("شغّل البوت عني")
    assert not KILL_ON.search("أوقف البو")  # prefix only
    assert not KILL_ON.search("stop the bot")


def test_maintenance_line_is_honest():
    assert "صيانة" in MAINTENANCE_LINE
