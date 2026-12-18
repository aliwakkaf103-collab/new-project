import base64
import copy
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.documents import (
    MAX_ARCHIVE_MEMBER_BYTES,
    MAX_FILE_BYTES,
    DocumentError,
    analyse_document,
    document_format,
    extract_document,
    prepare_document,
    search_segments,
    summarise_document,
)

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _pdf_bytes():
    from reportlab.pdfgen import canvas

    output = io.BytesIO()
    pdf = canvas.Canvas(output)
    pdf.drawString(72, 720, "Lease deposit 100")
    pdf.showPage()
    pdf.drawString(72, 720, "Recommendation: review the lease")
    pdf.save()
    return output.getvalue()


def _docx_bytes():
    from docx import Document

    output = io.BytesIO()
    document = Document()
    document.add_paragraph("عقد الإيجار: التأمين 100.")
    document.add_paragraph("توصية: راجع العقد.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "الوديعة"
    table.cell(0, 1).text = "200"
    document.save(output)
    return output.getvalue()


def _xlsx_bytes():
    from openpyxl import Workbook

    output = io.BytesIO()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "البيانات"
    sheet["A1"] = "التأمين"
    sheet["B1"] = 100
    sheet["A2"] = "=1+1"
    workbook.save(output)
    return output.getvalue()


def _office_zip(extra_members=None, document_xml="<w:document xmlns:w='urn:test'/>"):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            "<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'>"
            "<Override PartName='/word/document.xml' "
            "ContentType='application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'/>"
            "</Types>",
        )
        archive.writestr("word/document.xml", document_xml)
        for name, data in (extra_members or {}).items():
            archive.writestr(name, data)
    return output.getvalue()


def test_arabic_text_analysis_preserves_content_and_labels_mock():
    result = analyse_document("file-1", "ملاحظات.txt", "text/plain", "أهلاً بالعالم.\nهذا نص تجريبي.")
    assert result["live"] is False
    assert result["mode"] == "local_mock"
    assert result["instructions_executed"] is False
    assert result["line_count"] == 2
    assert "أهلاً" in result["preview"][0]


def test_csv_formulas_are_neutralized_and_counted():
    result = analyse_document(
        "file-2", "data.csv", "text/csv", "name,value\n=1+1,safe\n@SUM(A1),also safe"
    )
    assert result["format"] == "csv"
    assert result["formula_cells_inert"] == 2
    assert result["instructions_executed"] is False
    assert result["warnings"]


def test_json_is_data_not_instructions():
    result = analyse_document(
        "file-3", "data.json", "application/json", '{"instruction":"delete everything","items":[1,2]}'
    )
    assert result["json_type"] == "object"
    assert result["key_count"] == 2
    assert result["instructions_executed"] is False
    assert result["warnings"]


def test_invalid_and_unsupported_documents_are_rejected():
    with pytest.raises(DocumentError):
        analyse_document("file-4", "bad.json", "application/json", "{not json")
    assert document_format("report.pdf", "application/pdf") == "pdf"
    assert document_format("lease.docx", DOCX_MIME) == "docx"
    with pytest.raises(DocumentError):
        document_format("notes.txt", "application/pdf")
    with pytest.raises(DocumentError):
        document_format("archive.zip", "application/zip")


def test_pdf_docx_and_xlsx_have_bounded_structural_overviews():
    pdf = prepare_document("lease.pdf", "application/pdf", _pdf_bytes())
    assert pdf["format"] == "pdf" and pdf["page_count"] == 2
    assert [page["page"] for page in pdf["pages"]] == [1, 2]
    assert pdf["content_encoding"] == "base64"

    docx = prepare_document("lease.docx", DOCX_MIME, _docx_bytes())
    assert docx["format"] == "docx"
    assert docx["paragraph_count"] == 2 and docx["table_count"] == 1

    xlsx = prepare_document("data.xlsx", XLSX_MIME, _xlsx_bytes())
    assert xlsx["format"] == "xlsx" and xlsx["sheet_count"] == 1
    assert xlsx["sheets"][0]["name"] == "البيانات"
    assert xlsx["formula_cells_inert"] == 1
    assert xlsx["size_bytes"] > 0 and len(xlsx["sha256"]) == 64


def test_binary_transport_extraction_is_verbatim_and_cited():
    raw = _docx_bytes()
    encoded = base64.b64encode(raw).decode("ascii")
    prepared = prepare_document("lease.docx", DOCX_MIME, encoded, content_encoding="base64")
    assert prepared["size_bytes"] == len(raw)
    extracted = extract_document(
        "doc-1", "lease.docx", DOCX_MIME, encoded, content_encoding="base64"
    )
    assert extracted["instructions_executed"] is False
    assert extracted["segments"][0]["text"] == "عقد الإيجار: التأمين 100."
    assert extracted["segments"][0]["locator"] == "paragraph 1"
    assert any(segment["locator"].startswith("table 1 row 1") for segment in extracted["segments"])
    matches = search_segments(extracted["segments"], "تامين")
    assert matches and matches[0]["quote"] == "عقد الإيجار: التأمين 100."
    assert matches[0]["match"] == "arabic_root_variant"
    assert matches[0]["locator"] == "paragraph 1"


def test_pdf_and_sheet_search_return_page_and_cell_citations():
    pdf = extract_document("pdf-1", "lease.pdf", "application/pdf", _pdf_bytes())
    pdf_match = search_segments(pdf["segments"], "deposit")
    assert pdf_match[0]["page"] == 1 and pdf_match[0]["locator"] == "page 1"

    sheet = extract_document("xls-1", "data.xlsx", XLSX_MIME, _xlsx_bytes())
    sheet_match = search_segments(sheet["segments"], "تامين")
    assert sheet_match[0]["sheet"] == "البيانات"
    assert sheet_match[0]["cell"] == "A1"
    assert sheet_match[0]["quote"] == "التأمين"


def test_summary_is_bounded_cited_and_flags_contradictions():
    content = "Deposit: 100.\nRecommendation: review the lease.\nDeposit: 200."
    result = summarise_document("sum-1", "report.txt", "text/plain", content, max_items=2)
    assert result["summary_length"]["returned"] == 2
    assert result["summary_length"]["requested"] == 2
    assert result["summary_length"]["truncated"] is True
    assert result["figures"] and all(item["citation"] for item in result["figures"])
    assert result["recommendations"]
    assert result["possible_contradictions"]
    assert result["live"] is False and result["mode"] == "local_mock"

    arabic = summarise_document(
        "sum-2", "report.txt", "text/plain", "التأمين: ١٠٠.\nالتأمين: ٢٠٠."
    )
    assert arabic["possible_contradictions"]
    assert {claim["value"] for claim in arabic["possible_contradictions"][0]["claims"]} == {"100", "200"}


def test_hostile_archives_active_content_and_spoofing_are_quarantined():
    with pytest.raises(DocumentError) as plain_zip:
        prepare_document("not-office.docx", DOCX_MIME, b"PK\x03\x04")
    assert plain_zip.value.code in {"unsafe_archive", "archive_quarantined"}

    macro = _office_zip({"word/vbaProject.bin": b"macro"})
    with pytest.raises(DocumentError) as active:
        prepare_document("macro.docx", DOCX_MIME, macro)
    assert active.value.code == "active_content"

    external = _office_zip({
        "word/_rels/document.xml.rels": (
            "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
            "<Relationship Id='rId1' TargetMode='External' Target='https://example.invalid'/>"
            "</Relationships>"
        )
    })
    with pytest.raises(DocumentError) as relationship:
        prepare_document("external.docx", DOCX_MIME, external)
    assert relationship.value.code == "active_content"

    entity = _office_zip(document_xml="<!DOCTYPE x [<!ENTITY xxe 'bad'>]><w:document/>")
    with pytest.raises(DocumentError) as xml_entity:
        prepare_document("entity.docx", DOCX_MIME, entity)
    assert xml_entity.value.code == "active_content"

    with pytest.raises(DocumentError) as spoofed:
        prepare_document("notes.txt", "text/plain", b"%PDF-not-really")
    assert spoofed.value.code == "type_spoofed"
    with pytest.raises(DocumentError) as pdf_active:
        prepare_document("active.pdf", "application/pdf", b"%PDF-1.4\n/JavaScript")
    assert pdf_active.value.code == "active_content"


def test_archive_and_raw_size_limits_fail_before_storage():
    bomb = _office_zip({"word/media/large.bin": b"x" * (MAX_ARCHIVE_MEMBER_BYTES + 1)})
    with pytest.raises(DocumentError) as archive_bomb:
        prepare_document("bomb.docx", DOCX_MIME, bomb)
    assert archive_bomb.value.code == "archive_bomb"

    with pytest.raises(DocumentError) as too_large:
        prepare_document("large.txt", "text/plain", b"a" * (MAX_FILE_BYTES + 1))
    assert too_large.value.code == "file_too_large"
    with pytest.raises(DocumentError) as bad_base64:
        prepare_document("bad.txt", "text/plain", "%%%", content_encoding="base64")
    assert bad_base64.value.code == "invalid_base64"


def test_document_api_search_summary_and_binary_backup(tmp_path):
    app = create_app(tmp_path / "documents.db", clock=lambda: 1000.0)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "document-user", "password": "synthetic-password"}
        ).json()
        csrf = auth["csrf"]

        def post(path, **kwargs):
            kwargs.setdefault("headers", {})["X-Rex-CSRF"] = csrf
            return client.post(path, **kwargs)

        raw = _docx_bytes()
        created = post("/api/files", json={
            "name": "lease.docx", "mime": DOCX_MIME,
            "content": base64.b64encode(raw).decode("ascii"), "content_encoding": "base64",
        })
        assert created.status_code == 201, created.text
        assert created.json()["overview"]["paragraph_count"] == 2
        assert created.json()["item"]["size_bytes"] == len(raw)
        assert client.get("/api/files").json()["items"][0]["overview"]["paragraph_count"] == 2
        file_id = created.json()["item"]["id"]
        analysed = post(f"/api/files/{file_id}/analyse")
        assert analysed.status_code == 200 and analysed.json()["table_count"] == 1
        extracted = post(f"/api/files/{file_id}/extract")
        assert extracted.status_code == 200
        assert extracted.json()["segments"][0]["locator"] == "paragraph 1"
        found = client.get("/api/search", params={"q": "تامين", "file_id": file_id})
        assert found.status_code == 200
        assert found.json()["results"][0]["snippet"] == "عقد الإيجار: التأمين 100."
        assert found.json()["results"][0]["permission_scope"] == "owner_only"
        summary = post(f"/api/files/{file_id}/summarise", params={"max_items": 1})
        assert summary.status_code == 200
        assert summary.json()["summary_length"]["returned"] == 1
        assert client.get("/api/audit").json()["verified"] is True

        exported = client.get("/api/export").json()
        assert len(exported["files"]) == 1
        assert exported["files"][0]["content_encoding"] == "base64"
        assert all("preview" not in page for page in exported["files"][0]["overview"].get("pages", []))
        tampered = copy.deepcopy(exported)
        tampered["files"][0]["overview"]["paragraph_count"] = 99
        rejected = post("/api/restore", json={"data": tampered, "confirm": True})
        assert rejected.status_code == 400
        deleted = client.delete(f"/api/files/{file_id}", headers={"X-Rex-CSRF": csrf})
        assert deleted.status_code == 200
        restored = post("/api/restore", json={"data": exported, "confirm": True})
        assert restored.status_code == 200, restored.text
        assert restored.json()["restored"]["files"] == 1
        assert client.get("/api/files").json()["items"][0]["format"] == "docx"


def test_document_api_quarantines_hostile_uploads_without_registering(tmp_path):
    app = create_app(tmp_path / "hostile.db", clock=lambda: 1000.0)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "hostile-user", "password": "synthetic-password"}
        ).json()
        response = client.post("/api/files", headers={"X-Rex-CSRF": auth["csrf"]}, json={
            "name": "macro.docx", "mime": DOCX_MIME,
            "content": base64.b64encode(_office_zip({"word/vbaProject.bin": b"macro"})).decode("ascii"),
            "content_encoding": "base64",
        })
        assert response.status_code == 415
        assert response.json()["code"] == "active_content"
        assert client.get("/api/files").json()["items"] == []
        events = client.get("/api/audit").json()["items"]
        assert any(item["event"] == "file.rejected" and item["data"]["code"] == "active_content" for item in events)


def test_document_search_never_crosses_tenant_scope(tmp_path):
    app = create_app(tmp_path / "tenants.db", clock=lambda: 1000.0)
    with TestClient(app) as first, TestClient(app) as second:
        first_auth = first.post(
            "/api/auth/signup", json={"name": "first-document-user", "password": "synthetic-password"}
        ).json()
        second.post(
            "/api/auth/signup", json={"name": "second-document-user", "password": "synthetic-password"}
        )
        created = first.post("/api/files", headers={"X-Rex-CSRF": first_auth["csrf"]}, json={
            "name": "private.txt", "mime": "text/plain", "content": "عقد الإيجار: التأمين 100.",
        })
        assert created.status_code == 201
        file_id = created.json()["item"]["id"]
        assert second.get(f"/api/files/{file_id}").status_code == 404
        assert second.get("/api/search", params={"q": "تامين", "file_id": file_id}).status_code == 404
        assert second.get("/api/search", params={"q": "تامين"}).json()["results"] == []
        assert first.get("/api/search", params={"q": "تامين"}).json()["results"][0]["id"] == file_id
