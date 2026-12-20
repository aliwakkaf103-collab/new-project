"""Fictional tests: memory forget/correct pinning, disclosure, undo flags."""
import pytest

from rex.store import Store, StoreError

NOW = 1_800_000_000.0

def make():
    s = Store(":memory:")
    s.db.execute("INSERT INTO users(id,name,password_hash,created_at) VALUES('u1','x','x',?)", (NOW,))
    s.db.commit()
    s.save_memory("u1", "المشروب", "شاي", now=NOW)
    return s

def test_preview_opaque_and_disclosure():
    s = make()
    p = s.preview_memory_deletion("u1", "المشروب")
    assert p["expected_version"].startswith("mfv1:") and "شاي" not in p["expected_version"]
    assert p["erasure"] is False and "سجل التاريخ" in p["disclosure"]

def test_stale_forget_fails_closed():
    s = make()
    p = s.preview_memory_deletion("u1", "المشروب")
    s.save_memory("u1", "المشروب", "قهوة", now=NOW + 1)
    with pytest.raises(StoreError, match="memory_changed_since_card"):
        s.delete_memory("u1", "المشروب", NOW + 2, confirm=True,
                        _expected_version=p["expected_version"])
    assert s.list_memories("u1")

def test_pinned_forget_keeps_history():
    s = make()
    p = s.preview_memory_deletion("u1", "المشروب")
    assert s.delete_memory("u1", "المشروب", NOW + 1, confirm=True,
                           _expected_version=p["expected_version"])
    assert not s.list_memories("u1")
    assert len(s.list_memory_history("u1", "المشروب")) == p["history_count"] + 1

def test_stale_correct_fails_closed():
    s = make()
    p = s.preview_memory_deletion("u1", "المشروب")
    s.save_memory("u1", "المشروب", "قهوة", now=NOW + 1)
    with pytest.raises(StoreError, match="memory_changed_since_card"):
        s.patch_memory("u1", "المشروب", {"value": "عصير"}, NOW + 2,
                       _expected_version=p["expected_version"])

def test_undo_flags_derivatives():
    s = make()
    s.db.execute("INSERT INTO memory_derivatives(id,user_id,memory_key,kind,reference_id,title,status,created_at,updated_at) VALUES('d1','u1','المشروب','brief','b1','t','active',?,?)", (NOW, NOW))
    s.db.commit()
    saved = s.save_memory("u1", "المشروب", "قهوة", now=NOW + 1)
    # correction already flagged it; reactivate to isolate undo behaviour
    s.db.execute("UPDATE memory_derivatives SET status='active'")
    s.db.commit()
    result = s.undo_memory("u1", saved["history_id"], NOW + 2)
    assert result["derivatives_flagged"] == 1
    assert s.memory_derivatives("u1", "المشروب")[0]["status"] == "needs_review"
