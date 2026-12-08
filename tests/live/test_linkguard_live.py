"""Live OpenPhish feed check for linkguard (7.2.3). Run: pytest tests/live/test_linkguard_live.py -m live
No key needed: the community feed is open. example.com must not be listed."""
import pytest

from app.linkguard import load_blocklist, refresh_blocklist

pytestmark = pytest.mark.live


def test_openphish_feed_downloads_and_parses(tmp_path):
    n = refresh_blocklist(tmp_path / "bl.txt")
    assert n >= 50 and "example.com" not in load_blocklist(tmp_path / "bl.txt")
