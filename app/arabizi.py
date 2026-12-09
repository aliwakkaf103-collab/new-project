"""Arabizi -> Arabic for MATCHING only (tree 3.2.2). When Ali writes «3tini soura l shams» the deterministic layers
(images, smalltalk, apk, voice) must hear «عطيني صورة الشمس», not fall through to the model. Transliteration is
ambiguous, so candidates() yields a bounded set of variants (s→س/ص, h→ه/ح, t→ت/ط, d→د/ض, z→ز/ظ, medial e→ي/drop,
final a→ا/ه, final e→ي/ه) and each matcher takes the first variant that matches. The original text is never changed
for replies, memory or logs. English stays English: candidates() yields nothing unless the text looks like Arabizi
(a chat keyword like shu/bdi or a digit word like 3tini)."""
from __future__ import annotations

import heapq
import itertools
import re

from app.langdetect import _AR, _DIGIT_STRONG, _DIGIT_WORD, _KW, _LAT

_DIGRAPHS = {"sh": "ش", "kh": "خ", "gh": "غ", "ch": "تش", "th": "ث", "dh": "ذ", "ts": "تس",
             "oo": "و", "ou": "و", "ee": "ي", "ii": "ي", "aa": "ا"}
_DIGITS = {"2": "ء", "3": "ع", "5": "خ", "6": "ط", "7": "ح", "8": "غ"}
_FIXED = {"a": "ا", "b": "ب", "f": "ف", "g": "ج", "i": "ي", "j": "ج", "k": "ك", "l": "ل", "m": "م", "n": "ن",
          "o": "و", "p": "ب", "q": "ق", "r": "ر", "u": "و", "v": "ف", "w": "و", "x": "كس", "y": "ي"}
_FORK = {"s": ("س", "ص"), "h": ("ه", "ح"), "t": ("ت", "ط"), "d": ("د", "ض"), "z": ("ز", "ذ", "ظ")}  # Levantine z is usually ز, then ذ (zakkerni = ذكرني), ظ rare
MAX_FORKS_PER_TOKEN = 3
MAX_VARIANTS = 96
_WORD = re.compile(r"[a-z0-9]+")
KEEP_LATIN = {"apk", "xo", "html", "pdf", "docx", "xlsx", "pptx", "mp3", "mp4", "wifi", "url", "ai", "app", "web",
              "css", "js", "py", "zip", "png", "jpg", "jpeg", "gif", "svg", "json", "csv", "sms", "usb", "gps", "tv", "pc"}


def looks_arabizi(text: str) -> bool:
    """Latin-dominant chat with at least one Arabizi signal (keyword or digit letter). Arabic and plain English are out."""
    t = (text or "").strip()
    if not t or not _LAT.search(t) or _AR.search(t):
        return False
    words = re.findall(r"[A-Za-z0-9']+", t)
    kw = sum(1 for w in words if _KW.fullmatch(w))
    dg = sum(1 for w in words if _DIGIT_WORD.fullmatch(w))
    strong = sum(1 for w in words if _DIGIT_STRONG.fullmatch(w))
    return kw >= 1 or strong >= 1 or dg >= 2


def _token_variants(tok: str) -> list[str]:
    units: list[tuple[str, ...]] = []
    i, forks = 0, 0
    while i < len(tok):
        ch = tok[i]
        if ch in _DIGITS:
            units.append((_DIGITS[ch],))
            i += 1
            continue
        pair = tok[i:i + 2]
        if pair in _DIGRAPHS:
            units.append((_DIGRAPHS[pair],))
            i += 2
            continue
        if len(pair) == 2 and pair[0] == pair[1] and ch.isalpha() and ch not in "aeiou":
            base = _FORK.get(ch, (_FIXED.get(ch, ch),))[0]  # «3anne» reads عني first, عنّي as the deviation
            units.append((base, base * 2))
            i += 2
            continue
        last = i == len(tok) - 1
        if ch == "i" and i == 0:  # initial i is usually ا/إ (insa -> انسى), sometimes ي
            units.append(("ا", "ي"))
            i += 1
            continue
        if ch == "e":
            units.append(("ي", "ه") if last else (("ي", "") if forks < MAX_FORKS_PER_TOKEN else ("ي",)))
            forks += 0 if last else 1
            i += 1
            continue
        if ch == "o" and not last and forks < MAX_FORKS_PER_TOKEN:  # medial o: usually و (سورا), sometimes dropped (bokra = بكرا)
            units.append(("و", ""))
            forks += 1
            i += 1
            continue
        if ch == "a":
            if last:
                units.append(("ا", "ه", "ي"))
            elif forks < MAX_FORKS_PER_TOKEN:  # medial a: usually a fatHa (شمس); a real alef (باب، مكتوبة baab عادة) is the deviation
                units.append(("", "ا"))
                forks += 1
            else:
                units.append(("ا",))
            i += 1
            continue
        if ch in _FORK and forks < MAX_FORKS_PER_TOKEN:
            units.append(_FORK[ch])
            forks += 1
            i += 1
            continue
        if ch in _FORK:
            units.append((_FORK[ch][0],))
            i += 1
            continue
        if ch in _FIXED:
            units.append((_FIXED[ch],))
        i += 1
    if not units:
        return [tok]
    return ["".join(p) for p in itertools.product(*units)]


def candidates(text: str, cap: int = MAX_VARIANTS) -> list[str]:
    """Up to `cap` Arabic transliteration variants, most-likely first; [] unless the text looks like Arabizi.
    A standalone «l» attaches to the next token as the definite article (l shams -> الشمس)."""
    if not looks_arabizi(text) or len(text.split()) > 14:
        return []
    toks = [t for t in re.split(r"\s+", text.strip()) if t]
    out = []
    merged: list[list[str]] = []
    skip = False
    for i, tok in enumerate(toks):
        if skip:
            skip = False
            continue
        low = tok.lower()
        if low == "l" and i + 1 < len(toks) and _WORD.fullmatch(toks[i + 1].lower()):
            merged.append(["ال" + v for v in _token_variants(toks[i + 1].lower())])
            skip = True
            continue
        if low in KEEP_LATIN:
            merged.append([low])  # tech terms stay Latin: the matchers carry them as-is (apk, xo, pdf...)
        elif _WORD.fullmatch(low):
            merged.append(_token_variants(low))
        else:
            merged.append([tok])  # numbers, punctuation, anything non-Latin passes through
    # staged order: first choice everywhere, then every single-token deviation (the common case), then diagonal
    n = len(merged)
    seen = {(0,) * n}
    out.append(" ".join(m[0] for m in merged))
    for k in range(n):
        for j in range(1, len(merged[k])):
            idx = (0,) * k + (j,) + (0,) * (n - k - 1)
            if idx not in seen and len(out) < cap:
                seen.add(idx)
                out.append(" ".join(merged[i][idx[i]] for i in range(n)))
    heap = []
    for k in range(n):
        for j in range(1, len(merged[k])):
            idx = (0,) * k + (j,) + (0,) * (n - k - 1)
            heapq.heappush(heap, (j, idx))
    while heap and len(out) < cap:
        _, idx = heapq.heappop(heap)
        for k in range(n):
            if idx[k] + 1 < len(merged[k]):
                nxt = idx[:k] + (idx[k] + 1,) + idx[k + 1:]
                if nxt not in seen:
                    seen.add(nxt)
                    out.append(" ".join(merged[i][nxt[i]] for i in range(n)))
                    heapq.heappush(heap, (sum(nxt), nxt))
                    if len(out) >= cap:
                        break
    return out


def first_match(fn, text: str):
    """fn on the text as-is, then on each Arabizi variant; first non-None wins. fn receives normalized text."""
    r = fn(text)
    if r is not None:
        return r
    for cand in candidates(text):
        r = fn(cand)
        if r is not None:
            return r
    return None
