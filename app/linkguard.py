"""7.2.3: screen links in mail before showing it. Two layers, both fail-open:
deterministic local red flags (IP host, userinfo, punycode, odd port) and a daily-refreshed
blocklist of phishing hosts (OpenPhish community feed, free, no key — refreshed by the ops
daily job; URLhaus was the tree's first pick but its API is key-only and its open CSV exports
are gone, verified 9 كانون الأول 2026). Findings are shown as a plain warning; the content
itself is never blocked, and a missing or stale blocklist only means that layer is skipped."""
from __future__ import annotations

import ipaddress
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("linkguard")

BLOCKLIST_URL = "https://openphish.com/feed.txt"  # community feed, ~15 KB, no key
BLOCKLIST_MAX_AGE_DAYS = 3  # older than this the layer says so instead of pretending fresh


_URL_RE = re.compile(r"https?://[^\s«»\"'<>)\]]+")


def extract_urls(text: str) -> list[str]:
    """Distinct http(s) URLs in display order, trailing punctuation stripped."""
    seen, out = set(), []
    for m in _URL_RE.finditer(text or ""):
        u = m.group(0).rstrip(".,;:!?،؛؟")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def local_flags(url: str) -> list[str]:
    """Reasons a URL looks suspicious on its own, no network. Empty list = nothing local."""
    reasons = []
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return ["رابط مكسور الصيغة"]
    if not host:
        return ["رابط بلا مضيف"]
    try:
        ipaddress.ip_address(host)
        reasons.append("المضيف رقم IP مو اسم موقع")
    except ValueError:
        pass
    if parts.username or parts.password:
        reasons.append("الرابط فيه اسم مستخدم مدمج (حيلة تصيّد شائعة)")
    if host.startswith("xn--") or ".xn--" in host:
        reasons.append("اسم بأحرف مشفّرة (punycode) ممكن ينسّق اسم موقع معروف")
    if parts.port not in (None, 80, 443):
        reasons.append(f"منفذ غير اعتيادي ({parts.port})")
    return reasons


def refresh_blocklist(path: str | Path, fetch_fn=None) -> int:
    """Download the feed and store the distinct hosts, one per line. Returns the host count.
    Raises on fetch/parse failure; the caller keeps the old file (fail-open)."""
    if fetch_fn is None:
        from app.safefetch import guarded_get
        fetch_fn = guarded_get
    raw = fetch_fn(BLOCKLIST_URL).decode("utf-8", "replace")
    hosts = set()
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            h = urlsplit(line).hostname
        except ValueError:
            continue
        if h:
            hosts.add(h.lower())
    if len(hosts) < 50:  # a sane feed has hundreds; a junk answer must not wipe the list
        raise RuntimeError(f"blocklist too small: {len(hosts)}")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(sorted(hosts)) + "\n")
    return len(hosts)


def load_blocklist(path: str | Path) -> frozenset[str]:
    """The stored hosts, or an empty set when no file exists yet (layer skipped)."""
    try:
        return frozenset(ln.strip() for ln in Path(path).read_text().splitlines() if ln.strip())
    except OSError:
        return frozenset()


def blocklist_age_days(path: str | Path, now_ts: float) -> float | None:
    try:
        import os
        return (now_ts - os.path.getmtime(path)) / 86400
    except OSError:
        return None


def _listed(host: str, blocklist: frozenset[str]) -> bool:
    """Host or any parent domain in the list (bad.example.com matches example.com)."""
    labels = host.lower().split(".")
    for i in range(len(labels) - 1):
        if ".".join(labels[i:]) in blocklist:
            return True
    return False


def screen_text(text: str, blocklist: frozenset[str] = frozenset()) -> list[tuple[str, list[str]]]:
    """(url, reasons) for every suspicious URL in text. Pure and synchronous: the list is local."""
    findings = []
    for url in extract_urls(text):
        reasons = list(local_flags(url))
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            host = ""
        if host and blocklist and _listed(host, blocklist):
            reasons.append("مُدرج بقائمة OpenPhish للتصيّد")
        if reasons:
            findings.append((url, reasons))
    return findings


def format_warning(findings: list[tuple[str, list[str]]], blocklist_fresh: bool = True) -> str:
    """The warning block shown above quoted mail text. Plain, no panic, says what it checked."""
    if not findings:
        return ""
    lines = ["⚠️ تنبيه روابط بهالرسالة (فحص تلقائي، مو تأكيد احتيال):"]
    for url, reasons in findings[:5]:
        try:
            host = urlsplit(url).hostname or url[:40]
        except ValueError:
            host = url[:40]
        lines.append(f"- {host}: " + "، ".join(reasons))
    if len(findings) > 5:
        lines.append(f"- و{len(findings) - 5} روابط تانية عليها ملاحظات")
    if not blocklist_fresh:
        lines.append("(قائمة التصيّد قديمة أو مو محدّثة، الملاحظات من الفحص المحلي بس.)")
    lines.append("إذا ما كنت متوقع هالرسالة، ما تكبس شي فيها.")
    return "\n".join(lines)
