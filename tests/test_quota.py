"""Item 11 quota control: daily per-chat turn budget in app.db; owner counted but never blocked."""
from app.quota import Quota


def test_counts_and_blocks_at_limit():
    q = Quota(":memory:", limit=3)
    assert q.hit(7) == (True, 1)
    assert q.hit(7) == (True, 2)
    assert q.hit(7) == (True, 3)
    ok, n = q.hit(7)
    assert ok is False and n == 4  # still counted, just blocked
    assert q.today(7) == 4


def test_owner_exempt_but_counted():
    q = Quota(":memory:", limit=1)
    assert q.hit(1, exempt=True) == (True, 1)
    assert q.hit(1, exempt=True) == (True, 2)  # over the limit, never blocked
    assert q.today(1) == 2


def test_chats_are_independent():
    q = Quota(":memory:", limit=1)
    q.hit(1)
    assert q.hit(2) == (True, 1)
    assert q.hit(1)[0] is False
    assert q.hit(2)[0] is False


def test_new_day_resets(tmp_path):
    t = [1_700_000_000.0]
    q = Quota(str(tmp_path / "q.db"), clock=lambda: t[0], limit=1)
    q.hit(5)
    assert q.hit(5)[0] is False
    t[0] += 24 * 3600 + 60  # next local day
    assert q.hit(5) == (True, 1)


def test_persists_across_reopen(tmp_path):
    p = tmp_path / "q.db"
    Quota(p, limit=1).hit(9)
    q2 = Quota(p, limit=1)
    assert q2.today(9) == 1
    assert q2.hit(9)[0] is False


def test_over_line_is_honest():
    line = Quota(":memory:", limit=5).over_line()
    assert "5" in line and "بكرا" in line
