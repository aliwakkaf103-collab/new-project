"""Fictional-data tests: backup manifest verification fails closed."""
import copy

import pytest

from rex.store import (
    BACKUP_LIST_SECTIONS,
    BACKUP_OBJECT_SECTIONS,
    StoreError,
    backup_manifest,
    verify_backup_manifest,
)


def _payload():
    payload = {name: [] for name in BACKUP_LIST_SECTIONS}
    payload.update({name: None for name in BACKUP_OBJECT_SECTIONS})
    payload["memories"] = [{"key": "fictional", "value": "x"}]
    payload["approvals"] = [{"status": "pending"}, {"status": "used"}]
    payload.update(format="rex-v1-backup", version=1)
    payload["manifest"] = backup_manifest(payload)
    return payload


def test_valid_manifest_verifies():
    assert verify_backup_manifest(_payload())["total_count"] == 3


@pytest.mark.parametrize("mutate", [
    lambda p: p["memories"][0].update(value="tampered"),
    lambda p: p.pop("tasks"),
    lambda p: p["manifest"]["sections"]["tasks"].update(count=9),
    lambda p: p.update(tasks=[{}]),
])
def test_tampered_or_incomplete_backup_refused(mutate):
    payload = copy.deepcopy(_payload())
    mutate(payload)
    with pytest.raises(StoreError):
        verify_backup_manifest(payload)


def test_bare_wipe_backup_refused():
    with pytest.raises(StoreError):
        verify_backup_manifest({"format": "rex-v1-backup", "version": 1})


def test_legacy_backup_without_manifest_fills_sections():
    payload = {"format": "rex-v1-backup", "version": 1, "memories": []}
    result = verify_backup_manifest(payload)
    assert result["legacy"] is True
    assert payload["tasks"] == []
