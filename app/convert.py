"""Offline unit conversion, no key, no network (Ali Dec 9: «ضيفي أدوات تكاملات ميزات شغل شغل»). «حول 10 كم لميل»
and «20 كغ بالرطل» and «32 فهرنهايت كم درجة» answer with REAL arithmetic; the model never converts from memory.
Length, weight and temperature. «كيلو/كم» resolve by the target's dimension (ميل -> distance, رطل -> weight).
A question without two units passes through."""
from __future__ import annotations

import re

ASK = re.compile(r"^[\s\S]*?(حوّل|حول|قديش|كم\s+يساوي)")
NUM = r"(\d+(?:[.,]\d+)?)"
_LEN = {"كيلومترات": 1000.0, "كيلومتر": 1000.0, "كم": 1000.0, "ميل": 1609.344, "أميال": 1609.344, "اميال": 1609.344,
        "متر": 1.0, "أمتار": 1.0, "امتار": 1.0, "قدم": 0.3048, "أقدام": 0.3048, "اقدام": 0.3048,
        "سم": 0.01, "سنتيمتر": 0.01, "انش": 0.0254, "إنش": 0.0254}
_WGT = {"كغ": 1000.0, "كيلوغرام": 1000.0, "كيلوغرامات": 1000.0, "رطل": 453.59237, "أرطال": 453.59237,
        "ارطال": 453.59237, "باوند": 453.59237, "غرام": 1.0, "غرامات": 1.0, "أونصة": 28.3495, "اونصة": 28.3495}
_TMP = {"سلسيوس": "c", "مئوية": "c", "فهرنهايت": "f"}
_NAMES = {"كيلومتر": "كيلومتر", "كم": "كيلومتر", "كيلو": "كيلومتر", "ميل": "ميل", "أميال": "ميل", "اميال": "ميل",
          "متر": "متر", "أمتار": "متر", "امتار": "متر", "قدم": "قدم", "أقدام": "قدم", "اقدام": "قدم",
          "سم": "سنتيمتر", "سنتيمتر": "سنتيمتر", "انش": "إنش", "إنش": "إنش",
          "كغ": "كيلوغرام", "كيلوغرام": "كيلوغرام", "كيلوغرامات": "كيلوغرام", "رطل": "رطل", "أرطال": "رطل",
          "ارطال": "رطل", "باوند": "رطل", "غرام": "غرام", "غرامات": "غرام", "أونصة": "أونصة", "اونصة": "أونصة",
          "سلسيوس": "درجة مئوية", "مئوية": "درجة مئوية", "فهرنهايت": "فهرنهايت"}

_SRC = re.compile(NUM + r"\s*(كيلومترات|كيلومتر|كيلو|كم|ميل|أميال|اميال|متر|أمتار|امتار|قدم|أقدام|اقدام|سم|سنتيمتر|انش|إنش|كغ|كيلوغرامات|كيلوغرام|رطل|أرطال|ارطال|باوند|غرامات|غرام|أونصة|اونصة|سلسيوس|مئوية|فهرنهايت)")
CLAIM = re.compile(r"^[\s\S]*?" + _SRC.pattern)  # a number+unit pair: what the skill can actually answer

_TGT = re.compile(r"(?:لـ?|بـ?|الى|إلى|بال|كم)\s*(كيلومتر|كيلو|ميل|متر|قدم|سم|سنتيمتر|انش|إنش|كغ|كيلوغرام|رطل|باوند|غرام|أونصة|اونصة|سلسيوس|مئوية|فهرنهايت|درجة)")


def _kind(unit: str, other: str) -> str | None:
    """unit's dimension; ambiguous كيلو/كم/درجة resolve from the other unit's dimension."""
    if unit in _LEN:
        return "len"
    if unit in _WGT:
        return "wgt"
    if unit in _TMP:
        return "tmp"
    if unit == "كيلو":
        return "len" if other in _LEN or other in ("ميل", "متر", "قدم") else "wgt" if other in _WGT else None
    if unit == "درجة":
        return "tmp" if other in _TMP else None
    return None


def _fmt(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".") if abs(x) < 1000 else f"{x:,.0f}"


def convert(text: str) -> str | None:
    ms, mt = _SRC.search(text), _TGT.search(text)
    if not ms or not mt:
        return None
    val = float(ms.group(1).replace(",", "."))
    src, tgt = ms.group(2), mt.group(1)
    tgt = {"درجة": "مئوية"}.get(tgt, tgt)  # «كم درجة» asks for Celsius
    ks, kt = _kind(src, tgt), _kind(tgt, src)
    if src == "كيلو":
        ks = "len" if (kt == "len") else "wgt" if kt == "wgt" else None
    if ks is None or kt is None or ks != kt:
        return None
    if ks == "len":
        table = dict(_LEN, كيلو=1000.0)
        out = val * table[src] / table[tgt]
    elif ks == "wgt":
        table = dict(_WGT, كيلو=1000.0)
        out = val * table[src] / table[tgt]
    else:
        if src in _TMP and _TMP[src] == "c":
            out = val * 9 / 5 + 32
        else:
            out = (val - 32) * 5 / 9
    src_name = ("كيلومتر" if ks == "len" else "كيلوغرام") if src == "كيلو" else _NAMES[src]
    tgt_name = ("كيلومتر" if kt == "len" else "كيلوغرام") if tgt == "كيلو" else _NAMES[tgt]
    return f"{_fmt(val)} {src_name} = {_fmt(out)} {tgt_name}."


class ConvertSkill:
    """Deterministic claim: unit conversions get real arithmetic, never a model guess."""

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        from app.arabizi import candidates as _ar_cands
        work = text.strip()
        if not ASK.search(work):
            work = next((v for v in _ar_cands(work) if ASK.search(v)), None)
            if work is None:
                return None
        return convert(work)
