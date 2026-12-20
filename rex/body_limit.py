"""Candidate rex/body_limit.py — per-route REST body caps (bytes).

Grounded in measure_body_limits.py (main b73dd2e field caps). Restore is
exempt: own backups legitimately exceed any finite cap derivable from code
(50MiB of files alone ~= 69.9M base64 chars; history sections uncapped), so
a finite restore cap would break own-backup restore. Restore stays
auth+CSRF gated; revisit once export sections get caps.
"""
from __future__ import annotations
import re

DEFAULT_BODY_LIMIT = 1_048_576   # 1MiB, >14x largest bounded default model (74,580)
LARGE_BODY_LIMIT = 7_200_000     # > measured max 7,100,637 + ~99KB formatting margin
LARGE_PATHS = frozenset({
    "/api/files", "/api/documents/create", "/api/import/preview",
    "/api/tools/execute", "/api/approvals", "/api/specialists/review",
})
# Dict-payload routes that can legitimately carry file.create content:
LARGE_PATTERNS = (
    re.compile(r"^/api/approvals/[^/]+/execute$"),
    re.compile(r"^/api/long-tasks/[^/]+/tools$"),
)
EXEMPT_PATHS = frozenset({"/api/restore", "/api/restore/preview"})

def body_limit_for(path: str) -> int | None:
    if path in EXEMPT_PATHS:
        return None
    if path in LARGE_PATHS or any(p.match(path) for p in LARGE_PATTERNS):
        return LARGE_BODY_LIMIT
    return DEFAULT_BODY_LIMIT

def content_length_exceeds(path: str, content_length: str | None) -> bool:
    limit = body_limit_for(path)
    if limit is None or content_length is None:
        return False
    try:
        return int(content_length) > limit
    except ValueError:
        return True  # malformed Content-Length fails closed

class BodyLimitMiddleware:
    """Pure ASGI: rejects over-limit bodies with 413 before the app runs.

    Buffers at most limit+1 bytes (bounded), replays the body downstream.
    Chunked bodies without Content-Length are caught by the same count.
    """
    def __init__(self, app):
        self.app = app
    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") not in {"POST","PUT","PATCH"}:
            return await self.app(scope, receive, send)
        limit = body_limit_for(scope.get("path", ""))
        if limit is None:
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        raw_cl = headers.get(b"content-length")
        if raw_cl is not None and content_length_exceeds(scope["path"], raw_cl.decode("latin-1")):
            return await self._reject(send)
        chunks, total = [], 0
        while True:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            chunk = msg.get("body", b"")
            total += len(chunk)
            if total > limit:
                return await self._reject(send)
            chunks.append(chunk)
            if not msg.get("more_body"):
                break
        body = b"".join(chunks)
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}
        return await self.app(scope, replay, send)
    @staticmethod
    async def _reject(send):
        payload = b'{"detail":"request body too large"}'
        await send({"type":"http.response.start","status":413,
                    "headers":[(b"content-type",b"application/json"),
                               (b"content-length",str(len(payload)).encode())]})
        await send({"type":"http.response.body","body":payload})
