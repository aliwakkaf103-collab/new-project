import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from rex.store import APPROVAL_TTL, SESSION_TTL, ApprovalError, Store

NOW = 1_800_000_000.0
TEST_KEY = bytes(range(32))
requires_sqlcipher = pytest.mark.skipif(
    importlib.util.find_spec("sqlcipher3") is None,
    reason="SQLCipher native module is not installed",
)


@requires_sqlcipher
def test_fresh_process_encrypted_restore_recovers_arabic_provenance(tmp_path):
    path = tmp_path / "fresh-encrypted.db"
    envelope_path = tmp_path / "envelope.json"
    store = Store(path, storage_key=TEST_KEY)
    auth = store.create_user("encrypted-source", "synthetic-password", now=NOW)
    store.create_person(auth["id"], "علي", ["علاء"], NOW + 1)
    store.set_personal_preference(
        auth["id"], "لغة", "التواصل", "العربية", consent=True, now=NOW + 1
    )
    store.save_memory(auth["id"], "private", "قيمة سرية", now=NOW + 2)
    envelope = store.export_encrypted_data(auth["id"], NOW + 3)
    envelope_path.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
    store.close()

    child = r"""
import json
import sys
from rex.store import Store

path, envelope_path = sys.argv[1:3]
store = Store(path, storage_key=bytes(range(32)))
auth = store.create_user("fresh-process-target", "synthetic-password", now=1800000000.0)
with open(envelope_path, encoding="utf-8") as handle:
    envelope = json.load(handle)
counts = store.restore_encrypted_data(auth["id"], envelope, now=1800000000.1)
result = {
    "memory": store.list_memories(auth["id"])[0]["value"],
    "person": store.list_people(auth["id"])[0]["name"],
    "preference": store.list_personal_preferences(auth["id"])[0]["value"],
    "counts": counts,
}
store.close()
print(json.dumps(result, ensure_ascii=False))
"""
    result = subprocess.run(
        [sys.executable, "-c", child, str(path), str(envelope_path)],
        cwd=Path(__file__).parents[1], capture_output=True, text=True,
        timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["memory"] == "قيمة سرية"
    assert payload["person"] == "علي"
    assert payload["preference"] == "العربية"
    assert payload["counts"]["people"] == 1
    assert payload["counts"]["personal_preferences"] == 1


def test_session_and_approval_expiry_survive_database_reopen(tmp_path):
    path = tmp_path / "expiry.db"
    store = Store(path)
    auth = store.create_user("expiry-user", "synthetic-password", now=NOW)
    approval = store.create_approval(auth["id"], "local simulation", {}, NOW + 1)
    store.approve(auth["id"], approval["id"], NOW + 2)
    store.close()

    reopened = Store(path)
    assert reopened.session(auth["token"], NOW + SESSION_TTL + 1) is None
    with pytest.raises(ApprovalError) as expiry:
        reopened.execute_approval(
            auth["id"], approval["id"], {}, NOW + APPROVAL_TTL + 3,
            executor=lambda _user_id, _payload: {},
        )
    assert expiry.value.code == "expired"
    assert reopened.get_approval(auth["id"], approval["id"])["status"] == "expired"
    reopened.close()
