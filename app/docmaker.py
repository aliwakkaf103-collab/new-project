"""Creates real documents on request (tree 13.3, library batch 3): Word, Excel, PowerPoint and PDF, with Arabic and RTL done properly.
"اعمل لي تقرير عن كذا بملف ورد" -> the model writes structured content (DocSpec), python-docx / openpyxl / python-pptx / reportlab
build the file, Telegram sends it. Built from the user's own request only; nothing is claimed that the file does not contain."""
from __future__ import annotations

import io
import re
import time
from collections import defaultdict, deque
from pathlib import Path

from pydantic import BaseModel, Field

FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"  # inside app/ so the Docker COPY app app ships it
PER_HOUR, MAX_FILE = 6, 15 * 1024 * 1024
FORMATS = {"docx": r"ملف\s*(?:ال)?ورد|(?<!\w)(?:ب|على\s*)?(?:ال)?ورد(?!\w)[^\n]{0,25}(?:تقرير|مستند|وثيقة|سيرة|عقد)|(?:تقرير|مستند|وثيقة|سيرة|عقد)[^\n]{0,40}(?<!\w)(?:ب|على\s*)?(?:ال)?ورد(?!\w)|وورد|word|docx", "xlsx": r"اكسل|إكسل|اكسيل|excel|xlsx|جدول\s+بيانات|سبريد\s*شيت", "pptx": r"بوربوينت|باوربوينت|power\s*point|pptx|عرض\s+تقديمي|سلايدات|شرائح",
           "pdf": r"بي\s*دي\s*اف|pdf"}
VERB = r"(?:اعمل|اعملي|اعمللي|سو[يّ]|جهز|جهّز|حضر|حضّر|اكتب|انشئ|أنشئ|صمم|صمّم|ولد|ولّد|طلع|اصنع|بدي|أريد|اريد|ابني)(?:لي|لنا|ني)?"
FMT_ANY = "|".join(f"(?:{v})" for v in FORMATS.values())
TRIGGER = re.compile(rf"(?:{VERB}\b[^\n]{{0,60}}?(?:{FMT_ANY})|(?:{FMT_ANY})\b[^\n]{{0,25}}?\b{VERB})", re.I)
NOT_MAKING = re.compile(r"(?:لخص|لخّص|اقرا|اقرأ|اشرح|حلل|حلّل|شو\s+فيه|شو\s+بهالملف)")


def wanted_format(text: str) -> str | None:
    t = text or ""
    if len(t) > 700 or not TRIGGER.search(t) or NOT_MAKING.search(t[:25]):
        return None
    for k, pat in FORMATS.items():
        if re.search(pat, t, re.I):
            return k
    return None


class Table(BaseModel):
    headers: list[str]
    rows: list[list[str]]


class Section(BaseModel):
    heading: str = ""
    paragraphs: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    table: Table | None = None


class DocSpec(BaseModel):
    title: str = Field(description="document title, in the language the user wrote in")
    sections: list[Section] = Field(description="1 to 8 sections in order. For pptx each section is one slide (heading + up to 6 short bullets). For xlsx only tables matter")
    filename: str = Field(default="document", description="short ascii file name without extension")


SYS = ("أنت تكتب محتوى مستند حقيقي يطلبه علي. اكتب بنفس لغة طلبه (غالبا عربية فصحى بسيطة، وبأرقام وحقائق صحيحة فقط). لا تخترع أرقاما أو مصادر أو "
       "اقتباسات. إذا ناقصك معلومة خاصة بعلي اكتب مكانها [ ... ] بدل أن تخمّن. للإكسل أعطِ جداول بعناوين أعمدة وصفوف. للبوربوينت كل قسم شريحة بنقاط قصيرة.")


def _rtl(text: str) -> bool:
    return bool(re.search(r"[\u0600-\u06FF]", text or ""))


def build_docx(spec: DocSpec) -> bytes:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    d = docx.Document()

    def rtl(p, text):
        if _rtl(text):
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            ppr = p._p.get_or_add_pPr()
            ppr.append(OxmlElement("w:bidi"))
            for r in p.runs:
                rpr = r._r.get_or_add_rPr()
                rpr.append(OxmlElement("w:rtl"))
                f = rpr.find(qn("w:rFonts"))
                if f is None:
                    f = OxmlElement("w:rFonts")
                    rpr.append(f)
                f.set(qn("w:cs"), "Arial")
    rtl(d.add_heading(spec.title, 0), spec.title)
    for s in spec.sections:
        if s.heading:
            rtl(d.add_heading(s.heading, 1), s.heading)
        for t in s.paragraphs:
            rtl(d.add_paragraph(t), t)
        for b in s.bullets:
            rtl(d.add_paragraph(b, style="List Bullet"), b)
        if s.table and s.table.headers:
            tb = d.add_table(rows=1, cols=len(s.table.headers))
            tb.style = "Light Grid Accent 1"
            for i, h in enumerate(s.table.headers):
                tb.rows[0].cells[i].text = h
            for row in s.table.rows:
                cells = tb.add_row().cells
                for i in range(len(s.table.headers)):
                    cells[i].text = row[i] if i < len(row) else ""
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def build_xlsx(spec: DocSpec) -> bytes:
    import openpyxl
    from openpyxl.styles import Font
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    n = 0
    for s in spec.sections:
        if not (s.table and s.table.headers):
            continue
        n += 1
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", " ", (s.heading or f"Sheet{n}"))[:31])
        ws.sheet_view.rightToLeft = any(_rtl(h) for h in s.table.headers)
        ws.append(s.table.headers)
        for c in ws[1]:
            c.font = Font(bold=True)
        for row in s.table.rows:
            ws.append([_num(v) for v in row])
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(48, max(10, max(len(str(c.value or "")) for c in col) + 2))
    if n == 0:  # no table in the content: put the text in one sheet rather than failing
        ws = wb.create_sheet("Sheet1")
        for s in spec.sections:
            for t in [s.heading, *s.paragraphs, *s.bullets]:
                if t:
                    ws.append([t])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _num(v: str):
    t = str(v).strip().replace(",", "")
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    if re.fullmatch(r"-?\d*\.\d+", t):
        return float(t)
    return v


def build_pptx(spec: DocSpec) -> bytes:
    from pptx import Presentation
    from pptx.enum.text import PP_ALIGN
    pr = Presentation()
    sl = pr.slides.add_slide(pr.slide_layouts[0])
    sl.shapes.title.text = spec.title
    for s in spec.sections:
        sl = pr.slides.add_slide(pr.slide_layouts[1])
        sl.shapes.title.text = s.heading or spec.title
        tf = sl.placeholders[1].text_frame
        items = [*s.paragraphs, *s.bullets]
        if s.table:
            items += [" | ".join(s.table.headers)] + [" | ".join(r) for r in s.table.rows[:6]]
        for i, t in enumerate(items[:8]):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.text = t
            if _rtl(t):
                p.alignment = PP_ALIGN.RIGHT
    buf = io.BytesIO()
    pr.save(buf)
    return buf.getvalue()


def shape(text: str) -> str:
    """Arabic letters joined and reordered for PDF drawing (reportlab does no shaping itself)."""
    if not _rtl(text):
        return text
    import arabic_reshaper
    from bidi.algorithm import get_display
    return get_display(arabic_reshaper.reshape(text))


def build_pdf(spec: DocSpec) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, TableStyle
    from reportlab.platypus import Table as RTable
    for name, f in (("Naskh", "DejaVuSans.ttf"), ("Naskh-B", "DejaVuSans-Bold.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / f)))
    base = ParagraphStyle("b", fontName="Naskh", fontSize=12, leading=20)

    def st(t, bold=False, size=12):
        return ParagraphStyle("x", parent=base, fontName="Naskh-B" if bold else "Naskh", fontSize=size, leading=size + 8, alignment=TA_RIGHT if _rtl(t) else 0)

    def esc(t):
        return shape(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=50, rightMargin=50, topMargin=50, bottomMargin=50, title=spec.title)
    flow = [Paragraph(esc(spec.title), st(spec.title, True, 20)), Spacer(1, 12)]
    for s in spec.sections:
        if s.heading:
            flow += [Paragraph(esc(s.heading), st(s.heading, True, 15)), Spacer(1, 4)]
        for t in s.paragraphs:
            flow += [Paragraph(esc(t), st(t)), Spacer(1, 4)]
        for b in s.bullets:
            flow.append(Paragraph(esc("• " + b) if not _rtl(b) else esc(b) + " •", st(b)))
        if s.table and s.table.headers:
            rows = [[Paragraph(esc(c), st(c, True, 11)) for c in s.table.headers]]
            for r in s.table.rows:
                rows.append([Paragraph(esc(r[i] if i < len(r) else ""), st(r[i] if i < len(r) else "", False, 11)) for i in range(len(s.table.headers))])
            if any(_rtl(c) for c in s.table.headers):  # right-to-left reading: first column sits on the right
                rows = [list(reversed(r)) for r in rows]
            tb = RTable(rows, repeatRows=1)
            tb.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#efe6d8")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            flow += [Spacer(1, 6), tb]
        flow.append(Spacer(1, 10))
    doc.build(flow)
    return out.getvalue()


BUILDERS = {"docx": build_docx, "xlsx": build_xlsx, "pptx": build_pptx, "pdf": build_pdf}
NAMES = {"docx": "Word", "xlsx": "Excel", "pptx": "PowerPoint", "pdf": "PDF"}


class DocMaker:
    def __init__(self, router, clock=time.time):
        self.router, self._clock = router, clock
        self._files: dict[int, tuple[str, bytes]] = {}
        self._sent: dict[int, deque] = defaultdict(deque)

    def take_file(self, chat_id: int):
        return self._files.pop(chat_id, None)

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        fmt = wanted_format(text)
        if fmt is None:
            return None
        q, now = self._sent[chat_id], self._clock()
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= PER_HOUR:
            return "جهزت كم ملف بآخر ساعة، جرب بعد شوي وبكمل معك."
        try:
            spec = await self.router.complete_structured([{"role": "system", "content": SYS}, {"role": "user", "content": f"طلب علي: {text}\nالصيغة المطلوبة: {NAMES[fmt]}"}], DocSpec, kind="deep")
            data = BUILDERS[fmt](spec)
        except Exception:
            return "حاولت أجهز الملف وما ضبط معي هلق. جرب تعيد الطلب أو قلي بتفصيل أكتر شو بدك فيه، وإذا بقي ما اشتغل برفعه للفريق."
        if not data or len(data) > MAX_FILE:
            return "الملف طلع كبير زيادة. بدك أقصّره؟"
        q.append(now)
        name = re.sub(r"[^A-Za-z0-9_-]", "", spec.filename)[:30] or "document"
        self._files[chat_id] = (f"{name}.{fmt}", data)
        secs = len(spec.sections)
        return f"جهزت لك ملف {NAMES[fmt]} بعنوان «{spec.title}» ({secs} أقسام). افتحه وقلي شو بدك أعدل. حطيت [ ... ] مكان أي معلومة خاصة فيك ما كنت أعرفها."


__all__ = ["DocMaker", "DocSpec", "wanted_format"]
