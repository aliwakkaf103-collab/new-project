"""Item 8 CI check: outbound HTTP surfaces are an explicit reviewed list. A NEW module that talks HTTP
(or any module that follows redirects) fails here until it is either routed through app/safefetch.py
(for user-supplied URLs) or added below with the reason its URLs are provider-controlled."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTTP = re.compile(r"\bhttpx\.|\brequests\.(get|post|put|head)|urllib\.request|aiohttp")
# module -> why it is allowed to call HTTP directly (fixed provider hosts, never a user-supplied URL)
REVIEWED = {
    "app/alerts.py": "fixed notification endpoints",
    "app/capabilities.py": "fixed internal escalation endpoint",
    "app/cfstore.py": "fixed Cloudflare API host",
    "app/gcal.py": "fixed Google API hosts",
    "app/ghub.py": "fixed api.github.com host, GET only (11.2.4)",
    "app/images.py": "provider-returned image URLs (documented, v3.82)",
    "app/libadd.py": "fixed PyPI/GitHub hosts",
    "app/libwatch.py": "fixed PyPI host",
    "app/main.py": "self health check on own public URL",
    "app/projectbot.py": "fixed Telegram/GitHub hosts",
    "app/safefetch.py": "the guard itself",
    "app/teamnote.py": "fixed internal endpoint",
    "app/weather.py": "fixed Open-Meteo hosts (geocoding-api/api.open-meteo.com), GET only",
    "app/prayer.py": "fixed api.aladhan.com host, GET only",
    "app/sun.py": "fixed api.aladhan.com host, GET only",
    "app/wiki.py": "fixed wikipedia.org hosts (ar/en), GET only",
    "app/hijri.py": "fixed api.aladhan.com host, GET only",
    "app/occasions.py": "fixed api.aladhan.com host, GET only",
    "app/qibla.py": "fixed api.aladhan.com host, GET only",
    "app/rainwatch.py": "fixed api.open-meteo.com host, GET only",
    "app/quran.py": "fixed api.alquran.cloud host, GET only",
    "app/rates.py": "fixed open.er-api.com host, GET only",
    "app/tools/gold.py": "fixed price-feed hosts",
    "app/tools/search.py": "search provider hosts + result pages",
    "app/voice.py": "fixed STT provider hosts",
}
REDIRECT_OK = {"app/safefetch.py", "app/images.py", "app/tools/search.py"}


def modules():
    for p in list((ROOT / "app").rglob("*.py")) + list((ROOT / "bots").rglob("*.py")):
        yield p.relative_to(ROOT).as_posix(), p.read_text(encoding="utf-8")


def test_no_unreviewed_http_module():
    bad = [n for n, s in modules() if HTTP.search(s) and n not in REVIEWED]
    assert not bad, f"new HTTP surface needs review (use app/safefetch.guarded_get for user URLs): {bad}"


def test_redirect_following_only_in_reviewed_modules():
    bad = [n for n, s in modules() if "follow_redirects=True" in s and n not in REDIRECT_OK]
    assert not bad, bad


def test_feeds_use_guarded_fetch():
    assert "guarded_get" in (ROOT / "app/feeds.py").read_text(encoding="utf-8")
