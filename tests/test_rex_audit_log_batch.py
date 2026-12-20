import pytest

from rex.audit_guard import validate_audit_payload


def test_allow_metadata():
    assert validate_audit_payload("task.deleted", {"task_id": "t1"})
@pytest.mark.parametrize("data", [{"content": "x"}, {"unknown": 1}, {"task_id": {"nested": 1}}, {"status": "x" * 129}])
def test_reject(data):
    with pytest.raises(ValueError):
        validate_audit_payload("task.deleted", data)
