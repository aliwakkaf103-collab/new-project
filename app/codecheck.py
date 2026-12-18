"""Two independent checks for code the bot writes, before it is run or proposed:
- syntax_errors(): tree-sitter (tree-sitter-language-pack) parses the code in any of ~400 languages and counts syntax errors.
- security_issues(): bandit scans Python for dangerous patterns (shell=True, pickle, weak hashes, hard-coded secrets...).
Both are advisory layers on top of the forge's own static check and the E2B sandbox. Python syntax checking falls back to
stdlib `ast` when tree-sitter is unavailable so invalid Python cannot bypass the gate; other missing grammars or a missing
bandit return None/[] and say so, because those checks must not become a new way to fail."""
from __future__ import annotations

import ast
import asyncio
import json
import logging
import os
import sys
import tempfile

log = logging.getLogger("codecheck")
MAX_BYTES = 200_000
ALIASES = {"js": "javascript", "ts": "typescript", "py": "python", "sh": "bash", "shell": "bash", "c++": "cpp", "golang": "go",
           "rs": "rust", "rb": "ruby", "cs": "csharp", "c#": "csharp", "yml": "yaml", "md": "markdown"}


def _lang(name: str) -> str:
    n = (name or "").strip().lower().lstrip(".")
    return ALIASES.get(n, n)


def syntax_errors(language: str, code: str) -> int | None:
    """Number of syntax errors tree-sitter finds, 0 for clean code, None when the language/grammar is unavailable."""
    if not code or len(code.encode()) > MAX_BYTES:
        return None
    try:
        import tree_sitter_language_pack as ts
        r = ts.process(code, ts.ProcessConfig(_lang(language)))
        return int(r.metrics.error_count)
    except Exception as e:  # unknown language, grammar not downloadable offline, parser setup failure
        if _lang(language) == "python":
            # Repair and analysis must not fail open when the optional grammar is
            # unavailable. The stdlib parser provides the same fail-closed gate.
            try:
                ast.parse(code)
            except (SyntaxError, ValueError):
                return 1
            return 0
        log.info("syntax check skipped (%s): %s", language, type(e).__name__)
        return None


def guess_language(filename: str) -> str | None:
    try:
        import tree_sitter_language_pack as ts
        return ts.detect_language_from_path(filename)
    except Exception:
        return None


async def security_issues(code: str, min_severity: str = "MEDIUM") -> list[dict] | None:
    """Bandit findings at or above min_severity for Python code: [{id, severity, text, line}]. None when bandit cannot run."""
    if len(code.encode()) > MAX_BYTES:
        return None
    rank = {"LOW": 1, "MEDIUM": 2, "HIGH": 3}
    fd, path = tempfile.mkstemp(suffix=".py")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(code)
        proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "bandit", "-q", "-f", "json", path,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
        res = json.loads(out.decode() or "{}").get("results", [])
    except Exception as e:
        log.info("bandit skipped: %s", type(e).__name__)
        return None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    floor = rank[min_severity]
    return [{"id": r["test_id"], "severity": r["issue_severity"], "text": r["issue_text"], "line": r["line_number"]}
            for r in res if rank.get(r["issue_severity"], 0) >= floor]
