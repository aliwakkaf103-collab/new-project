"""Telegram text is sent as plain text (no parse mode), so markdown symbols would show literally. tidy() turns the usual model
markdown into clean readable plain text: headers, bold, bullets, links and tables. Code fences are left exactly as written."""
from __future__ import annotations

import re

_FENCE = re.compile(r"(```.*?```)", re.S)
_ROW = re.compile(r"^\s*\|.*\|\s*$")
_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _tables(text: str) -> str:
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        if _ROW.match(lines[i]) and i + 1 < len(lines) and _SEP.match(lines[i + 1]):
            head, i = _cells(lines[i]), i + 2
            while i < len(lines) and _ROW.match(lines[i]):
                c = _cells(lines[i])
                rest = "، ".join(f"{h}: {v}" for h, v in zip(head[1:], c[1:], strict=False) if v)
                out.append(f"• {c[0]}" + (f": {rest}" if rest else ""))
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _plain(seg: str) -> str:
    seg = _tables(seg)
    seg = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", r"\1: \2", seg)
    seg = re.sub(r"^\s{0,3}#{1,6}\s*(.+?)\s*#*\s*$", lambda m: "\n" + m.group(1).strip(" *_") + ("" if m.group(1).rstrip().endswith((":", "؟", "?", ".")) else ":"), seg, flags=re.M)
    seg = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), seg)
    seg = re.sub(r"(?<!\*)\*(?![\s\*])([^*\n]+?)(?<![\s\*])\*(?!\*)", r"\1", seg)
    seg = re.sub(r"^(\s*)[\*\-+]\s+", lambda m: ("  " if len(m.group(1)) >= 2 else "") + "• ", seg, flags=re.M)
    seg = re.sub(r"^\s*([-*_]\s*){3,}$", "", seg, flags=re.M)
    seg = re.sub(r"[ \t]+\n", "\n", seg)
    return re.sub(r"\n{3,}", "\n\n", seg)


def tidy(text: str) -> str:
    if not text:
        return text
    parts = _FENCE.split(text)
    return "".join(p if i % 2 else _plain(p) for i, p in enumerate(parts)).strip("\n")
