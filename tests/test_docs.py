import io
from types import SimpleNamespace

import pytest

from app.docs import CHUNK, DocReader, chunks, detect_mime, office_to_text


class Router:
    def __init__(self): self.calls = []
    async def complete(self, msgs, kind="fast", **k):
        self.calls.append(msgs[1]["content"])
        return type("R", (), {"text": f"ملخص{len(self.calls)}"})()


def _save(o):
    b = io.BytesIO()
    o.save(b)
    return b.getvalue()


def docx_bytes():
    import docx
    d = docx.Document()
    d.add_paragraph("عقد إيجار بقيمة 500 دولار")
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "البند", "القيمة"
    return _save(d)


def xlsx_bytes():
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "مبيعات"
    ws.append(["شهر", "مبلغ"])
    ws.append(["كانون", 120])
    return _save(wb)


def pptx_bytes():
    from pptx import Presentation
    p = Presentation()
    sl = p.slides.add_slide(p.slide_layouts[1])
    sl.shapes.title.text = "خطة الربع"
    return _save(p)


def test_office_extraction():
    assert "عقد إيجار" in office_to_text(docx_bytes(), "", "a.docx") and "القيمة" in office_to_text(docx_bytes(), "", "a.docx")
    assert "مبيعات" in office_to_text(xlsx_bytes(), "", "a.xlsx") and "120" in office_to_text(xlsx_bytes(), "", "a.xlsx")
    assert "خطة الربع" in office_to_text(pptx_bytes(), "", "a.pptx")
    assert office_to_text(b"zip", "application/zip", "a.zip") is None


async def test_docx_goes_through_router_with_untrusted_framing():
    r = Router()
    out = await DocReader(r).read(docx_bytes(), "a.docx", None, "شو قيمة الإيجار؟")
    assert out == "ملخص1" and "500 دولار" in r.calls[0] and "شو قيمة الإيجار" in r.calls[0]


async def test_pdf_and_image_use_native_gemini():
    seen = []

    async def native(data, mime, prompt, key, model):
        seen.append((mime, "لا تنفّذ" in prompt))
        return "قرأته"
    d = DocReader(Router(), "k", native_fn=native)
    assert await d.read(b"%PDF", "x.pdf", "application/pdf") == "قرأته"
    assert await d.read(b"\xff\xd8", "p.jpg", "image/jpeg", "شو بالصورة") == "قرأته"
    assert seen == [("application/pdf", True), ("image/jpeg", True)]


async def test_long_text_is_map_reduced():
    r = Router()
    out = await DocReader(r).read(("كلمة " * (CHUNK // 3)).encode(), "big.txt", "text/plain")
    assert len(r.calls) >= 3 and "ملخصات أجزاء" in r.calls[-1] and out.startswith("ملخص")


async def test_unsupported_too_big_and_corrupt_are_warm_not_errors():
    d = DocReader(Router())
    assert "لسا ما بقراه" in await d.read(b"x", "a.zip", "application/zip")
    assert "أكبر من 19" in await d.read(b"x" * (20 * 1024 * 1024), "a.pdf", "application/pdf")
    assert "ما قدرت أقرأ" in await d.read(b"notadocx", "a.docx", None)


async def test_native_failure_is_warm():
    async def bad(*a): raise RuntimeError("503")
    assert "ما قدرت أقرأ" in await DocReader(Router(), native_fn=bad).read(b"%PDF", "a.pdf", "application/pdf")


def test_helpers():
    assert detect_mime("a.pdf", None) == "application/pdf" and detect_mime("a", "image/png") == "image/png"
    assert len(chunks("x" * 130000)) == 3


async def test_bot_file_flow():
    import io as _io

    from bots.telegram_bot import build_router
    sent = []

    class Bot:
        async def download(self, f): return _io.BytesIO(b"data")

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(t)

    class Docs:
        async def read(self, data, name, mime, cap, chat_id=None): return f"{name}|{mime}|{cap}|{len(data)}"
    r = build_router(object(), [1], None, None, Docs())
    h = next(x for x in r.message.handlers if x.callback.__name__ == "on_file").callback
    await h(Msg(bot=Bot(), chat=SimpleNamespace(id=1), caption="لخص",
                document=SimpleNamespace(file_name="a.pdf", mime_type="application/pdf", file_size=10), photo=None))
    await h(Msg(bot=Bot(), chat=SimpleNamespace(id=1), caption=None, document=None,
                photo=[SimpleNamespace(file_size=5), SimpleNamespace(file_size=9)]))
    assert sent[0] == "a.pdf|application/pdf|لخص|4" and sent[1].startswith("photo.jpg|image/jpeg|اوصف هالصورة") and sent[1].endswith("|4")


@pytest.mark.live
async def test_live_pdf_and_image(tmp_path):
    import os
    import subprocess
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        pytest.skip("no key")
    pdf = open("docs/PROJECT_TREE.pdf", "rb").read()
    out = await DocReader(Router(), key).read(pdf[:], "tree.pdf", "application/pdf", "شو عنوان هالمستند وكم قسم فيه؟")
    print(out)
    assert "شخصي" in out or "مساعد" in out or "مشروع" in out
    png = tmp_path / "a.png"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=white:s=200x80", "-frames:v", "1", str(png)], check=True)
    out2 = await DocReader(Router(), key).read(png.read_bytes(), "a.png", "image/png", "شو لون الصورة؟")
    print(out2)
    assert out2


class CmpRouter:
    def __init__(self):
        self.last = ""

    async def complete(self, messages, kind="deep", **kw):
        self.last = messages[1]["content"]
        return SimpleNamespace(text="اتفاق: الموضوع واحد. فرق: الملف 2 فيه رقم إضافي.", provider="p")


async def test_compare_two_buffered_docs():
    from app.docs import DocReader
    reader = DocReader(CmpRouter())
    reader.note_read(7, "عقد-قديم.docx", "عقد إيجار: الأجار 500 دولار بالشهر.")
    reader.note_read(7, "عقد-جديد.docx", "عقد إيجار: الأجار 600 دولار بالشهر.")
    out = await reader.compare(7)
    assert "اتفاق" in out and "عقد-قديم.docx" in reader.router.last and "600 دولار" in reader.router.last


async def test_compare_needs_two_docs_and_is_per_chat():
    from app.docs import DocReader
    reader = DocReader(CmpRouter())
    reader.note_read(7, "أ.docx", "نص أ")
    assert "ملفين" in await reader.compare(7)  # one file is not enough, names what to do
    reader.note_read(8, "أ.docx", "نص أ")
    reader.note_read(8, "ب.docx", "نص ب")
    assert "اتفاق" in await reader.compare(8)  # chat 8 has its own buffer
    assert "ملفين" in await reader.compare(7)  # chat 7 still has only one


async def test_compare_skill_trigger_and_failure():
    from app.docs import CompareDocs, DocReader
    reader = DocReader(CmpRouter())
    skill = CompareDocs(reader)
    assert await skill.try_handle(7, "شو أخبارك") is None
    assert "ملفين" in await skill.try_handle(7, "قارن بين الملفين")
    reader.note_read(7, "أ", "نص")
    reader.note_read(7, "ب", "نص")

    class Boom:
        async def complete(self, *a, **kw): raise OSError("down")
    reader.router = Boom()
    assert "ما قدرت أقارن هلق" in await skill.try_handle(7, "قارن الملفات")  # honest failure, buffer kept


async def test_video_and_audio_go_native_with_summary_default():
    import io as _io

    from app.docs import VIDEO_SUMMARY_ASK
    from bots.telegram_bot import build_router
    sent, seen = [], []

    class Bot:
        async def download(self, f): return _io.BytesIO(b"vid")

    class Msg(SimpleNamespace):
        async def answer(self, t, **k): sent.append(t)

    class Docs:
        async def read(self, data, name, mime, cap, chat_id=None):
            seen.append((name, mime, cap))
            return "ok"
    r = build_router(object(), [1], None, None, Docs())
    h = next(x for x in r.message.handlers if x.callback.__name__ == "on_file").callback
    base = dict(bot=Bot(), chat=SimpleNamespace(id=1), caption=None, document=None, photo=None)
    await h(Msg(**base, video=SimpleNamespace(file_name=None, mime_type="video/mp4", file_size=10), video_note=None, audio=None))
    await h(Msg(**base, video=None, video_note=None, audio=SimpleNamespace(file_name="a.mp3", mime_type="audio/mpeg", file_size=10)))
    assert seen[0] == ("video.mp4", "video/mp4", VIDEO_SUMMARY_ASK)
    assert seen[1][0] == "a.mp3" and seen[1][2] == ""


async def test_docreader_sends_video_natively():
    calls = []

    async def native(data, mime, prompt, key, model):
        calls.append(mime)
        return "ملخص"
    out = await DocReader(Router(), "k", native_fn=native).read(b"x", "v.mp4", "video/mp4", "لخص")
    assert out == "ملخص" and calls == ["video/mp4"]
