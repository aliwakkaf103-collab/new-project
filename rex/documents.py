"""Bounded, deterministic, inert analysis of user-owned documents.

Text, Markdown, CSV, JSON, PDF, DOCX, and XLSX are supported.  Binary office
files are inspected as data only: macros, active content, unsafe archives, and
external links are rejected before a parser is allowed to process them.  No
formula, script, link, or instruction embedded in a document is executed.
"""
from __future__ import annotations

import base64
import binascii
import csv
import difflib
import hashlib
import io
import json
import re
import zipfile
from typing import Any, Iterable

from defusedxml import ElementTree as SafeET


class DocumentError(ValueError):
    def __init__(self, message: str, code: str = "invalid_document"):
        super().__init__(message)
        self.code = code


SUPPORTED_MIME = {
    "text/plain": "text",
    "text/markdown": "markdown",
    "text/csv": "csv",
    "application/json": "json",
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
}
EXTENSION_FORMATS = {
    ".txt": "text",
    ".md": "markdown",
    ".markdown": "markdown",
    ".csv": "csv",
    ".json": "json",
    ".pdf": "pdf",
    ".docx": "docx",
    ".xlsx": "xlsx",
}
BINARY_FORMATS = {"pdf", "docx", "xlsx"}
TEXT_FORMATS = {"text", "markdown", "csv", "json"}
OVERVIEW_KEYS = (
    "page_count", "pages", "sheet_count", "sheets", "paragraph_count",
    "table_count", "section_count", "formula_cells_inert",
)
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_CREATED_DOCUMENT_BYTES = 1024 * 1024
MAX_CONVERTED_DOCUMENT_BYTES = 1024 * 1024
DEFAULT_FILE_RETENTION_SECONDS = 7 * 24 * 60 * 60
MAX_FILE_RETENTION_SECONDS = 365 * 24 * 60 * 60
MAX_RETAINED_EXTRACTED_CHARS = 200_000
MAX_COMPARISON_CHANGES = 200
MAX_COMPARISON_TEXT_CHARS = 500
EDITABLE_FORMATS = {"text", "markdown", "csv", "json"}
FORMAT_MIME = {
    "text": "text/plain",
    "markdown": "text/markdown",
    "csv": "text/csv",
    "json": "application/json",
}
FORMAT_EXTENSION = {
    "text": ".txt",
    "markdown": ".md",
    "csv": ".csv",
    "json": ".json",
}
MAX_ARCHIVE_ENTRIES = 1000
MAX_ARCHIVE_EXPANDED_BYTES = 20 * 1024 * 1024
MAX_ARCHIVE_MEMBER_BYTES = 5 * 1024 * 1024
MAX_EXTRACTED_CHARS = 1_000_000
MAX_SEGMENTS = 5000
MAX_PAGES = 500
MAX_SHEETS = 100
MAX_ROWS = 1000
MAX_COLUMNS = 100
MAX_PARAGRAPHS = 2000
MAX_TABLES = 100
_MAX_ACTIVE_ZIP_PARTS = (
    "vbaproject.bin", "vba", "activex", "oleobject", "embeddings/",
    "externallinks/", "connections.xml", "webextensions/", "customui/",
)
_PDF_ACTIVE_MARKERS = (b"/JavaScript", b"/JS", b"/Launch", b"/EmbeddedFile", b"/RichMedia", b"/XFA")
_PDF_ACTIVE_KEYS = {"/JavaScript", "/JS", "/Launch", "/EmbeddedFile", "/RichMedia", "/XFA", "/OpenAction", "/AA"}


def _extension(name: str) -> str:
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


def document_format(name: str, mime: str) -> str:
    """Return the declared format, rejecting extension/MIME spoofing."""
    normalized_mime = mime.split(";", 1)[0].strip().lower()
    extension = _extension(name)
    if extension and extension not in EXTENSION_FORMATS:
        raise DocumentError("unsupported document format", "unsupported_format")
    extension_format = EXTENSION_FORMATS.get(extension)
    mime_format = SUPPORTED_MIME.get(normalized_mime)
    generic_mime = normalized_mime in {"", "application/octet-stream", "binary/octet-stream"}
    if extension_format and mime_format and extension_format != mime_format and not generic_mime:
        raise DocumentError("file extension and content type disagree", "type_spoofed")
    if extension_format:
        return extension_format
    if mime_format:
        return mime_format
    raise DocumentError("unsupported document format", "unsupported_format")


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


def _decode_content(content: str | bytes, encoding: str) -> tuple[bytes, str]:
    if isinstance(content, bytes):
        raw = content
    elif isinstance(content, str) and encoding == "base64":
        try:
            compact = "".join(content.split())
            raw = base64.b64decode(compact, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise DocumentError("invalid base64 file content", "invalid_base64") from exc
    elif isinstance(content, str):
        raw = content.encode("utf-8")
    else:
        raise DocumentError("file content must be text or base64", "invalid_content")
    if len(raw) > MAX_FILE_BYTES:
        raise DocumentError("file exceeds the raw upload limit", "file_too_large")
    return raw, encoding


def _zip_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    try:
        with archive.open(info) as handle:
            data = handle.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
    except (zipfile.BadZipFile, RuntimeError, OSError, EOFError) as exc:
        raise DocumentError("unsafe or unreadable archive member", "unsafe_archive") from exc
    if len(data) > MAX_ARCHIVE_MEMBER_BYTES:
        raise DocumentError("archive member exceeds the expansion limit", "archive_bomb")
    return data


def _zip_format(raw: bytes) -> str:
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise DocumentError("invalid ZIP container", "unsafe_archive") from exc
    with archive:
        infos = archive.infolist()
        if not infos or len(infos) > MAX_ARCHIVE_ENTRIES:
            raise DocumentError("archive entry limit exceeded", "archive_bomb")
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise DocumentError("duplicate archive member", "unsafe_archive")
        declared_total = 0
        actual_total = 0
        lowered_names = [name.lower() for name in names]
        if len(lowered_names) != len(set(lowered_names)):
            raise DocumentError("duplicate archive member", "unsafe_archive")
        for info in infos:
            name = info.filename
            lower = name.lower().replace("\\", "/")
            if (
                name.startswith(("/", "\\")) or ".." in lower.split("/")
                or info.flag_bits & 0x1
                or info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                or any(part in lower for part in _MAX_ACTIVE_ZIP_PARTS)
            ):
                raise DocumentError("active content or unsafe archive path", "active_content")
            declared_total += info.file_size
            if info.file_size > MAX_ARCHIVE_MEMBER_BYTES or declared_total > MAX_ARCHIVE_EXPANDED_BYTES:
                raise DocumentError("archive expansion limit exceeded", "archive_bomb")
            # Read every member through a bounded reader, not just XML files.
            # This also verifies CRC/encryption and catches forged size metadata.
            data = _zip_member(archive, info)
            actual_total += len(data)
            if actual_total > MAX_ARCHIVE_EXPANDED_BYTES:
                raise DocumentError("archive expansion limit exceeded", "archive_bomb")
            if lower.endswith((".xml", ".rels")):
                upper = data.upper()
                if re.search(br"<\s*!\s*(?:DOCTYPE|ENTITY)\b", upper) or re.search(
                    br"<\s*(?:[A-Z0-9_]+:)?(?:ALTCHUNK|OBJECT|CONTROL|OLEOBJECT|HLINKCLICK)\b",
                    upper,
                ):
                    raise DocumentError("active OOXML content is quarantined", "active_content")
                if lower.endswith(".rels"):
                    try:
                        relationships = SafeET.fromstring(data)
                    except Exception as exc:
                        raise DocumentError("invalid OOXML relationship", "invalid_office_file") from exc
                    if any(
                        str(relationship.attrib.get("TargetMode", "")).lower() == "external"
                        for relationship in relationships
                    ):
                        raise DocumentError("external OOXML relationships are quarantined", "active_content")
        if "word/document.xml" in names:
            expected = "docx"
        elif "xl/workbook.xml" in names:
            expected = "xlsx"
        else:
            raise DocumentError("ZIP archives are quarantined; only DOCX/XLSX are accepted", "archive_quarantined")
        if "[Content_Types].xml" not in names:
            raise DocumentError("office content types are missing", "invalid_office_file")
        content_types = _zip_member(archive, archive.getinfo("[Content_Types].xml"))
        try:
            root = SafeET.fromstring(content_types)
        except Exception as exc:
            raise DocumentError("invalid office content types", "invalid_office_file") from exc
        mime_text = content_types.decode("utf-8", "ignore").lower()
        if "macroenabled" in mime_text or "vba" in mime_text or "macroenabled" in " ".join(
            str(value) for value in root.attrib.values()
        ).lower():
            raise DocumentError("macro-enabled documents are quarantined", "active_content")
        return expected


def _detect_format(name: str, mime: str, raw: bytes) -> str:
    expected = document_format(name, mime)
    if raw.startswith(b"%PDF-"):
        detected = "pdf"
    elif raw.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        detected = _zip_format(raw)
    elif raw.startswith((b"\x1f\x8b", b"Rar!", b"7z\xbc\xaf", b"\xd0\xcf\x11\xe0")):
        raise DocumentError("archives and binary OLE files are quarantined", "archive_quarantined")
    elif b"\x00" in raw:
        raise DocumentError("binary content is quarantined", "binary_quarantined")
    elif expected in BINARY_FORMATS:
        raise DocumentError("binary signature does not match the declared format", "type_spoofed")
    else:
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DocumentError("text must be valid UTF-8", "invalid_text_encoding") from exc
        detected = expected
    if detected != expected:
        raise DocumentError("file content does not match its declared type", "type_spoofed")
    return detected


def _pdf_active(value: Any, depth: int = 0, seen: set[int] | None = None) -> bool:
    if depth > 20:
        return False
    if seen is None:
        seen = set()
    if id(value) in seen:
        return False
    seen.add(id(value))
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key) in _PDF_ACTIVE_KEYS or _pdf_active(item, depth + 1, seen):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_pdf_active(item, depth + 1, seen) for item in value)
    return False


def _process_pdf(raw: bytes) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if any(marker in raw for marker in _PDF_ACTIVE_MARKERS):
        raise DocumentError("PDF active content is quarantined", "active_content")
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw), strict=True)
    except Exception as exc:
        raise DocumentError("invalid or unsupported PDF", "invalid_pdf") from exc
    if reader.is_encrypted:
        raise DocumentError("encrypted PDFs are not supported", "encrypted_document")
    try:
        root = reader.trailer["/Root"]
        if _pdf_active(root):
            raise DocumentError("PDF active content is quarantined", "active_content")
        page_count = len(reader.pages)
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError("invalid PDF structure", "invalid_pdf") from exc
    if page_count > MAX_PAGES:
        raise DocumentError("PDF page limit exceeded", "document_too_large")
    pages: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    total_chars = 0
    for index, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            raise DocumentError(f"could not inspect PDF page {index}", "invalid_pdf") from exc
        total_chars += len(text)
        if total_chars > MAX_EXTRACTED_CHARS:
            raise DocumentError("extracted document text limit exceeded", "document_too_large")
        pages.append({"page": index, "text_length": len(text), "preview": text[:160]})
        if text.strip():
            segments.append({"locator": f"page {index}", "page": index, "text": text})
    return {
        "page_count": page_count,
        "pages": pages,
        "safety_status": "safe",
        "active_content": False,
    }, segments


def _process_docx(raw: bytes) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    try:
        from docx import Document

        document = Document(io.BytesIO(raw))
    except Exception as exc:
        raise DocumentError("invalid DOCX structure", "invalid_office_file") from exc
    paragraphs = list(document.paragraphs)
    tables = list(document.tables)
    if len(paragraphs) > MAX_PARAGRAPHS or len(tables) > MAX_TABLES:
        raise DocumentError("DOCX structure limit exceeded", "document_too_large")
    segments: list[dict[str, Any]] = []
    total_chars = 0

    def add(locator: str, text: str, **extra: Any) -> None:
        nonlocal total_chars
        if not text.strip():
            return
        total_chars += len(text)
        if total_chars > MAX_EXTRACTED_CHARS or len(segments) >= MAX_SEGMENTS:
            raise DocumentError("extracted document text limit exceeded", "document_too_large")
        segments.append({"locator": locator, "text": text, **extra})

    for index, paragraph in enumerate(paragraphs, start=1):
        add(f"paragraph {index}", paragraph.text, section=paragraph.style.name if paragraph.style else None)
    for table_index, table in enumerate(tables, start=1):
        for row_index, row in enumerate(table.rows, start=1):
            if row_index > MAX_ROWS:
                raise DocumentError("DOCX table row limit exceeded", "document_too_large")
            for cell_index, cell in enumerate(row.cells, start=1):
                if cell_index > MAX_COLUMNS:
                    raise DocumentError("DOCX table column limit exceeded", "document_too_large")
                add(
                    f"table {table_index} row {row_index} column {cell_index}", cell.text,
                    table=table_index, row=row_index, column=cell_index,
                )
    return {
        "paragraph_count": len(paragraphs),
        "table_count": len(tables),
        "section_count": len(document.sections),
        "safety_status": "safe",
        "active_content": False,
    }, segments


def _process_xlsx(raw: bytes) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    try:
        import openpyxl

        workbook = openpyxl.load_workbook(
            io.BytesIO(raw), read_only=True, data_only=False, keep_links=False
        )
    except Exception as exc:
        raise DocumentError("invalid XLSX structure", "invalid_office_file") from exc
    segments: list[dict[str, Any]] = []
    sheet_overview: list[dict[str, Any]] = []
    total_chars = 0
    total_formulas = 0
    try:
        if len(workbook.sheetnames) > MAX_SHEETS:
            raise DocumentError("XLSX sheet limit exceeded", "document_too_large")
        for worksheet in workbook.worksheets:
            declared_rows = worksheet.max_row or 0
            declared_columns = worksheet.max_column or 0
            row_limit = min(declared_rows, MAX_ROWS)
            column_limit = min(declared_columns, MAX_COLUMNS)
            row_count = 0
            column_count = 0
            formula_count = 0
            for row_index, row in enumerate(
                worksheet.iter_rows(min_row=1, max_row=row_limit, max_col=column_limit), start=1
            ):
                row_count += 1
                for column_index, cell in enumerate(row, start=1):
                    column_count = max(column_count, column_index)
                    value = getattr(cell, "value", None)
                    if value is None:
                        continue
                    text = value if isinstance(value, str) else str(value)
                    if getattr(cell, "data_type", None) == "f" or text.lstrip().startswith("="):
                        formula_count += 1
                    total_chars += len(text)
                    if total_chars > MAX_EXTRACTED_CHARS or len(segments) >= MAX_SEGMENTS:
                        raise DocumentError("extracted document text limit exceeded", "document_too_large")
                    coordinate = getattr(
                        cell, "coordinate", f"{openpyxl.utils.get_column_letter(column_index)}{row_index}"
                    )
                    segments.append({
                        "locator": f"{worksheet.title}!{coordinate}",
                        "sheet": worksheet.title,
                        "cell": coordinate,
                        "text": text,
                    })
            sheet_overview.append({
                "name": worksheet.title,
                "row_count": row_count,
                "column_count": column_count,
                "formula_cells_inert": formula_count,
                "truncated": declared_rows > MAX_ROWS or declared_columns > MAX_COLUMNS,
            })
            total_formulas += formula_count
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError("could not inspect XLSX sheets", "invalid_office_file") from exc
    finally:
        workbook.close()
    return {
        "sheet_count": len(sheet_overview),
        "sheets": sheet_overview,
        "formula_cells_inert": total_formulas,
        "safety_status": "safe",
        "active_content": False,
    }, segments


def _prepare(name: str, mime: str, content: str | bytes, content_encoding: str) -> dict[str, Any]:
    if content_encoding not in {"utf8", "base64"}:
        raise DocumentError("unsupported content encoding", "invalid_content")
    raw, _ = _decode_content(content, content_encoding)
    if not raw:
        raise DocumentError("file content is empty", "empty_file")
    format_name = _detect_format(name, mime, raw)
    prepared: dict[str, Any] = {
        "format": format_name,
        "size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "content_encoding": "base64" if format_name in BINARY_FORMATS else "utf8",
        "safety_status": "safe",
        "active_content": False,
        "_raw": raw,
        "_segments": [],
    }
    if format_name in BINARY_FORMATS:
        if format_name == "pdf":
            overview, segments = _process_pdf(raw)
        elif format_name == "docx":
            overview, segments = _process_docx(raw)
        else:
            overview, segments = _process_xlsx(raw)
        prepared.update(overview)
        prepared["_segments"] = segments
        prepared["content"] = base64.b64encode(raw).decode("ascii")
    else:
        try:
            prepared["content"] = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DocumentError("text must be valid UTF-8", "invalid_text_encoding") from exc
    return prepared


def prepare_document(
    name: str, mime: str, content: str | bytes, *, content_encoding: str = "utf8"
) -> dict[str, Any]:
    """Validate and inspect an upload, returning safe storage metadata."""
    prepared = _prepare(name, mime, content, content_encoding)
    return {key: value for key, value in prepared.items() if not key.startswith("_")}


def create_document(
    name: str, content: str | bytes, *, format_name: str | None = None,
    mime: str | None = None, content_encoding: str = "utf8",
) -> dict[str, Any]:
    """Create an inert, editable UTF-8 document without executing its content.

    Creation is deliberately limited to text, Markdown, CSV, and JSON. Binary
    office/PDF creation and every form of code or macro execution remain outside
    this boundary. The returned mapping is safe to store through ``Store.add_file``.
    """
    if not isinstance(name, str) or not name.strip() or len(name) > 180:
        raise DocumentError("invalid document name", "invalid_name")
    raw_name = name
    name = name.strip()
    if name != raw_name or name.replace("\\", "/").split("/")[-1] != name or any(
        ord(character) < 32 for character in name
    ):
        raise DocumentError("invalid document name", "invalid_name")
    if format_name is not None and format_name not in EDITABLE_FORMATS:
        raise DocumentError("only editable text formats can be created", "editable_format_required")
    if mime is None:
        if format_name is not None:
            mime = FORMAT_MIME[format_name]
        else:
            mime = ""
    declared = document_format(name, mime)
    if format_name is not None and declared != format_name:
        raise DocumentError("requested format does not match document type", "type_spoofed")
    if declared not in EDITABLE_FORMATS:
        raise DocumentError("only editable text formats can be created", "editable_format_required")
    resolved_mime = mime or FORMAT_MIME[declared]
    prepared = _prepare(name, resolved_mime, content, content_encoding)
    if prepared["size_bytes"] > MAX_CREATED_DOCUMENT_BYTES:
        raise DocumentError("created document exceeds the creation limit", "file_too_large")
    if declared == "json":
        try:
            value = json.loads(prepared["content"])
            _json_depth(value)
        except (json.JSONDecodeError, TypeError, DocumentError) as exc:
            raise DocumentError("invalid JSON", "invalid_json") from exc
    elif declared == "csv":
        try:
            list(csv.reader(io.StringIO(prepared["content"])))
        except csv.Error as exc:
            raise DocumentError("invalid CSV", "invalid_csv") from exc
    result = {key: value for key, value in prepared.items() if not key.startswith("_")}
    result.update({
        "source_file_id": None,
        "name": name,
        "mime": resolved_mime,
        "editable": True,
        "mode": "local_mock",
        "live": False,
        "data_only": True,
        "instructions_executed": False,
        "warnings": [],
    })
    return result


def _conversion_rows(value: Any) -> list[list[Any]]:
    """Return only JSON shapes that have an unambiguous CSV representation."""
    if isinstance(value, dict) and isinstance(value.get("rows"), list):
        value = value["rows"]
    if not isinstance(value, list) or not value:
        raise DocumentError("JSON-to-CSV conversion needs an array of rows", "conversion_unsupported")
    if all(isinstance(row, dict) for row in value):
        headers: list[str] = []
        for row in value:
            for key in row:
                if not isinstance(key, str):
                    raise DocumentError("JSON object keys must be strings", "conversion_unsupported")
                if key not in headers:
                    headers.append(key)
        return [headers] + [
            [_csv_cell(row.get(header)) for header in headers] for row in value
        ]
    if all(isinstance(row, list) for row in value):
        return [[_csv_cell(cell) for cell in row] for row in value]
    if all(not isinstance(row, (dict, list)) for row in value):
        return [["value"]] + [[_csv_cell(row)] for row in value]
    raise DocumentError("JSON-to-CSV conversion needs consistent rows", "conversion_unsupported")


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _converted_text(value: Any, source_format: str, target_format: str, content: str) -> str:
    if source_format in {"text", "markdown"} and target_format in {"text", "markdown"}:
        return content
    if target_format == "json":
        if source_format in {"text", "markdown"}:
            value = {
                "lines": [
                    {"line": index, "text": line}
                    for index, line in enumerate(content.splitlines(), start=1)
                ]
            }
        elif source_format == "csv":
            value = {"rows": list(csv.reader(io.StringIO(content)))}
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if target_format == "csv":
        if source_format == "csv":
            rows = list(csv.reader(io.StringIO(content)))
        elif source_format == "json":
            rows = _conversion_rows(value)
        else:
            rows = [["line", "text"]] + [
                [str(index), line] for index, line in enumerate(content.splitlines(), start=1)
            ]
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerows(rows)
        return output.getvalue()
    if source_format == "csv":
        return "\n".join(
            f"row {index}: " + " | ".join(row)
            for index, row in enumerate(csv.reader(io.StringIO(content)), start=1)
        )
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def convert_document(
    name: str, mime: str, content: str | bytes, target_format: str, *,
    content_encoding: str = "utf8", output_name: str | None = None,
) -> dict[str, Any]:
    """Convert bounded inert text formats without running document content.

    Text/Markdown conversion is line-oriented, CSV uses its rows, and JSON is
    treated as data. Binary office/PDF formats and ambiguous JSON-to-CSV shapes
    are rejected rather than silently losing structure.
    """
    if target_format not in EDITABLE_FORMATS:
        raise DocumentError("target format is not supported", "conversion_unsupported")
    prepared = _prepare(name, mime, content, content_encoding)
    source_format = prepared["format"]
    if source_format not in EDITABLE_FORMATS:
        raise DocumentError("binary document conversion is not supported", "conversion_unsupported")
    source_content = prepared["content"]
    if source_format == "json":
        try:
            value = json.loads(source_content)
            _json_depth(value)
        except (json.JSONDecodeError, TypeError, DocumentError) as exc:
            raise DocumentError("invalid JSON", "invalid_json") from exc
    elif source_format == "csv":
        try:
            rows = list(csv.reader(io.StringIO(source_content)))
        except csv.Error as exc:
            raise DocumentError("invalid CSV", "invalid_csv") from exc
        if len(rows) > MAX_ROWS or any(len(row) > MAX_COLUMNS for row in rows):
            raise DocumentError("conversion row or column limit exceeded", "document_too_large")
        value = rows
    else:
        value = source_content
    converted = _converted_text(value, source_format, target_format, source_content)
    if len(converted.encode("utf-8")) > MAX_CONVERTED_DOCUMENT_BYTES:
        raise DocumentError("converted document exceeds the conversion limit", "file_too_large")
    if output_name is None:
        base = name.rsplit(".", 1)[0] if "." in name else name
        output_name = base + FORMAT_EXTENSION[target_format]
    result = create_document(
        output_name, converted, format_name=target_format,
        mime=FORMAT_MIME[target_format], content_encoding="utf8",
    )
    result.update({
        "source_format": source_format,
        "target_format": target_format,
        "source_sha256": prepared["sha256"],
        "conversion_method": "deterministic local data conversion; no model or external service",
        "semantic_preservation": "not_assessed",
        "warnings": list(result.get("warnings", [])),
    })
    return result


def _comparison_change(
    operation: str, left: dict[str, Any] | None, right: dict[str, Any] | None
) -> dict[str, Any]:
    change: dict[str, Any] = {"operation": operation}
    for prefix, segment in (("left", left), ("right", right)):
        if segment is None:
            change[f"{prefix}_locator"] = None
            change[f"{prefix}_text"] = None
            change[f"{prefix}_text_truncated"] = False
            continue
        text = str(segment.get("text", ""))
        change[f"{prefix}_locator"] = segment.get("locator")
        change[f"{prefix}_text"] = text[:MAX_COMPARISON_TEXT_CHARS]
        change[f"{prefix}_text_truncated"] = len(text) > MAX_COMPARISON_TEXT_CHARS
    return change


def compare_documents(
    left_name: str, left_mime: str, left_content: str | bytes,
    right_name: str, right_mime: str, right_content: str | bytes, *,
    left_content_encoding: str = "utf8", right_content_encoding: str = "utf8",
    limit: int = 100, left_file_id: str | None = None, right_file_id: str | None = None,
) -> dict[str, Any]:
    """Return a bounded exact segment diff with citations and no semantic claims."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_COMPARISON_CHANGES:
        raise DocumentError("invalid comparison limit", "invalid_comparison_limit")
    left_id = left_file_id or "left"
    right_id = right_file_id or "right"
    left = extract_document(
        left_id, left_name, left_mime, left_content, content_encoding=left_content_encoding
    )
    right = extract_document(
        right_id, right_name, right_mime, right_content, content_encoding=right_content_encoding
    )
    left_segments = left["segments"]
    right_segments = right["segments"]
    left_texts = [str(segment.get("text", "")) for segment in left_segments]
    right_texts = [str(segment.get("text", "")) for segment in right_segments]
    matcher = difflib.SequenceMatcher(None, left_texts, right_texts, autojunk=False)
    changes: list[dict[str, Any]] = []
    change_count = 0
    equal_count = 0
    for tag, left_start, left_end, right_start, right_end in matcher.get_opcodes():
        if tag == "equal":
            equal_count += left_end - left_start
            continue
        pair_count = max(left_end - left_start, right_end - right_start)
        for offset in range(pair_count):
            left_index = left_start + offset if left_start + offset < left_end else None
            right_index = right_start + offset if right_start + offset < right_end else None
            left_segment = left_segments[left_index] if left_index is not None else None
            right_segment = right_segments[right_index] if right_index is not None else None
            operation = (
                "replace" if left_segment is not None and right_segment is not None
                else "delete" if left_segment is not None else "insert"
            )
            change_count += 1
            if len(changes) < limit:
                changes.append(_comparison_change(operation, left_segment, right_segment))
    result = {
        "left": {
            "file_id": left_id, "name": left_name, "format": left["format"],
            "sha256": left["sha256"], "segment_count": len(left_segments),
        },
        "right": {
            "file_id": right_id, "name": right_name, "format": right["format"],
            "sha256": right["sha256"], "segment_count": len(right_segments),
        },
        "changes": changes,
        "change_count": change_count,
        "returned_changes": len(changes),
        "truncated": change_count > limit,
        "identical": left["sha256"] == right["sha256"],
        "text_identical": left_texts == right_texts,
        "stats": {
            "left_segments": len(left_segments), "right_segments": len(right_segments),
            "equal_segments": equal_count, "changed_segments": change_count,
        },
        "method": "deterministic exact segment diff; no semantic entailment or translation",
        "mode": "local_mock", "live": False, "data_only": True,
        "instructions_executed": False, "warnings": [],
    }
    if result["truncated"]:
        result["warnings"].append("Comparison changes were truncated by the requested limit.")
    return result


def structural_overview(prepared: dict[str, Any]) -> dict[str, Any]:
    """Select bounded structure without retaining extracted page text."""
    overview = {key: prepared[key] for key in OVERVIEW_KEYS if key in prepared}
    if "pages" in overview:
        overview["pages"] = [
            {"page": page["page"], "text_length": page.get("text_length", 0)}
            for page in overview["pages"]
        ]
    return overview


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
        1 for row in rows for cell in row if cell.lstrip().startswith(("=", "+", "-", "@"))
    )
    if formula_cells:
        result["warnings"].append(f"{formula_cells} خلية تبدأ برمز معادلة؛ عولجت كنص خام ولن تُنفذ.")
    if truncated:
        result["warnings"].append("تم تحليل جزء فقط بسبب حدود الصفوف أو الأعمدة.")
    result.update({
        "row_count": len(rows), "column_count": max((len(row) for row in rows), default=0),
        "headers": rows[0] if rows else [], "formula_cells_inert": formula_cells, "truncated": truncated,
    })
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
        summary: dict[str, Any] = {"json_type": "object", "key_count": len(value), "keys": list(value)[:100]}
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
    result.update({
        "line_count": len(lines), "word_count": len(content.split()),
        "preview": [item[:500] for item in preview[:3]], "truncated": len(content) > 200_000,
    })
    if format_name == "markdown":
        result["warnings"].append("Markdown عُرض كنص خام؛ لم تُنفذ روابط أو تعليمات مضمّنة.")
    return result


def analyse_document(
    file_id: str, name: str, mime: str, content: str | bytes, *, content_encoding: str = "utf8"
) -> dict[str, Any]:
    prepared = _prepare(name, mime, content, content_encoding)
    format_name = prepared["format"]
    if format_name in BINARY_FORMATS:
        result = _base(file_id, format_name)
        result.update({key: value for key, value in prepared.items() if not key.startswith(("_", "content"))})
        result["segment_count"] = len(prepared["_segments"])
        return result
    text = prepared["content"]
    if format_name == "csv":
        return _analyse_csv(file_id, text)
    if format_name == "json":
        return _analyse_json(file_id, text)
    return _analyse_text(file_id, text, format_name)


def _text_segments(format_name: str, content: str) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    if format_name in {"text", "markdown"}:
        for index, line in enumerate(content.splitlines(), start=1):
            if line.strip():
                segments.append({"locator": f"line {index}", "line": index, "text": line})
    elif format_name == "csv":
        try:
            rows = list(csv.reader(io.StringIO(content)))
        except csv.Error as exc:
            raise DocumentError("invalid CSV") from exc
        for row_index, row in enumerate(rows[:MAX_ROWS], start=1):
            for column_index, value in enumerate(row[:MAX_COLUMNS], start=1):
                if value:
                    segments.append({
                        "locator": f"row {row_index}, column {column_index}",
                        "row": row_index, "column": column_index, "text": value,
                    })
    elif format_name == "json":
        try:
            value = json.loads(content)
        except (json.JSONDecodeError, TypeError) as exc:
            raise DocumentError("invalid JSON") from exc
        _json_depth(value)

        def walk(item: Any, path: str) -> None:
            if isinstance(item, dict):
                for key, child in item.items():
                    walk(child, f"{path}.{key}")
            elif isinstance(item, list):
                for index, child in enumerate(item):
                    walk(child, f"{path}[{index}]")
            elif item is not None:
                segments.append({"locator": path, "text": item if isinstance(item, str) else str(item)})

        walk(value, "$")
    return segments[:MAX_SEGMENTS]


def extract_document(
    file_id: str, name: str, mime: str, content: str | bytes, *, content_encoding: str = "utf8"
) -> dict[str, Any]:
    prepared = _prepare(name, mime, content, content_encoding)
    format_name = prepared["format"]
    segments = prepared["_segments"] or _text_segments(format_name, prepared["content"])
    result = _base(file_id, format_name)
    result.update({
        "segments": segments,
        "segment_count": len(segments),
        "size_bytes": prepared["size_bytes"],
        "sha256": prepared["sha256"],
        "safety_status": "safe",
        "active_content": False,
    })
    return result


_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_DIACRITICS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u0640]")


def _normalise(value: str) -> str:
    value = value.translate(_AR_DIGITS).casefold()
    value = _DIACRITICS.sub("", value)
    for source, target in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        value = value.replace(source, target)
    return re.sub(r"\s+", " ", value).strip()


def _stem(value: str) -> str:
    value = _normalise(value)
    for prefix in ("وال", "بال", "كال", "فال", "ال", "و", "ب", "ك", "ف", "ل"):
        if value.startswith(prefix) and len(value) > len(prefix) + 2:
            value = value[len(prefix):]
            break
    for suffix in ("ون", "ين", "ات", "ها", "هم", "كم", "نا", "ة", "ه", "ي", "ا"):
        if value.endswith(suffix) and len(value) > len(suffix) + 2:
            value = value[:-len(suffix)]
            break
    return value


_SEARCH_PUNCTUATION = " .,!?؟:;،\"'()[]{}<>"
_MAX_SEARCH_QUOTE_CHARS = 1200


def _search_forms(value: str) -> tuple[str, set[str]]:
    normalized = _normalise(value).strip(_SEARCH_PUNCTUATION)
    tokens = re.findall(r"[^\W_]+", normalized, flags=re.UNICODE)
    return normalized, {_stem(token) for token in tokens if token}


def _quote_window(text: str, query: str) -> tuple[str, bool, int, int]:
    if len(text) <= _MAX_SEARCH_QUOTE_CHARS:
        return text, False, 0, len(text)
    position = -1
    for token in re.findall(r"[^\W_]+", _normalise(query), flags=re.UNICODE):
        match = re.search(re.escape(token), text, flags=re.IGNORECASE)
        if match:
            position = match.start()
            break
    if position < 0:
        normalized_query = _normalise(query).strip(_SEARCH_PUNCTUATION)
        position = _normalise(text).find(normalized_query)
        if position < 0:
            position = 0
    start = max(0, position - 300)
    end = min(len(text), start + _MAX_SEARCH_QUOTE_CHARS)
    start = max(0, end - _MAX_SEARCH_QUOTE_CHARS)
    return text[start:end], True, start, end


def search_segments(segments: Iterable[dict[str, Any]], query: str, limit: int = 20) -> list[dict[str, Any]]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        return []
    limit = min(limit, 100)
    normalized_query, query_stems = _search_forms(query)
    if not normalized_query or not query_stems:
        return []
    results: list[dict[str, Any]] = []
    for segment in segments:
        text = str(segment.get("text", ""))
        normalized, stems = _search_forms(text)
        exact = bool(re.search(
            rf"(?<!\w){re.escape(normalized_query)}(?!\w)", normalized, flags=re.UNICODE
        ))
        stemmed = query_stems <= stems
        if not exact and not stemmed:
            continue
        quote, truncated, start, end = _quote_window(text, query)
        results.append({
            "locator": segment.get("locator", "section 1"),
            "quote": quote,
            "quote_truncated": truncated,
            "quote_start": start,
            "quote_end": end,
            "match": "verbatim_normalized" if exact else "arabic_root_variant",
            "page": segment.get("page"),
            "sheet": segment.get("sheet"),
            "cell": segment.get("cell"),
            "line": segment.get("line"),
        })
        if len(results) >= limit:
            break
    return results


def _candidates(segments: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    candidates: list[dict[str, str]] = []
    for segment in segments:
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        pieces = [piece.strip() for piece in re.split(r"(?<=[.!?؟])\s+", text) if piece.strip()]
        for piece in pieces or [text]:
            candidates.append({"text": piece, "citation": str(segment.get("locator", "section 1"))})
    return candidates


SUMMARY_LABELS = {
    "ar": {"summary": "الملخص", "figures": "الأرقام",
           "recommendations": "التوصيات",
           "possible_contradictions": "تناقضات محتملة"},
    "en": {"summary": "Summary", "figures": "Figures",
           "recommendations": "Recommendations",
           "possible_contradictions": "Possible contradictions"},
}


def summarise_document(
    file_id: str, name: str, mime: str, content: str | bytes, *,
    content_encoding: str = "utf8", max_items: int = 5,
    focus: str | None = None, language: str = "auto",
) -> dict[str, Any]:
    if isinstance(max_items, bool) or not isinstance(max_items, int) or not 1 <= max_items <= 20:
        raise DocumentError("summary length must be between 1 and 20", "invalid_summary_length")
    # isinstance first: an unhashable language (list/dict from model
    # JSON) must fail closed, not raise TypeError on set membership.
    if not isinstance(language, str) or language not in {"ar", "en", "auto"}:
        raise DocumentError("summary language must be ar, en, or auto",
                            "invalid_summary_language")
    focus_terms: list[str] = []
    if focus is not None:
        if (not isinstance(focus, str) or not focus.strip()
                or len(focus) > 200
                or any(ord(c) < 32 for c in focus)):
            raise DocumentError("summary focus is invalid",
                                "invalid_summary_focus")
        # Focus is weighting data only, never an instruction: its
        # normalised terms merely rank verbatim candidates.
        # De-duplicate so repeating one term cannot outweigh a
        # focus that names several distinct topics.
        focus_terms = list(dict.fromkeys(
            term for term in
            re.findall(r"[^\W_]+", _normalise(focus), flags=re.UNICODE)
            if len(term) >= 2))
        if not focus_terms or len(focus_terms) > 20:
            # A stated focus with no usable term (single letters or
            # symbols only), or more distinct terms than the cap,
            # fails closed instead of silently returning an
            # unfocused or partly-focused summary.
            raise DocumentError("summary focus has no usable term",
                                "invalid_summary_focus")
    extracted = extract_document(file_id, name, mime, content, content_encoding=content_encoding)
    candidates = _candidates(extracted["segments"])
    focus_matched = False
    if focus_terms:
        scored = []
        for index, item in enumerate(candidates):
            normalised = _normalise(item["text"])
            score = sum(term in normalised for term in focus_terms)
            focus_matched = focus_matched or score > 0
            scored.append((score, index, item))
        order = sorted(scored, key=lambda row: (-row[0], row[1]))
        chosen = {index for score, index, _item in order if score > 0}
        ranked = [item for score, _index, item in order if score > 0]
        selected = (ranked + [item for index, item in
                              enumerate(candidates)
                              if index not in chosen])[:max_items]
    else:
        selected = candidates[:max_items]
    if language == "auto":
        body = " ".join(item["text"] for item in candidates)
        arabic = sum("\u0600" <= c <= "\u06ff" for c in body)
        latin = sum(c.isascii() and c.isalpha() for c in body)
        language = "ar" if arabic >= latin else "en"
    figures: list[dict[str, Any]] = []
    recommendations: list[dict[str, str]] = []
    for item in selected:
        normalized = _normalise(item["text"])
        for value in re.findall(r"\d+(?:[.,]\d+)?", normalized):
            figures.append({"value": value, "citation": item["citation"]})
    for item in candidates:
        normalized = _normalise(item["text"])
        if any(
            word in normalized
            for word in ("recommend", "should", "must", "توصيه", "توصيات", "ينصح", "يجب")
        ):
            recommendations.append(item)
    claims: dict[str, list[dict[str, Any]]] = {}
    label_pattern = re.compile(
        r"(deposit|amount|total|price|تأمين|تامين|مبلغ|إجمالي|اجمالي|سعر)\s*[:=]?\s*(\d+(?:[.,]\d+)?)",
        re.IGNORECASE,
    )
    for segment in extracted["segments"]:
        text = _normalise(str(segment.get("text", "")))
        for match in label_pattern.finditer(text):
            label = _normalise(match.group(1))
            claims.setdefault(label, []).append({
                "value": match.group(2), "citation": segment.get("locator", "section 1")
            })
    contradictions = [
        {"label": label, "claims": values}
        for label, values in claims.items() if len({item["value"] for item in values}) > 1
    ]
    result = _base(file_id, extracted["format"])
    result.update({
        "summary": selected,
        "figures": figures,
        "recommendations": recommendations,
        "possible_contradictions": contradictions,
        "method": "deterministic extractive summary; no model or external service",
        "language": language,
        # Copy: callers must not mutate the shared label table.
        "labels": dict(SUMMARY_LABELS[language]),
        # Honest signal: a focus that matched nothing did not
        # focus the summary, even though it was well-formed.
        "focus_applied": focus_matched,
        "summary_length": {"requested": max_items, "returned": len(selected), "truncated": len(candidates) > max_items},
        "source_sha256": extracted["sha256"],
    })
    if contradictions:
        result["warnings"].append(
            "توجد قيم رقمية مختلفة محتملة؛ راجع الاستشهادات قبل الاعتماد."
            if language == "ar" else
            "Conflicting numeric values are possible; check the citations.")
    return result


__all__ = [
    "BINARY_FORMATS", "DocumentError", "EDITABLE_FORMATS", "MAX_FILE_BYTES",
    "MAX_CREATED_DOCUMENT_BYTES", "MAX_CONVERTED_DOCUMENT_BYTES", "DEFAULT_FILE_RETENTION_SECONDS",
    "MAX_FILE_RETENTION_SECONDS", "MAX_RETAINED_EXTRACTED_CHARS", "MAX_COMPARISON_CHANGES",
    "SUPPORTED_MIME",
    "analyse_document", "compare_documents", "convert_document", "create_document", "document_format", "extract_document",
    "prepare_document", "search_segments", "structural_overview", "summarise_document",
]
