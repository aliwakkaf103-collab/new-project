"""External review item 3: update_id dedup."""
import time

from app.updateguard import TTL, UpdateGuard


def test_first_seen_then_dup():
    g = UpdateGuard()
    assert not g.is_dup("main", 100)
    assert g.is_dup("main", 100)
    assert not g.is_dup("main", 101)  # different update: fine


def test_dedup_is_per_bot():
    g = UpdateGuard()
    assert not g.is_dup("main", 100)
    assert not g.is_dup("project", 100)  # same id on the other bot is a different update


def test_old_entries_pruned_and_reusable():
    g = UpdateGuard()
    g.db.execute("INSERT INTO updates_seen VALUES('main', 5, ?)", (time.time() - TTL - 10,))
    g.db.commit()
    assert not g.is_dup("main", 5)  # pruned, so accepted again
    assert g.db.execute("SELECT count(*) FROM updates_seen").fetchone()[0] == 1
