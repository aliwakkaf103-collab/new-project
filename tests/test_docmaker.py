import io

import pytest

from app.docmaker import (
    DocMaker,
    DocSpec,
    Section,
    Table,
    build_docx,
    build_pdf,
    build_pptx,
    build_xlsx,
    wanted_format,
)
from tests.test_extras import R

SPEC = DocSpec(title="تقرير المبيعات", filename="sales", sections=[
    Section(heading="الملخص", paragraphs=["ارتفعت المبيعات هذا الشهر."], bullets=["نقطة أولى", "Second point"]),
    Section(heading="الأرقام", table=Table(headers=["المنتج", "الكمية"], rows=[["قهوة", "12"], ["شاي", "7.5"]]))])


@pytest.mark.parametrize("t,f", [
    ("اعمل لي تقرير عن المبيعات بملف ورد", "docx"), ("جهز لي جدول اكسل للمصاريف", "xlsx"), ("بدي عرض تقديمي عن الذكاء الاصطناعي", "pptx"),
    ("اكتب لي سيرة ذاتية PDF", "pdf"), ("سوي لي ملف pdf للعقد", "pdf")])
def test_natural_requests_pick_the_format(t, f):
    assert wanted_format(t) == f


@pytest.mark.parametrize("t", ["لخص هالملف ورد", "شو رأيك بالاكسل", "كيف أفتح ملف pdf", "اكتب لي رسالة لصديقي", "مرحبا", "x" * 800 + " اعمل ورد"])
def test_ordinary_talk_is_not_hijacked(t):
    assert wanted_format(t) is None


def test_every_builder_makes_a_real_file_that_reads_back():
    import docx
    import openpyxl
    from pptx import Presentation
    d = docx.Document(io.BytesIO(build_docx(SPEC)))
    assert "ارتفعت المبيعات هذا الشهر." in [p.text for p in d.paragraphs] and d.tables[0].rows[1].cells[0].text == "قهوة"
    ws = openpyxl.load_workbook(io.BytesIO(build_xlsx(SPEC))).active
    assert ws["A1"].value == "المنتج" and ws["B2"].value == 12 and ws["B3"].value == 7.5 and ws.sheet_view.rightToLeft
    assert len(Presentation(io.BytesIO(build_pptx(SPEC))).slides) == 3
    pdf = build_pdf(SPEC)
    assert pdf.startswith(b"%PDF") and len(pdf) > 3000


def test_pdf_arabic_text_is_extractable_and_shaped():
    pytest.importorskip("pypdf")
    from pypdf import PdfReader
    t = PdfReader(io.BytesIO(build_pdf(SPEC))).pages[0].extract_text()
    assert t.strip() and "Second point" in t


class MR(R):
    def __init__(self, spec=SPEC, fail=False):
        super().__init__()
        self.spec, self.fail = spec, fail

    async def complete_structured(self, msgs, model, kind="fast", **k):
        if self.fail:
            raise RuntimeError("x")
        return self.spec


async def test_maker_stages_a_file_per_user_rate_limits_and_fails_warmly():
    m = DocMaker(MR(), clock=lambda: 1000.0)
    out = await m.try_handle(1, "اعمل لي تقرير بملف ورد")
    assert "Word" in out and "تقرير المبيعات" in out
    name, data = m.take_file(1)
    assert name == "sales.docx" and data[:2] == b"PK" and m.take_file(1) is None and m.take_file(2) is None
    for _ in range(5):
        await m.try_handle(1, "اعمل لي تقرير بملف ورد")
    assert "بعد شوي" in await m.try_handle(1, "اعمل لي تقرير بملف ورد")
    assert "ما ضبط" in await DocMaker(MR(fail=True)).try_handle(1, "اعمل لي ملف pdf")
    assert await m.try_handle(1, "مرحبا كيفك") is None


@pytest.mark.parametrize("t,f", [
    ("اعمل لي تقرير بالورد", "docx"), ("جهز لي مستند ورد", "docx"), ("اعملي ملف ورد للعقد", "docx"),
    ("حضرلي عقد ورد", "docx"), ("جهزلي جدول اكسل للمصاريف", "xlsx"), ("اعملّي عرض تقديمي عن الصحة", "pptx")])
def test_word_means_the_program_only_with_a_document_cue(t, f):
    assert wanted_format(t) == f


@pytest.mark.parametrize("t", ["بدي ورد وشوكولا لأمي", "اكتب لي رسالة لأمي مع باقة ورد", "اشتري ورد لخطيبتي", "بدي أزرع ورد بالبلكون",
                               "جهز لي ورد وشموع للعشاء", "صمم لي بطاقة ورد", "جهزلي خطة دراسة"])
def test_flowers_are_not_a_word_document(t):
    assert wanted_format(t) is None
