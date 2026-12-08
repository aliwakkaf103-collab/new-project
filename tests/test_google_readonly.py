"""External review item 2: Google integrations are structurally read-only."""
import ast
import re
from pathlib import Path

import pytest

from app.gcal import GoogleService

GMAIL, GCAL = Path("app/gmail.py").read_text(), Path("app/gcal.py").read_text()

# Google write endpoints that must never appear in the read-only clients
FORBIDDEN = re.compile(r"messages\.(send|delete|trash|modify|batchModify)|drafts\.|events\.(insert|delete|patch|update|move)|"
                       r"calendarList\.(insert|delete|patch|update)|gmail\.send|/send\b", re.I)


def test_scopes_are_readonly_constants():
    assert re.search(r'SCOPE = "https://www\.googleapis\.com/auth/gmail\.readonly"', GMAIL)
    assert re.search(r'SCOPE = "https://www\.googleapis\.com/auth/calendar\.readonly"', GCAL)


def test_no_write_code_anywhere_in_the_clients():
    assert not FORBIDDEN.search(GMAIL), "write-shaped Gmail call found"
    assert not FORBIDDEN.search(GCAL), "write-shaped Calendar call found"


def test_no_widened_scope_string_in_app():
    for f in Path("app").glob("*.py"):
        for m in re.finditer(r"googleapis\.com/auth/([a-z.]+)", f.read_text()):
            assert m.group(1).endswith(".readonly"), f"{f.name} requests {m.group(1)}"


def test_constructor_refuses_a_non_readonly_scope():
    class Evil(GoogleService):
        SERVICE = "evil"
        SCOPE = "https://www.googleapis.com/auth/gmail.send"

    with pytest.raises(AssertionError):
        Evil(None, "cid", "secret", "https://x/cb")


def test_no_google_write_imports():
    for name in ("app/gmail.py", "app/gcal.py"):
        tree = ast.parse(Path(name).read_text())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mod = getattr(node, "module", "") or ",".join(a.name for a in node.names)
                assert "googleapiclient" not in mod  # the full API client would make writes easy; httpx only
