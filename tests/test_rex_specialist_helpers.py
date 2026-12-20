import pytest

from rex.specialist_helpers import ENABLED, Coordinator, Denied


def test_disabled_by_default():
    assert ENABLED is False


def test_depth_and_allowlist():
    c = Coordinator()
    with pytest.raises(Denied):
        c.delegate("o1", "files", ["file.delete"])
    with pytest.raises(Denied):
        c.delegate("o1", "files", ["file.list"], depth=2)


def test_write_needs_single_use_approval():
    c = Coordinator()
    r = c.delegate("o1", "files", ["file.write"])
    with pytest.raises(Denied):
        c.call_tool(r, "file.write", "o1", {"x": 1})
    fp = c.request_approval(r, "file.write", {"x": 1}, now=100)
    assert c.call_tool(r, "file.write", "o1", {"x": 1}, fp, now=101) == "ok:file.write"
    with pytest.raises(Denied):
        c.call_tool(r, "file.write", "o1", {"x": 1}, fp, now=102)


def test_cross_owner_and_audit():
    c = Coordinator()
    r = c.delegate("o1", "research", ["memory.search"])
    with pytest.raises(Denied):
        c.call_tool(r, "memory.search", "o2")
    assert c.audit.verify()


def test_fix_cap():
    c = Coordinator()
    r = c.delegate("o1", "research", ["memory.search"])
    assert "fix" in c.review_outcome(r, False)
    assert "rejected" in c.review_outcome(r, False)
