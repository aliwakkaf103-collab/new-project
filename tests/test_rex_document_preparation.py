import base64
import hashlib
import io
import json

import pytest
from fastapi.testclient import TestClient

from rex import document_preparation
from rex.app import create_app
from rex.document_preparation import (
    OCR_PAGE_EVIDENCE_LIMIT,
    SEMANTIC_RESULT_LIMIT,
    DocumentPreparationError,
    document_preparation_catalog,
    ocr_preparation_evidence,
    ocr_readiness_manifest,
    office_conversion_contract,
    plan_office_conversion,
    semantic_fixture,
    semantic_search_design,
    simulate_semantic_search,
)
from rex.documents import (
    DocumentError,
    convert_document,
    extract_document,
    search_segments,
)

NOW = 1_800_000_000.0


def _pdf_bytes(*, pages=1, image=False, text=True):
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    output = io.BytesIO()
    pdf = canvas.Canvas(output)
    picture = ImageReader(Image.new("RGB", (64, 64), "white")) if image else None
    for index in range(pages):
        if text:
            pdf.drawString(72, 720, f"Lease deposit {index + 1}")
        if picture is not None:
            pdf.drawImage(picture, 72, 560, width=128, height=128)
        pdf.showPage()
    pdf.save()
    return output.getvalue()


def _pdf_with_xobject(value):
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject

    output = io.BytesIO()
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    resources = DictionaryObject()
    resources[NameObject("/XObject")] = value
    page[NameObject("/Resources")] = resources
    writer.write(output)
    return output.getvalue()


def _signup(client, name):
    response = client.post(
        "/api/auth/signup",
        json={"name": name, "password": "synthetic-password"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_preparation_catalog_and_ocr_manifest_are_disabled():
    catalog = document_preparation_catalog()
    assert catalog["simulation_only"] is True
    assert catalog["live"] is False and catalog["external_action"] is False
    assert catalog["network_used"] is False and catalog["network_sync"] is False
    assert catalog["oauth_enabled"] is False and catalog["credential_lookup"] is False
    assert catalog["provider_write"] is False and catalog["durable_state_written"] is False
    assert catalog["existing_paths_unchanged"] == {
        "text_creation_and_conversion": True,
        "exact_lexical_search": True,
    }
    assert catalog["surfaces"]["semantic_search"]["embedding_index"] == "not_implemented"
    assert catalog["surfaces"]["office_conversion"]["binary_output"] == "blocked"

    readiness = ocr_readiness_manifest()
    assert readiness["ocr_performed"] is False
    assert readiness["image_extraction"] is False
    assert readiness["capabilities"]["ocr_execution"] == "blocked"
    assert readiness["capabilities"]["external_ocr"] == "blocked"
    assert readiness["consent"]["granted"] is False
    assert readiness["consent"]["status"] == "not_requested"
    assert "ocr" in readiness["blocked_operations"]
    assert "image_upload" in readiness["blocked_operations"]
    assert readiness["page_evidence_limit"] == OCR_PAGE_EVIDENCE_LIMIT


def test_text_pdf_evidence_is_bounded_local_structure_without_text_or_ocr():
    raw = _pdf_bytes(pages=2)
    result = ocr_preparation_evidence("file-1", "lease.pdf", "application/pdf", raw)
    assert result["source_file_id"] == "file-1"
    assert result["source_sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["ocr_applicable"] is True
    assert result["page_count"] == result["returned_pages"] == 2
    assert [page["classification"] for page in result["pages"]] == [
        "text_layer", "text_layer",
    ]
    assert all(page["has_text_layer"] for page in result["pages"])
    assert all(not page["ocr_candidate"] for page in result["pages"])
    assert result["ocr_candidate_pages"] == []
    assert result["total_count"] == 0 and result["total_count_exact"] is True
    assert result["partial"] is False and result["truncated"] is False
    assert result["ocr_performed"] is False and result["image_extraction"] is False
    assert result["local_owner_file_read"] is True
    assert result["external_account_data_accessed"] is False
    assert result["instructions_executed"] is False
    assert result["scripts_executed"] is False and result["links_followed"] is False
    assert "Lease deposit" not in json.dumps(result, ensure_ascii=False)

    text_result = ocr_preparation_evidence(
        "file-2", "notes.txt", "text/plain", "synthetic notes"
    )
    assert text_result["ocr_applicable"] is False
    assert text_result["pages"] == [] and text_result["total_count"] == 0

    unsafe = raw + b"\n/JavaScript"
    with pytest.raises(DocumentError) as rejected:
        ocr_preparation_evidence("file-3", "unsafe.pdf", "application/pdf", unsafe)
    assert rejected.value.code == "active_content"


def test_scanned_and_mixed_pdf_pages_are_flagged_without_image_extraction():
    scanned = ocr_preparation_evidence(
        "scan-1", "scan.pdf", "application/pdf", _pdf_bytes(image=True, text=False)
    )
    page = scanned["pages"][0]
    assert page["has_text_layer"] is False
    assert page["image_count"] == 1
    assert page["classification"] == "image_only_candidate"
    assert page["ocr_candidate"] is True and page["ocr_review_required"] is True
    assert scanned["ocr_candidate_pages"] == [1]
    assert scanned["ocr_performed"] is False and scanned["image_extraction"] is False
    assert "image_bytes" not in page

    mixed = ocr_preparation_evidence(
        "mixed-1", "mixed.pdf", "application/pdf", _pdf_bytes(image=True, text=True)
    )
    mixed_page = mixed["pages"][0]
    assert mixed_page["has_text_layer"] is True
    assert mixed_page["image_count"] == 1
    assert mixed_page["classification"] == "mixed_text_and_images"
    assert mixed_page["ocr_candidate"] is False
    assert mixed_page["ocr_review_required"] is True


def test_pdf_image_xobject_scan_is_capped_with_overflow_detection():
    class Reference:
        def __init__(self):
            self.calls = 0

        def get_object(self):
            self.calls += 1
            return {"/Subtype": "/Image"}

    references = [Reference() for _ in range(101)]

    class Page:
        def get(self, key, default=None):
            assert key == "/Resources"
            return {
                "/XObject": {
                    f"xobject-{index}": reference
                    for index, reference in enumerate(references)
                }
            }

    evidence = document_preparation._pdf_image_evidence(Page())
    assert evidence["image_count"] == 100
    assert evidence["image_count_truncated"] is True
    assert evidence["image_evidence_complete"] is False
    assert evidence["image_evidence_scope"] == "direct_page_xobject_dictionary_only"
    assert all(reference.calls == 1 for reference in references[:100])
    # The 101st entry is used only to detect overflow, never inspected.
    assert references[100].calls == 0


def test_ocr_page_limit_marks_partial_results_and_rejects_invalid_bounds():
    result = ocr_preparation_evidence(
        "file-4", "three.pdf", "application/pdf", _pdf_bytes(pages=3), page_limit=1
    )
    assert result["page_count"] == 3
    assert result["returned_pages"] == 1 and len(result["pages"]) == 1
    assert result["partial"] is True and result["truncated"] is True
    assert result["total_count"] is None and result["total_count_exact"] is False
    assert result["warnings"]

    for invalid in (0, -1, OCR_PAGE_EVIDENCE_LIMIT + 1, True, 1.5):
        with pytest.raises(DocumentPreparationError):
            ocr_preparation_evidence(
                "file-4", "three.pdf", "application/pdf", _pdf_bytes(),
                page_limit=invalid,
            )


@pytest.mark.parametrize("kind", ["string", "number", "null", "array"])
def test_malformed_xobject_containers_are_unknown_not_zero(kind):
    from pypdf.generic import ArrayObject, NullObject, NumberObject, TextStringObject

    values = {
        "string": TextStringObject("not-a-dictionary"),
        "number": NumberObject(7),
        "null": NullObject(),
        "array": ArrayObject(),
    }
    result = ocr_preparation_evidence(
        "malformed-xobject", "malformed.pdf", "application/pdf",
        _pdf_with_xobject(values[kind]),
    )
    page = result["pages"][0]
    assert page["image_count"] is None
    assert page["image_inspection_error"] is True
    assert page["image_evidence_complete"] is False
    assert page["classification"] == "image_evidence_unknown"
    assert page["ocr_candidate"] is False
    assert page["ocr_review_required"] is True
    assert result["partial"] is True
    assert result["image_evidence_complete"] is False
    assert result["total_count"] is None
    assert result["total_count_exact"] is False


def test_textless_page_without_direct_image_entries_requires_review():
    from pypdf.generic import DictionaryObject

    result = ocr_preparation_evidence(
        "inconclusive-xobject", "inconclusive.pdf", "application/pdf",
        _pdf_with_xobject(DictionaryObject()),
    )
    page = result["pages"][0]
    assert page["has_text_layer"] is False
    assert page["image_count"] is None
    assert page["image_evidence_unsupported"] is True
    assert page["image_evidence_complete"] is False
    assert page["classification"] == "image_evidence_unknown"
    assert page["ocr_candidate"] is False
    assert page["ocr_review_required"] is True
    assert result["partial"] is True
    assert result["total_count"] is None


@pytest.mark.parametrize(
    ("image_evidence", "expected_truncated"),
    [
        (
            {
                "image_count": None,
                "image_count_truncated": False,
                "image_inspection_error": True,
            },
            False,
        ),
        ({"image_count": 0, "image_count_truncated": True}, True),
    ],
)
def test_ocr_incomplete_image_evidence_fails_closed(
    monkeypatch, image_evidence, expected_truncated
):
    monkeypatch.setattr(
        "rex.document_preparation._pdf_image_evidence",
        lambda _page: image_evidence,
    )
    result = ocr_preparation_evidence(
        "file-unknown", "unknown.pdf", "application/pdf", _pdf_bytes()
    )
    page = result["pages"][0]
    assert page["classification"] == "text_and_image_unknown"
    assert page["ocr_review_required"] is True
    assert page["ocr_candidate"] is False
    assert result["partial"] is True
    assert result["truncated"] is expected_truncated
    assert result["image_evidence_complete"] is False
    assert result["total_count"] is None
    assert result["total_count_exact"] is False
    assert result["warnings"]


def test_semantic_design_is_deterministic_and_synthetic_only():
    first = semantic_search_design()
    second = semantic_search_design()
    assert first == second
    assert first["simulation_only"] is True and first["live"] is False
    assert first["semantic_index"] == "not_implemented"
    assert first["embeddings_computed"] is False
    assert first["vector_index_created"] is False
    assert first["semantic_ranking_performed"] is False
    assert first["current_search"].startswith("exact normalized")

    fixture = first["synthetic_fixture"]
    assert fixture["source"] == "synthetic://document-search"
    assert fixture["item_count"] == 3
    assert len(fixture["sha256"]) == 64
    assert fixture["real_account_data"] is False
    assert fixture["matching"].startswith("normalized exact query-key")
    assert {item["id"] for item in fixture["items"]} == {
        "synthetic-lease-1", "synthetic-insurance-1", "synthetic-cooking-1",
    }
    assert first["network_used"] is False and first["durable_state_written"] is False

    mutable = semantic_fixture()
    mutable["items"].clear()
    assert semantic_fixture()["items"]


def test_semantic_simulation_uses_labels_not_semantic_inference():
    lease = simulate_semantic_search("rent")
    assert lease["status"] == "ok" and lease["count"] == 1
    assert lease["fixture_sha256"] == semantic_search_design()["synthetic_fixture"]["sha256"]
    assert lease["results"][0]["id"] == "synthetic-lease-1"
    assert lease["results"][0]["match"] == "synthetic_fixture_query_key"
    assert lease["results"][0]["citation"] == "synthetic paragraph 1"
    assert lease["results"][0]["semantic_evidence"] == (
        "fixture_supplied_label_not_model_inference"
    )
    assert lease["semantic_search_performed"] is False
    assert lease["embeddings_computed"] is False
    assert lease["vector_index_created"] is False
    assert lease["real_account_data"] is False
    assert lease["result_persisted"] is False

    arabic = simulate_semantic_search("تامين")
    assert [item["id"] for item in arabic["results"]] == ["synthetic-insurance-1"]
    negative = simulate_semantic_search("cooking")
    assert negative["results"][0]["fixture_relevance"] == "unrelated"

    # A paraphrase is not silently treated as a semantic match.
    paraphrase = simulate_semantic_search("renewal terms")
    assert paraphrase["status"] == "empty"
    assert paraphrase["results"] == [] and paraphrase["total_count"] == 0


def test_semantic_fixture_validation_and_result_caps_fail_closed():
    fixture = semantic_fixture()
    original = fixture["items"][0]
    fixture["items"] = [
        {**original, "id": f"synthetic-lease-{index}", "query_keys": ["lease"]}
        for index in range(3)
    ]
    result = simulate_semantic_search("lease", fixture, limit=1)
    assert result["count"] == 1 and result["total_count"] == 3
    assert result["total_count_exact"] is True
    assert result["truncated"] is True and result["partial"] is True
    assert result["warnings"]

    invalid_fixtures = []
    live = semantic_fixture()
    live["source"] = "live://document-search"
    invalid_fixtures.append(live)
    extra = semantic_fixture()
    extra["unexpected"] = True
    invalid_fixtures.append(extra)
    duplicate = semantic_fixture()
    duplicate["items"][1]["id"] = duplicate["items"][0]["id"]
    invalid_fixtures.append(duplicate)
    unknown_item = semantic_fixture()
    unknown_item["items"][0]["embedding"] = [0.1, 0.2]
    invalid_fixtures.append(unknown_item)
    bad_relevance = semantic_fixture()
    bad_relevance["items"][0]["fixture_relevance"] = "unknown"
    invalid_fixtures.append(bad_relevance)
    bad_keys = semantic_fixture()
    bad_keys["items"][0]["query_keys"] = []
    invalid_fixtures.append(bad_keys)
    bad_text = semantic_fixture()
    bad_text["items"][0]["text"] = "bad\x00text"
    invalid_fixtures.append(bad_text)
    for invalid in invalid_fixtures:
        with pytest.raises(DocumentPreparationError):
            simulate_semantic_search("lease", invalid)

    for invalid in (0, SEMANTIC_RESULT_LIMIT + 1, True, 1.5):
        with pytest.raises(DocumentPreparationError):
            simulate_semantic_search("lease", limit=invalid)
    for invalid in ("", "   ", "!!!", "x" * 501):
        with pytest.raises(DocumentPreparationError):
            simulate_semantic_search(invalid)


def test_office_conversion_contract_is_non_executing_and_complete():
    contract = office_conversion_contract()
    assert contract["simulation_only"] is True and contract["live"] is False
    assert contract["conversion_performed"] is False
    assert contract["binary_office_write"] is False
    assert contract["semantic_preservation"] == "not_assessed"
    assert contract["editable_office_targets"]["docx"]["execution"] == "blocked"
    assert contract["editable_office_targets"]["xlsx"]["execution"] == "blocked"
    assert len(contract["rule_families"]) == 4
    assert "formula_execution" in contract["blocked_operations"]
    assert "external_conversion" in contract["blocked_operations"]

    existing = plan_office_conversion("text", "markdown")
    assert existing["action"] == "existing_local_text_conversion"
    assert existing["contract_status"] == "existing_unchanged"
    assert existing["existing_conversion_path_unchanged"] is True
    assert existing["conversion_performed"] is False
    assert existing["execution_allowed"] is False

    for source, target in (
        ("docx", "text"), ("xlsx", "csv"), ("pdf", "json"),
        ("text", "docx"), ("markdown", "xlsx"), ("csv", "pdf"),
        ("docx", "xlsx"), ("pdf", "docx"),
    ):
        plan = plan_office_conversion(source, target)
        assert plan["action"] == "contract_only"
        assert plan["contract_status"] == "designed_not_implemented_execution_blocked"
        assert plan["requirements"]
        assert plan["conversion_performed"] is False
        assert plan["output_created"] is False
        assert plan["applied"] is False and plan["execution_allowed"] is False
        assert plan["network_used"] is False and plan["provider_write"] is False

    ocr_plan = plan_office_conversion("pdf", "text")
    assert any("OCR" in requirement for requirement in ocr_plan["requirements"])
    writer_plan = plan_office_conversion("text", "docx")
    assert any("OOXML writer" in requirement for requirement in writer_plan["requirements"])

    for source, target in (("zip", "text"), ("DOCX", "text"), ("text", "zip"), ("", "text")):
        with pytest.raises(DocumentPreparationError):
            plan_office_conversion(source, target)


def test_existing_text_conversion_and_exact_search_remain_unchanged():
    converted = convert_document(
        "note.txt", "text/plain", "Line one\nLine two", "markdown"
    )
    assert converted["format"] == "markdown"
    assert converted["content"] == "Line one\nLine two"
    assert converted["live"] is False

    extracted = extract_document("note-1", "note.txt", "text/plain", "Line one\nLine two")
    matches = search_segments(extracted["segments"], "Line")
    assert matches and matches[0]["match"] == "verbatim_normalized"
    assert search_segments(extracted["segments"], "semantic paraphrase") == []

    with pytest.raises(DocumentError) as rejected:
        convert_document(
            "lease.pdf", "application/pdf", _pdf_bytes(), "docx"
        )
    assert rejected.value.code == "conversion_unsupported"


def test_document_preparation_api_auth_csrf_owner_isolation_and_no_persistence(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as first:
        assert first.get("/api/documents/preparation").status_code == 401
        assert first.get("/api/documents/ocr/readiness").status_code == 401
        assert first.get("/api/documents/semantic-search/design").status_code == 401
        assert first.get("/api/documents/office-conversion/contract").status_code == 401
        assert first.post(
            "/api/documents/semantic-search/simulate", json={"query": "lease"}
        ).status_code == 401

        auth = _signup(first, "document-preparation-owner")
        headers = {"X-Rex-CSRF": auth["csrf"]}
        assert first.post(
            "/api/documents/semantic-search/simulate", json={"query": "lease"}
        ).status_code == 403
        assert first.post(
            "/api/documents/office-conversion/plan",
            json={"source_format": "docx", "target_format": "text"},
        ).status_code == 403

        encoded = base64.b64encode(_pdf_bytes(pages=2)).decode("ascii")
        uploaded = first.post(
            "/api/files", headers=headers,
            json={
                "name": "lease.pdf", "mime": "application/pdf",
                "content": encoded, "content_encoding": "base64",
            },
        )
        assert uploaded.status_code == 201, uploaded.text
        file_id = uploaded.json()["item"]["id"]
        before_audit = first.get("/api/audit").json()
        before_files = first.get("/api/files").json()

        assert first.post(f"/api/files/{file_id}/ocr-preparation").status_code == 403
        evidence = first.post(
            f"/api/files/{file_id}/ocr-preparation", headers=headers,
            params={"page_limit": 1},
        )
        assert evidence.status_code == 200, evidence.text
        assert evidence.json()["page_count"] == 2
        assert evidence.json()["returned_pages"] == 1
        assert evidence.json()["partial"] is True
        assert evidence.json()["ocr_performed"] is False

        simulated = first.post(
            "/api/documents/semantic-search/simulate", headers=headers,
            json={"query": "rent", "limit": 1},
        )
        assert simulated.status_code == 200, simulated.text
        assert simulated.json()["source"] == "synthetic://document-search"
        assert simulated.json()["results"][0]["id"] == "synthetic-lease-1"
        planned = first.post(
            "/api/documents/office-conversion/plan", headers=headers,
            json={"source_format": "docx", "target_format": "text"},
        )
        assert planned.status_code == 200, planned.text
        assert planned.json()["action"] == "contract_only"
        assert planned.json()["output_created"] is False

        assert first.get("/api/documents/preparation").status_code == 200
        assert first.get("/api/documents/ocr/readiness").json()["ocr_performed"] is False
        design = first.get("/api/documents/semantic-search/design")
        assert design.status_code == 200
        assert design.json()["synthetic_fixture"]["real_account_data"] is False
        conversion = first.get("/api/documents/office-conversion/contract")
        assert conversion.status_code == 200
        assert conversion.json()["conversion_performed"] is False

        # Preparation and simulation routes write neither files nor audit rows.
        assert first.get("/api/audit").json() == before_audit
        assert first.get("/api/files").json() == before_files

        # Even an already-expired derived-text row is untouched by this read:
        # the preparation route must not trigger the store's retention cleanup.
        store = app.state.store
        with store.lock, store.db:
            store.db.execute(
                """
                UPDATE file_metadata
                SET retain_extracted_text=1,retention_expires_at=?,retained_text_json=?
                WHERE file_id=?
                """,
                (NOW - 1, json.dumps({"segments": []}), file_id),
            )
        retention_before = tuple(store.db.execute(
            """
            SELECT retain_extracted_text,retention_expires_at,retained_text_json
            FROM file_metadata WHERE file_id=?
            """,
            (file_id,),
        ).fetchone())
        assert first.post(
            f"/api/files/{file_id}/ocr-preparation", headers=headers
        ).status_code == 200
        retention_after = tuple(store.db.execute(
            """
            SELECT retain_extracted_text,retention_expires_at,retained_text_json
            FROM file_metadata WHERE file_id=?
            """,
            (file_id,),
        ).fetchone())
        assert retention_after == retention_before
        assert first.get("/api/audit").json() == before_audit

        invalid_cases = [
            first.post(
                "/api/documents/semantic-search/simulate", headers=headers,
                json={"query": "lease", "limit": SEMANTIC_RESULT_LIMIT + 1},
            ),
            first.post(
                "/api/documents/semantic-search/simulate", headers=headers,
                json={"query": "lease", "fixture": semantic_fixture()},
            ),
            first.post(
                "/api/documents/office-conversion/plan", headers=headers,
                json={"source_format": "zip", "target_format": "text"},
            ),
            first.post(
                f"/api/files/{file_id}/ocr-preparation", headers=headers,
                params={"page_limit": 0},
            ),
        ]
        assert [response.status_code for response in invalid_cases] == [422] * 4
        assert invalid_cases[2].json()["code"] == "unsupported_conversion_format"

        other_app = create_app(tmp_path, clock=lambda: NOW)
        with TestClient(other_app) as other:
            other_auth = _signup(other, "document-preparation-other")
            other_headers = {"X-Rex-CSRF": other_auth["csrf"]}
            isolated = other.post(
                f"/api/files/{file_id}/ocr-preparation", headers=other_headers
            )
            assert isolated.status_code == 404
            other_simulation = other.post(
                "/api/documents/semantic-search/simulate", headers=other_headers,
                json={"query": "lease"},
            )
            assert other_simulation.status_code == 200
            assert other_simulation.json()["real_account_data"] is False
            assert file_id not in json.dumps(other_simulation.json())
