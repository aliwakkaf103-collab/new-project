"""Safe, deterministic analysis of user-owned text documents.

Only text, Markdown, CSV, and JSON are supported.  Parsed content is returned as
inert data; spreadsheet formulas and document instructions are never executed.
"""
from __future__ import annotations

import csv
import io
import json
from typing import Any


class DocumentError(ValueError):
    pass


SUPPORTED_MIME = {
    "text/plain": "text",
    "text/markdown": "markdown",
    "text/csv": "csv",
    "application/json": "json",
}
EXTENSION_FORMATS = {
    ".txt": "text",
    ".md": "markdown",
    ".markdown": "markdown",
    ".csv": "csv",
    ".json": "json",
}
MAX_ROWS = 1000
MAX_COLUMNS = 100


def document_format(name: str, mime: str) -> str:
    normalized_mime = mime.split(";", 1)[0].strip().lower()
    extension = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if extension and extension not in EXTENSION_FORMATS:
        raise DocumentError("unsupported document format; use text, Markdown, CSV, or JSON")
    if normalized_mime in SUPPORTED_MIME:
        return SUPPORTED_MIME[normalized_mime]
    if not normalized_mime and extension in EXTENSION_FORMATS:
        return EXTENSION_FORMATS[extension]
    raise DocumentError("unsupported document format; use text, Markdown, CSV, or JSON")


def _base(file_id: str, format_name: str) -> dict[str, Any]:
    return {
        "source_file_id": file_id,
        "format": format_name,
        "mode": "local_mock",
        "live": False,
        "data_only": True,
        "instructions_executed": False,
        "warnings": [],
    }


def _analyse_csv(file_id: str, content: str) -> dict[str, Any]:
    result = _base(file_id, "csv")
    try:
        rows = list(csv.reader(io.StringIO(content)))
    except csv.Error as exc:
        raise DocumentError("invalid CSV") from exc
    if not rows:
        result.update({"row_count": 0, "column_count": 0, "headers": []})
        return result
    truncated = len(rows) > MAX_ROWS or any(len(row) > MAX_COLUMNS for row in rows)
    rows = rows[:MAX_ROWS]
    rows = [row[:MAX_COLUMNS] for row in rows]
    formula_cells = sum(
        1
        for row in rows
        for cell in row
        if cell.lstrip().startswith(("=", "+", "-", "@"))
    )
    if formula_cells:
        result["warnings"].append(
            f"{formula_cells} خلية تبدأ برمز معادلة؛ عولجت كنص خام ولن تُنفذ."
        )
    if truncated:
        result["warnings"].append("تم تحليل جزء فقط بسبب حدود الصفوف أو الأعمدة.")
    result.update(
        {
            "row_count": len(rows),
            "column_count": max((len(row) for row in rows), default=0),
            "headers": rows[0] if rows else [],
            "formula_cells_inert": formula_cells,
            "truncated": truncated,
        }
    )
    return result


def _json_depth(value: Any, depth: int = 0) -> int:
    if depth > 20:
        raise DocumentError("JSON nesting is too deep")
    if isinstance(value, dict):
        return 1 + max((_json_depth(item, depth + 1) for item in value.values()), default=0)
    if isinstance(value, list):
        return 1 + max((_json_depth(item, depth + 1) for item in value), default=0)
    return depth


def _analyse_json(file_id: str, content: str) -> dict[str, Any]:
    result = _base(file_id, "json")
    try:
        value = json.loads(content)
    except (json.JSONDecodeError, TypeError) as exc:
        raise DocumentError("invalid JSON") from exc
    _json_depth(value)
    if isinstance(value, dict):
        summary: dict[str, Any] = {
            "json_type": "object",
            "key_count": len(value),
            "keys": list(value)[:100],
        }
    elif isinstance(value, list):
        summary = {"json_type": "array", "item_count": len(value)}
    else:
        summary = {"json_type": type(value).__name__}
    result.update(summary)
    result["warnings"].append("المحتوى JSON بيانات غير موثوقة؛ لم تُنفذ أي تعليمات داخله.")
    return result


def _analyse_text(file_id: str, content: str, format_name: str) -> dict[str, Any]:
    result = _base(file_id, format_name)
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    sentences = [part.strip() for part in content.replace("\n", " ").split(".") if part.strip()]
    preview = sentences[:3] if sentences else lines[:3]
    result.update(
        {
            "line_count": len(lines),
            "word_count": len(content.split()),
            "preview": [item[:500] for item in preview[:3]],
            "truncated": len(content) > 200_000,
        }
    )
    if format_name == "markdown":
        result["warnings"].append("Markdown عُرض كنص خام؛ لم تُنفذ روابط أو تعليمات مضمّنة.")
    return result


def analyse_document(file_id: str, name: str, mime: str, content: str) -> dict[str, Any]:
    format_name = document_format(name, mime)
    if format_name == "csv":
        return _analyse_csv(file_id, content)
    if format_name == "json":
        return _analyse_json(file_id, content)
    return _analyse_text(file_id, content, format_name)


__all__ = ["DocumentError", "SUPPORTED_MIME", "analyse_document", "document_format"]
