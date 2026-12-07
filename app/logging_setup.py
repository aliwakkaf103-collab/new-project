import json
import logging
import re
import sys


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {"ts": self.formatTime(record), "level": record.levelname,
                "logger": record.name, "msg": record.getMessage()}
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False)


_SECRET = re.compile(r"(gsk_|AIza|AQ\.|sk-or-|sk-ant-|sk-proj-|sk-|github_pat_|ghp_|hf_|cfut_)[A-Za-z0-9_\-\.]{12,}|\b\d{8,10}:[A-Za-z0-9_-]{30,}\b|Bearer\s+\S{12,}")


_EXTRA: set[str] = set()


def register_secret(value: str) -> None:
    """Exact-match scrubbing for secrets whose format we do not know (admin token, internal secrets)."""
    if value and len(value) >= 8:
        _EXTRA.add(value)


def redact(text: str) -> str:
    for v in _EXTRA:
        text = text.replace(v, "[مخفي]")
    return _SECRET.sub("[مخفي]", text)


class RedactFilter(logging.Filter):
    """Defense in depth: no API key or bot token can reach the logs, whatever a library prints."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
        except Exception:
            pass
        return True


def setup_logging(level: int = logging.INFO) -> None:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    h.addFilter(RedactFilter())
    root = logging.getLogger()
    root.handlers[:] = [h]
    root.setLevel(level)
