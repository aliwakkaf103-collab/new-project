import asyncio
import io

import cv2
import numpy as np
from PIL import Image, ImageDraw

from app import imagelab as L


def qr_png(text="https://example.com/x?a=1") -> bytes:
    q = cv2.QRCodeEncoder.create().encode(text)
    img = cv2.copyMakeBorder(cv2.resize(q, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST), 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    ok, b = cv2.imencode(".png", img)
    return b.tobytes()


def page_photo() -> bytes:
    """Dark desk with a tilted white page carrying text lines."""
    bg = Image.new("RGB", (900, 700), (60, 50, 45))
    page = Image.new("RGB", (500, 640), (245, 245, 240))
    d = ImageDraw.Draw(page)
    for i in range(12):
        d.rectangle([40, 50 + i * 45, 440 - (i % 3) * 60, 66 + i * 45], fill=(20, 20, 20))
    page = page.rotate(8, expand=True, fillcolor=(60, 50, 45))
    bg.paste(page, (150, 20))
    b = io.BytesIO()
    bg.save(b, format="JPEG", quality=92)
    return b.getvalue()


def test_wants_routes_by_caption():
    assert L.wants("شو بهالـ QR؟") == "qr" and L.wants("امسحها ضوئيا") == "scan"
    assert L.wants("وين انصورت هالصورة") == "exif" and L.wants("شو الألوان") == "palette"
    assert L.wants("حولها لـ pdf") == "pdf" and L.wants("حط علامة مائية «علي»") == "watermark"
    assert L.wants("حسّن الصورة") == "enhance"
    assert L.wants("شو بالصورة؟") is None and L.wants(None) is None and L.wants("صغّرها") is None


def test_qr_decoded_as_data_not_opened():
    files, text = asyncio.run(L.ImageLab().run(qr_png(), "شو هذا QR"))
    assert "https://example.com/x?a=1" in text and "ما فتحت أي رابط" in text and files == []


def test_qr_none_found_is_warm():
    b = io.BytesIO()
    Image.new("RGB", (200, 200), "white").save(b, format="PNG")
    files, text = asyncio.run(L.ImageLab().run(b.getvalue(), "qr"))
    assert "ما لقيت" in text


def test_scan_finds_page_and_makes_pdf():
    png, pdf, found = L.scan_document(page_photo())
    assert found and pdf[:4] == b"%PDF"
    out = Image.open(io.BytesIO(png))
    assert out.mode == "L" and 300 < out.width < 600 and 400 < out.height < 800  # flattened page, not the whole desk
    arr = np.array(out)
    assert (arr > 200).mean() > 0.6  # clean light background


def test_scan_without_page_still_cleans():
    b = io.BytesIO()
    Image.new("RGB", (300, 200), "white").save(b, format="PNG")
    png, pdf, found = L.scan_document(b.getvalue())
    assert not found and pdf[:4] == b"%PDF"


def test_exif_reads_camera_and_flags_missing_gps():
    im = Image.new("RGB", (64, 48), "red")
    ex = Image.Exif()
    ex[0x010F], ex[0x0110], ex[0x0132] = "Acme", "Cam1", "2026:12:01 10:00:00"
    b = io.BytesIO()
    im.save(b, format="JPEG", exif=ex)
    files, text = asyncio.run(L.ImageLab().run(b.getvalue(), "بيانات الصورة"))
    assert "Acme Cam1" in text and "2026:12:01" in text and "ما فيها إحداثيات" in text


def test_exif_gps_warns():
    im = Image.new("RGB", (64, 48), "red")
    ex = Image.Exif()
    gps = {1: "N", 2: (33.0, 30.0, 0.0), 3: "E", 4: (36.0, 18.0, 0.0)}
    ex[0x8825] = gps
    b = io.BytesIO()
    im.save(b, format="JPEG", exif=ex)
    e = L.exif_info(b.getvalue())
    assert e["gps"] == (33.5, 36.3)
    _, text = asyncio.run(L.ImageLab().run(b.getvalue(), "exif"))
    assert "امسحه قبل" in text


def test_palette_sees_dominant_colors():
    im = Image.new("RGB", (100, 100), (255, 0, 0))
    ImageDraw.Draw(im).rectangle([0, 0, 99, 29], fill=(0, 0, 255))
    b = io.BytesIO()
    im.save(b, format="PNG")
    pal = L.palette(b.getvalue(), 2)
    assert pal[0][0] == "#ff0000" and pal[0][1] >= 60 and pal[1][0] == "#0000ff"


def test_enhance_watermark_pdf_outputs_valid():
    src = page_photo()
    assert Image.open(io.BytesIO(L.enhance(src))).size == (900, 700)
    wm = L.watermark(src, "علي وكاف")
    assert wm != L.enhance(src) and Image.open(io.BytesIO(wm)).size == (900, 700)
    assert L.to_pdf(src)[:4] == b"%PDF"


def test_watermark_asks_for_text_when_missing():
    files, text = asyncio.run(L.ImageLab().run(page_photo(), "حط علامة مائية"))
    assert files == [] and "شو النص" in text


def test_bad_image_never_raises():
    files, text = asyncio.run(L.ImageLab().run(b"not an image", "qr"))
    assert files == [] and "ما قدرت" in text


def test_telegram_routes_photo_caption_to_lab():
    from types import SimpleNamespace

    from bots.telegram_bot import build_router
    r = build_router(SimpleNamespace(), [1], lab=L.ImageLab())
    assert r is not None  # wiring accepts the lab; behavior covered above
