"""Disabled-by-default OCR + semantic search seams. No model/engine bundled."""
from __future__ import annotations

import math
import re
import unicodedata

OCR_ENABLED = False
SEMANTIC_ENABLED = False
_DIAC = re.compile(r"[\u064b-\u0652\u0670\u0640]")


def normalize_arabic(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    t = _DIAC.sub("", t)
    for a, b in [("إ", "ا"), ("أ", "ا"), ("آ", "ا"), ("ى", "ي"),
                 ("ة", "ه"), ("ؤ", "و"), ("ئ", "ي")]:
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", t).strip().lower()


def chunk_text(text: str, max_chars: int = 1200, overlap: int = 120):
    if max_chars < 100 or overlap < 0 or overlap >= max_chars:
        raise ValueError("bad_chunk")
    text = (text or "").strip()
    out = []
    i = 0
    while i < len(text):
        out.append(text[i:i + max_chars])
        if i + max_chars >= len(text):
            break
        i += max_chars - overlap
    return out


class DisabledError(RuntimeError):
    pass


def ocr_image(*_a, **_k):
    if not OCR_ENABLED:
        raise DisabledError("ocr_disabled")
    raise DisabledError("ocr_engine_not_configured")


def embed_texts(*_a, **_k):
    if not SEMANTIC_ENABLED:
        raise DisabledError("semantic_disabled")
    raise DisabledError("embedding_model_not_configured")


def cosine(a, b):
    if len(a) != len(b) or not a:
        raise ValueError("bad_vector")
    d = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return d / (na * nb) if na and nb else 0.0


def owner_scoped_search(owner_id, query_vec, rows, limit=5):
    """rows: dicts owner_id/id/vector. Foreign rows never returned."""
    scored = [
        (cosine(query_vec, r["vector"]), r["id"])
        for r in rows if r.get("owner_id") == owner_id
    ]
    return [i for _, i in sorted(scored, reverse=True)[:max(1, min(limit, 50))]]


def fuse_ranks(keyword_ids, semantic_ids, k=60):
    score = {}
    for rank, i in enumerate(keyword_ids):
        score[i] = score.get(i, 0) + 1 / (k + rank + 1)
    for rank, i in enumerate(semantic_ids):
        score[i] = score.get(i, 0) + 1 / (k + rank + 1)
    return [i for i, _ in sorted(score.items(), key=lambda x: -x[1])]


def delete_owner_chunks(owner_id, rows):
    return [r for r in rows if r.get("owner_id") != owner_id]
