"""Image lab (catalog batch 4, real activation): what the bot does with a photo Ali sends, using OpenCV (headless) and Pillow,
no model download and no network, so it runs on the Railway free tier.

  qr        read QR codes and barcodes (OpenCV QRCodeDetector + barcode.BarcodeDetector)
  scan      document scan: find the page, flatten its perspective, clean the background; sends PNG and a PDF
  exif      camera, date, size and whether the photo carries GPS (the coordinates are shown only to the sender)
  palette   dominant colors with hex codes
  enhance   auto contrast, light sharpen, small color lift
  watermark text watermark from a quoted phrase (Arabic is shaped, DejaVu font)
  pdf       image to PDF

Decoded QR text is DATA: it is shown, never followed, and links are not opened."""
from __future__ import annotations

import asyncio
import io
import logging
import re
from pathlib import Path

log = logging.getLogger("imagelab")
FONT = Path(__file__).resolve().parent / "assets" / "fonts" / "DejaVuSans.ttf"
MAX_PIXELS = 40_000_000

RULES = (
    ("qr", re.compile(r"(qr|كيو\s*ار|كيو\s*آر|باركود|barcode|رمز\s*الاستجابة)", re.I)),
    ("exif", re.compile(r"(exif|بيانات\s*(هالصورة|الصورة|الكاميرا)|معلومات\s*(هالصورة|الصورة)|وين\s*انصور|متى\s*انصور|مين\s*صور)", re.I)),
    ("palette", re.compile(r"(الألوان|الالوان|ألوان\s*(هالصورة|الصورة)|palette|لوحة\s*ألوان|لوحة\s*الوان)", re.I)),
    ("scan", re.compile(r"(امسح\w*\s*ضوئي|مسح\s*ضوئي|سكان|scan\b|نظّ?ف\s*(الوثيقة|الورقة|المستند)|صوّ?ر\s*كأنها\s*ممسوحة)", re.I)),
    ("pdf", re.compile(r"((حوّ?ل|اعمل|بدي)\w*\s*(ها|ه|الصورة)?\s*(ل|إلى|الى|لـ)?\s*pdf|to\s+pdf)", re.I)),
    ("watermark", re.compile(r"(علامة\s*مائية|watermark|ختم\s*(اسم|نص)|حط\s*(اسمي|اسم))", re.I)),
    ("enhance", re.compile(r"(حسّ?ن\s*(الصورة|جودة|هالصورة)|تحسين\s*الصورة|وضّ?ح\s*(الصورة|هالصورة)|enhance|أنعش\s*الصورة)", re.I)),
)
QUOTED = re.compile(r"[«\"“']([^»\"”']{1,60})[»\"”']")


def wants(caption: str | None) -> str | None:
    c = caption or ""
    for name, rx in RULES:
        if rx.search(c):
            return name
    return None


def _load(data: bytes):
    from PIL import Image, ImageOps
    im = Image.open(io.BytesIO(data))
    if im.width * im.height > MAX_PIXELS:
        raise ValueError("image too large")
    return ImageOps.exif_transpose(im).convert("RGB")


def _png(im) -> bytes:
    b = io.BytesIO()
    im.save(b, format="PNG")
    return b.getvalue()


def _cv(im):
    import numpy as np
    return np.array(im)[:, :, ::-1].copy()  # RGB -> BGR


def read_codes(data: bytes) -> list[tuple[str, str]]:
    """[(kind, text)] for every QR code or barcode found. Tries the image as is, then enlarged and thresholded."""
    import cv2
    img = _cv(_load(data))
    out: list[tuple[str, str]] = []
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    variants = [img, cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
                cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10)]
    qd = cv2.QRCodeDetector()
    for v in variants:
        try:
            ok, texts, _pts, _ = qd.detectAndDecodeMulti(v)
        except Exception:
            ok, texts = False, []
        if ok:
            out += [("QR", t) for t in texts if t]
        if out:
            break
    try:
        bd = cv2.barcode.BarcodeDetector()
        for v in variants[:2]:
            res = bd.detectAndDecodeWithType(v)
            ok, infos, types = res[0], res[1], res[2]
            if ok:
                out += [(ty or "barcode", t) for t, ty in zip(infos, types) if t]
                break
    except Exception:
        pass
    seen, uniq = set(), []
    for k, t in out:
        if t not in seen:
            seen.add(t)
            uniq.append((k, t))
    return uniq


def _order(pts):
    import numpy as np
    s, d = pts.sum(axis=1), np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], dtype="float32")


def _find_page(small):
    """4 corners of the biggest bright region (the paper), or None. Hull + polygon fit, falling back to the min-area rectangle."""
    import cv2
    import numpy as np
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (7, 7), 0)
    mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))  # text lines inside the page must not split it
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    c = max(cnts, key=cv2.contourArea)
    area_frac = cv2.contourArea(c) / float(small.shape[0] * small.shape[1])
    if not 0.2 < area_frac < 0.97:  # nothing page-like, or the picture is already just the page
        return None
    hull = cv2.convexHull(c)
    for eps in (0.02, 0.03, 0.05):
        ap = cv2.approxPolyDP(hull, eps * cv2.arcLength(hull, True), True)
        if len(ap) == 4:
            return ap.reshape(4, 2).astype("float32")
    return cv2.boxPoints(cv2.minAreaRect(hull)).astype("float32")


def scan_document(data: bytes) -> tuple[bytes, bytes, bool]:
    """-> (png, pdf, found_page). Finds the biggest 4-corner shape (the page), flattens it, then evens the lighting."""
    import cv2
    import numpy as np
    from PIL import Image
    im = _load(data)
    img = _cv(im)
    h, w = img.shape[:2]
    scale = 800 / max(h, w) if max(h, w) > 800 else 1.0
    small = cv2.resize(img, None, fx=scale, fy=scale) if scale != 1.0 else img
    page = _find_page(small)
    if page is not None:
        page = page / scale
    found = page is not None
    if found:
        r = _order(page)
        tw = int(max(np.linalg.norm(r[0] - r[1]), np.linalg.norm(r[3] - r[2])))
        th = int(max(np.linalg.norm(r[0] - r[3]), np.linalg.norm(r[1] - r[2])))
        m = cv2.getPerspectiveTransform(r, np.array([[0, 0], [tw - 1, 0], [tw - 1, th - 1], [0, th - 1]], dtype="float32"))
        img = cv2.warpPerspective(img, m, (tw, th))
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bg = cv2.medianBlur(cv2.dilate(gray, np.ones((7, 7), np.uint8)), 21)  # estimated paper background
    flat = cv2.normalize(255 - cv2.absdiff(gray, bg), None, 0, 255, cv2.NORM_MINMAX)
    clean = cv2.threshold(flat, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    pil = Image.fromarray(clean)
    buf = io.BytesIO()
    pil.convert("RGB").save(buf, format="PDF", resolution=150.0)
    return _png(pil.convert("L")), buf.getvalue(), found


def exif_info(data: bytes) -> dict:
    from PIL import ExifTags, Image
    im = Image.open(io.BytesIO(data))
    ex = im.getexif()
    tags = {ExifTags.TAGS.get(k, k): v for k, v in ex.items()}
    try:
        tags.update({ExifTags.TAGS.get(k, k): v for k, v in ex.get_ifd(0x8769).items()})
    except Exception:
        pass
    gps = None
    try:
        g = ex.get_ifd(0x8825)
        if g and 2 in g and 4 in g:
            def deg(v, ref):
                d = float(v[0]) + float(v[1]) / 60 + float(v[2]) / 3600
                return -d if ref in ("S", "W") else d
            gps = (round(deg(g[2], g.get(1, "N")), 5), round(deg(g[4], g.get(3, "E")), 5))
    except Exception:
        gps = None
    return {"size": im.size, "format": im.format, "make": str(tags.get("Make", "")).strip(), "model": str(tags.get("Model", "")).strip(),
            "date": str(tags.get("DateTimeOriginal") or tags.get("DateTime") or "").strip(), "software": str(tags.get("Software", "")).strip(), "gps": gps}


def palette(data: bytes, n: int = 5) -> list[tuple[str, int]]:
    im = _load(data)
    im.thumbnail((200, 200))
    q = im.quantize(colors=n, method=2)
    pal = q.getpalette()[:n * 3]
    counts = sorted(q.getcolors(), reverse=True)
    total = sum(c for c, _ in counts)
    return [("#%02x%02x%02x" % tuple(pal[i * 3:i * 3 + 3]), round(100 * c / total)) for c, i in counts]


def enhance(data: bytes) -> bytes:
    from PIL import ImageEnhance, ImageFilter, ImageOps
    im = ImageOps.autocontrast(_load(data), cutoff=1)
    im = ImageEnhance.Color(im).enhance(1.12)
    im = im.filter(ImageFilter.UnsharpMask(radius=1.6, percent=70, threshold=3))
    return _png(im)


def watermark(data: bytes, text: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    im = _load(data).convert("RGBA")
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        text = get_display(arabic_reshaper.reshape(text)) if re.search(r"[\u0600-\u06FF]", text) else text
    except Exception:
        pass
    size = max(16, im.width // 18)
    font = ImageFont.truetype(str(FONT), size)
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    box = d.textbbox((0, 0), text, font=font)
    x, y = im.width - (box[2] - box[0]) - size // 2, im.height - (box[3] - box[1]) - size
    d.text((x + 2, y + 2), text, font=font, fill=(0, 0, 0, 120))
    d.text((x, y), text, font=font, fill=(255, 255, 255, 190))
    return _png(Image.alpha_composite(im, layer).convert("RGB"))


def to_pdf(data: bytes) -> bytes:
    b = io.BytesIO()
    _load(data).save(b, format="PDF", resolution=150.0)
    return b.getvalue()


class ImageLab:
    wants = staticmethod(wants)

    async def run(self, data: bytes, caption: str) -> tuple[list[tuple[bytes, str]], str]:
        """-> (files to send, text). Never raises; a failure is a warm retry text."""
        op = wants(caption)
        try:
            return await asyncio.to_thread(self._run, op, data, caption or "")
        except Exception as e:
            log.warning("imagelab %s failed: %s", op, type(e).__name__)
            return [], "ما قدرت أشتغل على هالصورة، تأكد إنها صورة سليمة وابعتها كملف (بدون ضغط) إذا كانت صغيرة الحجم، وبعيدها."

    def _run(self, op, data, caption):
        if op == "qr":
            codes = read_codes(data)
            if not codes:
                return [], "ما لقيت QR ولا باركود واضح. جرب صورة أقرب وبإضاءة أحسن، وبحاول ثاني."
            lines = [f"{k}: {t}" for k, t in codes]
            return [], "قريت هيك (نص من الصورة، ما فتحت أي رابط):\n" + "\n".join(lines)
        if op == "exif":
            e = exif_info(data)
            cam = " ".join(x for x in (e["make"], e["model"]) if x) or "غير مسجلة"
            lines = [f"الأبعاد: {e['size'][0]}×{e['size'][1]} ({e['format']})", f"الكاميرا: {cam}", f"التاريخ: {e['date'] or 'غير مسجل'}"]
            if e["software"]:
                lines.append(f"البرنامج: {e['software']}")
            lines.append(f"الموقع: {e['gps'][0]}, {e['gps'][1]}" if e["gps"] else "الموقع: الصورة ما فيها إحداثيات (وهيك أأمن للنشر).")
            if e["gps"]:
                lines.append("انتبه: الصورة فيها موقعك، امسحه قبل ما تنشرها علنا.")
            return [], "\n".join(lines)
        if op == "palette":
            return [], "الألوان الغالبة:\n" + "\n".join(f"{h} ({p}%)" for h, p in palette(data))
        if op == "scan":
            png, pdf, found = scan_document(data)
            note = "قصّيت الورقة وعدّلت زاويتها ونظّفت الخلفية." if found else "ما لقيت حواف الورقة بوضوح فنظّفت الصورة كلها بدون قص."
            return [(png, "scan.png"), (pdf, "scan.pdf")], note + " هاي نسخة PNG ونسخة PDF."
        if op == "enhance":
            return [(enhance(data), "enhanced.png")], "حسّنت التباين والحدّة واللون شوي."
        if op == "watermark":
            m = QUOTED.search(caption)
            if not m:
                return [], "شو النص اللي بدك ياه علامة مائية؟ اكتبه بين علامتي تنصيص مع الصورة، مثل «اسمي»."
            return [(watermark(data, m.group(1)), "watermarked.png")], f"حطيت «{m.group(1)}» علامة مائية بالزاوية."
        if op == "pdf":
            return [(to_pdf(data), "image.pdf")], "حوّلتها PDF."
        return [], ""
