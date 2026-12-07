import pytest

from app.config import Settings


@pytest.mark.parametrize("raw,expected", [("7699273772", [7699273772]), ("1, 2", [1, 2]),
                                          ("[7699273772]", [7699273772]), ("", [])])
def test_allowed_ids_formats(monkeypatch, raw, expected):
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", raw)
    assert Settings(_env_file=None).telegram_allowed_user_ids == expected
