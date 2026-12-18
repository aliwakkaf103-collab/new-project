"""Simulation-only OCR, semantic-search, and office-conversion preparation.

This module deliberately contains no HTTP client, OCR engine, embedding model,
vector index, office writer, credential lookup, or external conversion service.
It inspects validated local PDF structure, simulates only built-in synthetic
search fixtures, and returns non-executing conversion contracts.  Existing
inert text conversion and exact lexical search remain separate code paths.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from collections.abc import Mapping
from itertools import islice
from typing import Any

from .documents import (
    BINARY_FORMATS,
    MAX_PAGES,
    TEXT_FORMATS,
    DocumentError,
    _normalise,
    _prepare,
)

DOCUMENT_PREPARATION_VERSION = 1
OCR_PAGE_EVIDENCE_LIMIT = 100
OCR_IMAGE_XOBJECT_LIMIT = 100
SEMANTIC_FIXTURE_LIMIT = 100
SEMANTIC_RESULT_LIMIT = 20
SEMANTIC_QUERY_LIMIT = 500
SEMANTIC_QUOTE_CHARS = 500
SEMANTIC_FIXTURE_SOURCE = "synthetic://document-search"
PDF_IMAGE_EVIDENCE_SCOPE = "direct_page_xobject_dictionary_only"

# These are labels and passages written for tests, never embeddings or model
# output.  ``query_keys`` makes the simulated matching contract explicit.
SEMANTIC_FIXTURE_ITEMS = (
    {
        "id": "synthetic-lease-1",
        "title": "Synthetic lease renewal",
        "text": "Lease renewal terms are synthetic fixture data only.",
        "locator": "synthetic paragraph 1",
        "query_keys": ["lease", "rent", "lease renewal"],
        "fixture_relevance": "relevant",
    },
    {
        "id": "synthetic-insurance-1",
        "title": "تأمين تجريبي",
        "text": "وديعة التأمين تجريبية فقط.",
        "locator": "synthetic paragraph 2",
        "query_keys": ["insurance", "تأمين"],
        "fixture_relevance": "relevant",
    },
    {
        "id": "synthetic-cooking-1",
        "title": "Synthetic cooking note",
        "text": "An unrelated cooking note used only as a negative fixture.",
        "locator": "synthetic paragraph 3",
        "query_keys": ["cooking"],
        "fixture_relevance": "unrelated",
    },
)

_CONVERSION_REQUIREMENTS = {
    "docx": [
        "paragraph and table mapping with citation locators",
        "OOXML writer and style preservation review",
        "macro, active-content, and external-link safety review",
    ],
    "xlsx": [
        "sheet, row, column, and cell mapping with citation locators",
        "XLSX writer and cell/type preservation review",
        "formula neutralization; formulas must never execute",
    ],
    "pdf": [
        "OCR engine and language evaluation for image-only pages",
        "layout and table-review contract; no OCR execution in this batch",
        "PDF writer and active-content safety review",
    ],
}


class DocumentPreparationError(DocumentError):
    """Validation failure for a preparation-only input or fixture."""


def _base(mode: str) -> dict[str, Any]:
    """Return an explicit non-executing boundary for every preparation result."""
    return {
        "mode": mode,
        "simulation_only": True,
        "live": False,
        "external_action": False,
        "external_delivery": False,
        "network_used": False,
        "network_sync": False,
        "oauth_enabled": False,
        "credential_lookup": False,
        "provider_write": False,
        "mutated": False,
        "applied": False,
        "result_persisted": False,
        "durable_state_written": False,
        "instructions_executed": False,
        "macros_executed": False,
        "formulas_executed": False,
        "scripts_executed": False,
        "links_followed": False,
    }


def _text(value: Any, label: str, maximum: int, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise DocumentPreparationError(f"invalid {label}", f"invalid_{label.replace(' ', '_')}")
    if len(value) > maximum or (required and not value.strip()):
        raise DocumentPreparationError(f"invalid {label}", f"invalid_{label.replace(' ', '_')}")
    if any(ord(character) < 32 and character not in "\n\t" for character in value):
        raise DocumentPreparationError(f"invalid {label}", f"invalid_{label.replace(' ', '_')}")
    return value


def _limit(value: Any, maximum: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise DocumentPreparationError(f"invalid {label}", f"invalid_{label}")
    return value


def _hash(value: Any) -> str:
    encoded = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def document_preparation_catalog() -> dict[str, Any]:
    """Describe the separate preparation surfaces without enabling them."""
    return {
        "contract": "document-preparation",
        "version": DOCUMENT_PREPARATION_VERSION,
        **_base("preparation_catalog"),
        "surfaces": {
            "ocr": {
                "status": "local_evidence_only_ocr_disabled",
                "readiness": "GET /api/documents/ocr/readiness",
                "evidence": "POST /api/files/{file_id}/ocr-preparation",
                "page_evidence_limit": OCR_PAGE_EVIDENCE_LIMIT,
                "image_evidence_scope": PDF_IMAGE_EVIDENCE_SCOPE,
            },
            "semantic_search": {
                "status": "design_and_synthetic_fixture_simulation_only",
                "design": "GET /api/documents/semantic-search/design",
                "simulation": "POST /api/documents/semantic-search/simulate",
                "fixture_source": SEMANTIC_FIXTURE_SOURCE,
                "embedding_index": "not_implemented",
            },
            "office_conversion": {
                "status": "non_executing_contract_only",
                "contract": "GET /api/documents/office-conversion/contract",
                "plan": "POST /api/documents/office-conversion/plan",
                "binary_output": "blocked",
            },
        },
        "existing_paths_unchanged": {
            "text_creation_and_conversion": True,
            "exact_lexical_search": True,
        },
        "activation_blockers": [
            "separate explicit owner approval and a newly reviewed capability contract",
            "offline security, preservation, language, and retention evaluation",
            "no external OCR, embedding, search, or conversion service in this batch",
        ],
    }


def ocr_readiness_manifest() -> dict[str, Any]:
    """Describe local PDF evidence collection without performing OCR."""
    return {
        "contract": "document-ocr-preparation",
        "version": DOCUMENT_PREPARATION_VERSION,
        **_base("preparation_only"),
        "ocr_performed": False,
        "image_extraction": False,
        "local_pdf_inspection": True,
        "page_evidence_limit": OCR_PAGE_EVIDENCE_LIMIT,
        "image_xobject_inspection_limit": OCR_IMAGE_XOBJECT_LIMIT,
        "image_evidence_scope": PDF_IMAGE_EVIDENCE_SCOPE,
        "page_wide_image_detection": "not_implemented",
        "capabilities": {
            "text_layer_inspection": "local_available",
            "image_xobject_detection": "direct_page_xobject_dictionary_only",
            "inherited_form_inline_annotation_image_detection": "not_implemented_unknown_review_required",
            "ocr_candidate_classification": "local_available_direct_evidence_only",
            "ocr_execution": "blocked",
            "external_ocr": "blocked",
        },
        "consent": {
            "required_for_future_ocr": True,
            "granted": False,
            "status": "not_requested",
            "real_account_linking": False,
        },
        "blocked_operations": [
            "ocr", "image_upload", "external_ocr", "image_extraction",
            "model_call", "network_request",
        ],
        "activation_blockers": [
            "explicit owner approval for OCR and image processing",
            "local engine, security, accuracy, language, and retention review",
            "no external OCR service or image upload in this batch",
        ],
    }


def _unknown_pdf_image_evidence(reason: str) -> dict[str, Any]:
    """Return unknown metadata, never a synthetic zero-image result."""
    return {
        "image_count": None,
        "image_count_truncated": False,
        "image_inspection_error": True,
        "image_evidence_complete": False,
        "image_evidence_scope": PDF_IMAGE_EVIDENCE_SCOPE,
        "image_evidence_error": reason,
    }


def _pdf_image_evidence(page: Any) -> dict[str, Any]:
    """Inspect only direct page XObject metadata, without decoding images.

    A malformed resource container, an unreadable reference, or an unsupported
    XObject subtype is unknown evidence.  In particular, a string/list/null
    ``/XObject`` value must never be converted into a zero-image result.
    """
    try:
        resources = page.get("/Resources")
        if hasattr(resources, "get_object"):
            resources = resources.get_object()
        if not isinstance(resources, Mapping):
            return _unknown_pdf_image_evidence("missing_or_invalid_resources")
        if "/XObject" not in resources:
            return {
                "image_count": 0,
                "image_count_truncated": False,
                "image_evidence_complete": True,
                "image_evidence_scope": PDF_IMAGE_EVIDENCE_SCOPE,
            }
        xobjects = resources["/XObject"]
        if hasattr(xobjects, "get_object"):
            xobjects = xobjects.get_object()
        if not isinstance(xobjects, Mapping):
            return _unknown_pdf_image_evidence("invalid_xobject_container")

        count = 0
        truncated = False
        references = islice(xobjects.values(), OCR_IMAGE_XOBJECT_LIMIT + 1)
        for index, reference in enumerate(references):
            if index >= OCR_IMAGE_XOBJECT_LIMIT:
                truncated = True
                break
            obj = reference.get_object() if hasattr(reference, "get_object") else reference
            if not isinstance(obj, Mapping):
                return _unknown_pdf_image_evidence("invalid_xobject_reference")
            subtype = obj.get("/Subtype")
            if subtype == "/Image":
                # Inspect only the dictionary.  Do not call get_data(), image
                # extraction, or any decoder on the image payload.
                count += 1
            elif subtype == "/Form":
                return _unknown_pdf_image_evidence("form_xobject_not_inspected")
            else:
                return _unknown_pdf_image_evidence("unsupported_xobject_subtype")
        return {
            "image_count": count,
            "image_count_truncated": truncated,
            "image_evidence_complete": not truncated,
            "image_evidence_scope": PDF_IMAGE_EVIDENCE_SCOPE,
        }
    except Exception:
        # Unknown resources are not proof that a page has no images.  Fail
        # closed as unknown evidence instead of classifying it as safe/empty.
        return _unknown_pdf_image_evidence("unreadable_image_metadata")


def ocr_preparation_evidence(
    file_id: str,
    name: str,
    mime: str,
    content: str | bytes,
    *,
    content_encoding: str = "utf8",
    page_limit: int = OCR_PAGE_EVIDENCE_LIMIT,
) -> dict[str, Any]:
    """Return bounded local PDF text/image evidence; never run OCR.

    The existing inert validator runs first.  Image XObjects are inspected only
    as references; no image bytes are decoded, extracted, uploaded, or saved.
    """
    file_id = _text(file_id, "file id", 180, required=True)
    page_limit = _limit(page_limit, OCR_PAGE_EVIDENCE_LIMIT, "page_limit")
    prepared = _prepare(name, mime, content, content_encoding)
    result: dict[str, Any] = {
        "contract": "document-ocr-preparation",
        "version": DOCUMENT_PREPARATION_VERSION,
        **_base("local_preparation"),
        "source_file_id": file_id,
        "format": prepared["format"],
        "source_sha256": prepared["sha256"],
        "size_bytes": prepared["size_bytes"],
        "data_only": True,
        "ocr_performed": False,
        "image_extraction": False,
        "local_owner_file_read": True,
        "synthetic_fixture_used": False,
        "external_account_data_accessed": False,
    }
    if prepared["format"] != "pdf":
        result.update({
            "ocr_applicable": False,
            "reason": "OCR preparation evidence applies only to PDF files",
            "page_count": 0,
            "returned_pages": 0,
            "pages": [],
            "ocr_candidate_pages": [],
            "ocr_candidate_count": 0,
            "total_count": 0,
            "total_count_exact": True,
            "partial": False,
            "truncated": False,
        })
        return result

    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(prepared["_raw"]), strict=True)
        page_count = len(reader.pages)
    except Exception as exc:
        raise DocumentError("could not inspect PDF page resources", "invalid_pdf") from exc
    if page_count > MAX_PAGES:
        raise DocumentError("PDF page limit exceeded", "document_too_large")

    text_pages = {
        segment.get("page")
        for segment in prepared.get("_segments", [])
        if segment.get("page") is not None
    }
    page_info = prepared.get("pages", [])
    page_truncated = page_count > page_limit
    pages: list[dict[str, Any]] = []
    for page_number, page in enumerate(islice(reader.pages, page_limit), start=1):
        info = page_info[page_number - 1] if page_number <= len(page_info) else {}
        image = _pdf_image_evidence(page)
        has_text = page_number in text_pages
        image_count = image.get("image_count")
        image_error = bool(image.get("image_inspection_error"))
        image_truncated = bool(image.get("image_count_truncated"))
        image_unsupported = bool(image.get("image_evidence_unsupported"))
        # A textless page with no readable direct image entry may contain an
        # inherited, nested, inline, or annotation image.  It is unknown, not an
        # certified empty page; request review rather than skipping OCR review.
        if not has_text and not image_error and not image_truncated and not image_count:
            image_unsupported = True
        if image_error or image_unsupported or (
            image_truncated and not image_count
        ) or image_count is None:
            image_count = None
        unknown_images = (
            image_error
            or image_unsupported
            or image_count is None
            or (image_truncated and not image_count)
            or (image.get("image_evidence_complete") is False and not image_count)
        )
        if unknown_images and not image_count:
            image_count = None
        if unknown_images:
            classification = "text_and_image_unknown" if has_text else "image_evidence_unknown"
        elif has_text and image_count:
            classification = "mixed_text_and_images"
        elif has_text:
            classification = "text_layer"
        elif image_count:
            classification = "image_only_candidate"
        else:
            # Defensive fail-closed fallback for an unexpected scanner result.
            classification = "image_evidence_unknown"
            image_count = None
        entry_complete = not (
            image_error
            or image_truncated
            or image_unsupported
            or image_count is None
            or image.get("image_evidence_complete") is False
        )
        entry: dict[str, Any] = {
            "page": page_number,
            "text_length": info.get("text_length", 0),
            "has_text_layer": has_text,
            "image_count": image_count,
            "image_evidence_scope": image.get(
                "image_evidence_scope", PDF_IMAGE_EVIDENCE_SCOPE
            ),
            "image_evidence_complete": entry_complete,
            "classification": classification,
            "ocr_candidate": classification == "image_only_candidate",
            "ocr_review_required": classification != "text_layer",
        }
        if image.get("image_count_truncated"):
            entry["image_count_truncated"] = True
        if image.get("image_inspection_error"):
            entry["image_inspection_error"] = True
        if image_unsupported:
            entry["image_evidence_unsupported"] = True
        if image.get("image_evidence_error"):
            entry["image_evidence_error"] = image["image_evidence_error"]
        pages.append(entry)

    candidates = [entry["page"] for entry in pages if entry["ocr_candidate"]]
    candidate_count = len(candidates)
    image_evidence_incomplete = any(
        not entry["image_evidence_complete"] for entry in pages
    )
    image_count_truncated = any(
        entry.get("image_count_truncated") for entry in pages
    )
    partial = page_truncated or image_evidence_incomplete
    warnings = []
    if page_truncated:
        warnings.append(
            f"Only the first {page_limit} pages were inspected; OCR candidate totals are not exact."
        )
    if image_evidence_incomplete:
        warnings.append(
            "Image XObject inspection was incomplete; OCR candidate totals are not exact."
        )
    result.update({
        "ocr_applicable": True,
        "page_count": page_count,
        "returned_pages": len(pages),
        "pages": pages,
        "ocr_candidate_pages": candidates,
        "ocr_candidate_count": candidate_count,
        "total_count": None if partial else candidate_count,
        "total_count_exact": not partial,
        "partial": partial,
        "truncated": page_truncated or image_count_truncated,
        "image_evidence_complete": not image_evidence_incomplete,
        "image_evidence_scope": PDF_IMAGE_EVIDENCE_SCOPE,
        "image_evidence_limitations": [
            "Counts are direct page /Resources -> /XObject dictionary entries, not image placements.",
            "Inherited resources, Form XObjects, inline images, annotation appearances, and patterns are not recursively inspected.",
            "A textless page without a readable direct image entry is unknown and requires review.",
            "image_evidence_complete describes the direct metadata scan, not page-wide image detection.",
        ],
        "page_limit": page_limit,
        "warnings": warnings,
        "non_actions": [
            "No OCR engine or external service was called.",
            "No image bytes were decoded, extracted, uploaded, or persisted.",
        ],
    })
    return result


def semantic_fixture() -> dict[str, Any]:
    """Return a fresh built-in synthetic fixture envelope."""
    return {
        "source": SEMANTIC_FIXTURE_SOURCE,
        "mode": "simulation",
        "live": False,
        "data_only": True,
        "items": [
            {**item, "query_keys": list(item["query_keys"])}
            for item in SEMANTIC_FIXTURE_ITEMS
        ],
    }


def semantic_search_design() -> dict[str, Any]:
    """Return the disabled semantic-search design and synthetic evidence."""
    fixture = semantic_fixture()
    return {
        "contract": "semantic-document-search",
        "version": DOCUMENT_PREPARATION_VERSION,
        **_base("design_only"),
        "semantic_index": "not_implemented",
        "embeddings_computed": False,
        "vector_index_created": False,
        "semantic_ranking_performed": False,
        "current_search": "exact normalized and Arabic root-variant lexical search only",
        "proposed_design": {
            "scope": "owner_only",
            "stages": [
                {"stage": "owner_scoped_inert_extraction", "status": "existing_local_only"},
                {"stage": "bounded_chunk_contract", "status": "designed_not_implemented"},
                {"stage": "embedding_model", "status": "blocked_pending_approval"},
                {"stage": "vector_index", "status": "not_implemented"},
                {"stage": "hybrid_ranking", "status": "designed_not_implemented"},
                {"stage": "citation_fidelity_review", "status": "required_before_activation"},
            ],
            "index": "optional future reviewed local index; none is persisted here",
            "ranking": "future evaluated model only; fixture labels are not inference",
            "citations": "required for every future result",
            "retention": "no embeddings or semantic index in this batch",
            "privacy": "owner consent, encryption, deletion, and retention review required",
        },
        "synthetic_fixture": {
            "source": SEMANTIC_FIXTURE_SOURCE,
            "item_count": len(fixture["items"]),
            "sha256": _hash(fixture),
            "real_account_data": False,
            "items": fixture["items"],
            "matching": "normalized exact query-key labels only; no semantic inference",
        },
        "blocked_operations": [
            "embedding_model_call", "vector_search_service", "web_search",
            "external_index", "persistent_embedding_storage",
        ],
        "activation_blockers": [
            "explicit owner approval and a separately reviewed model/index contract",
            "offline evaluation of relevance, Arabic behavior, and citation fidelity",
            "owner-scoped encryption, retention, deletion, and recovery review",
            "no external search, embedding, or vector service in this batch",
        ],
    }


def _validate_semantic_fixture(fixture: Any) -> list[dict[str, Any]]:
    if not isinstance(fixture, dict) or (
        fixture.get("source") != SEMANTIC_FIXTURE_SOURCE
        or fixture.get("mode") != "simulation"
        or fixture.get("live") is not False
        or fixture.get("data_only") is not True
    ):
        raise DocumentPreparationError(
            "invalid synthetic semantic fixture", "invalid_semantic_fixture"
        )
    if set(fixture) - {"source", "mode", "live", "data_only", "items"}:
        raise DocumentPreparationError(
            "unknown semantic fixture fields", "invalid_semantic_fixture"
        )
    items = fixture.get("items")
    if not isinstance(items, list) or len(items) > SEMANTIC_FIXTURE_LIMIT:
        raise DocumentPreparationError(
            "invalid semantic fixture items", "invalid_semantic_fixture"
        )
    allowed = {"id", "title", "text", "locator", "query_keys", "fixture_relevance"}
    validated: list[dict[str, Any]] = []
    identifiers: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != allowed:
            raise DocumentPreparationError(
                "invalid semantic fixture item", "invalid_semantic_fixture"
            )
        item_id = _text(item.get("id"), "semantic fixture id", 180, required=True)
        if item_id in identifiers:
            raise DocumentPreparationError(
                "duplicate semantic fixture id", "invalid_semantic_fixture"
            )
        identifiers.add(item_id)
        title = _text(item.get("title"), "semantic fixture title", 200, required=True)
        text = _text(item.get("text"), "semantic fixture text", 10_000, required=True)
        locator = _text(item.get("locator"), "semantic fixture locator", 200, required=True)
        relevance = item.get("fixture_relevance")
        if relevance not in {"relevant", "unrelated"}:
            raise DocumentPreparationError(
                "invalid semantic fixture relevance", "invalid_semantic_fixture"
            )
        keys = item.get("query_keys")
        if not isinstance(keys, list) or not 1 <= len(keys) <= 20:
            raise DocumentPreparationError(
                "invalid semantic query keys", "invalid_semantic_fixture"
            )
        normalized_keys: list[str] = []
        for key in keys:
            normalized = _normalise(_text(key, "semantic query key", 500, required=True))
            if not normalized or not re.search(r"[^\W_]", normalized, flags=re.UNICODE):
                raise DocumentPreparationError(
                    "invalid semantic query key", "invalid_semantic_fixture"
                )
            normalized_keys.append(normalized)
        validated.append({
            "id": item_id,
            "title": title,
            "text": text,
            "locator": locator,
            "query_keys": normalized_keys,
            "fixture_relevance": relevance,
        })
    return validated


def simulate_semantic_search(
    query: str,
    fixture: Any = None,
    *,
    limit: int = SEMANTIC_RESULT_LIMIT,
) -> dict[str, Any]:
    """Match explicit synthetic query labels; compute no semantics.

    The API always uses the built-in fixture.  The optional fixture parameter is
    for strict local regression tests and fail-closed validation only.
    """
    limit = _limit(limit, SEMANTIC_RESULT_LIMIT, "limit")
    query = _text(query, "semantic query", SEMANTIC_QUERY_LIMIT, required=True)
    fixture = semantic_fixture() if fixture is None else fixture
    items = _validate_semantic_fixture(fixture)
    normalized_query = _normalise(query)
    if not normalized_query or not re.search(
        r"[^\W_]", normalized_query, flags=re.UNICODE
    ):
        raise DocumentPreparationError(
            "invalid semantic query", "invalid_semantic_query"
        )
    matches = [
        item for item in items if normalized_query in item["query_keys"]
    ]
    returned = matches[:limit]
    results: list[dict[str, Any]] = []
    for item in returned:
        quote = item["text"][:SEMANTIC_QUOTE_CHARS]
        results.append({
            "id": item["id"],
            "title": item["title"],
            "quote": quote,
            "quote_truncated": len(item["text"]) > SEMANTIC_QUOTE_CHARS,
            "citation": item["locator"],
            "match": "synthetic_fixture_query_key",
            "fixture_relevance": item["fixture_relevance"],
            "semantic_evidence": "fixture_supplied_label_not_model_inference",
            "permission_scope": "synthetic_only",
        })
    truncated = len(matches) > limit
    return {
        "contract": "semantic-document-search",
        "version": DOCUMENT_PREPARATION_VERSION,
        **_base("simulation"),
        "status": "ok" if results else "empty",
        "source": SEMANTIC_FIXTURE_SOURCE,
        "fixture_sha256": _hash(fixture),
        "query_sha256": _hash(normalized_query),
        "results": results,
        "count": len(results),
        "total_count": len(matches),
        "total_count_exact": True,
        "limit": limit,
        "truncated": truncated,
        "partial": truncated,
        "ordering": "fixture_order_not_semantic_ranking",
        "semantic_search_performed": False,
        "embeddings_computed": False,
        "vector_index_created": False,
        "real_account_data": False,
        "warnings": [
            "Synthetic fixture results were truncated by the requested limit."
        ] if truncated else [],
        "non_actions": [
            "No semantic model, embedding, vector index, or external service was used.",
            "No result was persisted and no real account data was accessed.",
        ],
    }


def _conversion_rule(source_format: str, target_format: str) -> dict[str, Any]:
    if source_format in TEXT_FORMATS and target_format in TEXT_FORMATS:
        return {
            "action": "existing_local_text_conversion",
            "contract_status": "existing_unchanged",
            "requirements": ["existing bounded deterministic text conversion remains unchanged"],
        }
    requirements: list[str] = []
    for format_name in (source_format, target_format):
        if format_name in _CONVERSION_REQUIREMENTS:
            requirements.extend(
                requirement for requirement in _CONVERSION_REQUIREMENTS[format_name]
                if requirement not in requirements
            )
    if not requirements:
        requirements = ["conversion pair requires a separately reviewed mapping contract"]
    return {
        "action": "contract_only",
        "contract_status": "designed_not_implemented_execution_blocked",
        "requirements": requirements,
    }


def office_conversion_contract() -> dict[str, Any]:
    """Return contract-only office conversion rules and activation blockers."""
    return {
        "contract": "editable-office-conversion",
        "version": DOCUMENT_PREPARATION_VERSION,
        **_base("contract_only"),
        "conversion_performed": False,
        "binary_office_write": False,
        "editable_office_targets": {
            "docx": {"status": "contract_only", "execution": "blocked"},
            "xlsx": {"status": "contract_only", "execution": "blocked"},
        },
        "mapping_schema": {
            "source_sha256": "required for any future plan involving a real source",
            "source_and_target_formats": "allowlisted and explicit",
            "citations": "page, paragraph/table, sheet/cell, or line locators required",
            "mapping_version": "required and deterministic",
            "active_content": "rejected or quarantined; never executed",
        },
        "invariants": [
            "no macro, formula, script, instruction, or link execution",
            "no external converter, upload, OCR engine, or office writer",
            "no binary output until a separate implementation and approval batch",
            "semantic preservation remains not_assessed until evaluated",
        ],
        "rule_families": [
            {
                "sources": sorted(TEXT_FORMATS), "targets": sorted(TEXT_FORMATS),
                "action": "existing_local_text_conversion", "executed_by_this_contract": False,
            },
            {
                "sources": ["docx", "xlsx", "pdf"], "targets": sorted(TEXT_FORMATS),
                "action": "contract_only", "execution": "blocked",
            },
            {
                "sources": sorted(TEXT_FORMATS), "targets": sorted(BINARY_FORMATS),
                "action": "contract_only", "execution": "blocked",
            },
            {
                "sources": sorted(BINARY_FORMATS), "targets": sorted(BINARY_FORMATS),
                "action": "contract_only", "execution": "blocked",
            },
        ],
        "semantic_preservation": "not_assessed",
        "blocked_operations": [
            "binary_office_write", "pdf_write", "ocr_execution", "macro_execution",
            "formula_execution", "external_conversion", "external_upload", "network_request",
        ],
        "activation_blockers": [
            "separate approval for binary office/PDF creation and conversion",
            "structural preservation and formula/macro safety evaluation",
            "OCR and language evaluation before image-only PDF conversion",
            "no external converter, upload, or office writer in this batch",
        ],
    }


def plan_office_conversion(source_format: str, target_format: str) -> dict[str, Any]:
    """Return a non-executing contract plan for one format pair."""
    source_format = _text(source_format, "source format", 30, required=True)
    target_format = _text(target_format, "target format", 30, required=True)
    if not re.fullmatch(r"[a-z]+", source_format) or not re.fullmatch(r"[a-z]+", target_format):
        raise DocumentPreparationError(
            "unsupported office conversion format", "unsupported_conversion_format"
        )
    known = TEXT_FORMATS | BINARY_FORMATS
    if source_format not in known or target_format not in known:
        raise DocumentPreparationError(
            "unsupported office conversion format", "unsupported_conversion_format"
        )
    rule = _conversion_rule(source_format, target_format)
    return {
        "contract": "editable-office-conversion",
        "version": DOCUMENT_PREPARATION_VERSION,
        **_base("contract_simulation"),
        "source_format": source_format,
        "target_format": target_format,
        **rule,
        "semantic_preservation": "not_assessed",
        "conversion_performed": False,
        "output_created": False,
        "execution_allowed": False,
        "existing_conversion_path_unchanged": rule["action"] == "existing_local_text_conversion",
        "real_account_data": False,
        "non_actions": [
            "No document was read, converted, created, uploaded, or persisted.",
            "No external converter, OCR engine, or office writer was called.",
        ],
    }


__all__ = [
    "DOCUMENT_PREPARATION_VERSION",
    "OCR_IMAGE_XOBJECT_LIMIT",
    "OCR_PAGE_EVIDENCE_LIMIT",
    "PDF_IMAGE_EVIDENCE_SCOPE",
    "SEMANTIC_FIXTURE_LIMIT",
    "SEMANTIC_FIXTURE_SOURCE",
    "SEMANTIC_RESULT_LIMIT",
    "DocumentPreparationError",
    "document_preparation_catalog",
    "ocr_preparation_evidence",
    "ocr_readiness_manifest",
    "office_conversion_contract",
    "plan_office_conversion",
    "semantic_fixture",
    "semantic_search_design",
    "simulate_semantic_search",
]
