"""Architecture diagram of the bot -> docs/ARCHITECTURE.pdf (Ali 5:15: visual model, accurate to detail).

Drawn with reportlab (already a dependency) + arabic-reshaper/bidi and the bundled DejaVu fonts.
Run: python scripts/build_architecture.py"""
from __future__ import annotations

import re
from pathlib import Path

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).parent.parent
FONTS = ROOT / "app" / "assets" / "fonts"
# version comes from the app, never typed here (main 5:23: title showed 3.65 in a 3.66 file)
VERSION = re.search(r'APP_VERSION = "([^"]+)"', (ROOT / "app" / "main.py").read_text()).group(1)
pdfmetrics.registerFont(TTFont("dv", str(FONTS / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("dvb", str(FONTS / "DejaVuSans-Bold.ttf")))

PAGE_W, PAGE_H = landscape(A4)
OUT = ROOT / "docs" / "ARCHITECTURE.pdf"

CREAM = (0.98, 0.96, 0.90)
BROWN = (0.35, 0.22, 0.12)
ACCENT = (0.55, 0.36, 0.18)
LIGHT = (0.93, 0.87, 0.77)
GREEN = (0.88, 0.93, 0.85)
BLUE = (0.86, 0.90, 0.95)


def ar(t: str) -> str:
    return get_display(arabic_reshaper.reshape(t))


def rtext(c, x_right, y, t, font="dv", size=8, color=BROWN):
    c.setFont(font, size)
    c.setFillColorRGB(*color)
    c.drawRightString(x_right, y, ar(t))


def ctext(c, x, y, t, font="dvb", size=9, color=BROWN):
    c.setFont(font, size)
    c.setFillColorRGB(*color)
    c.drawCentredString(x, y, ar(t))


def box(c, x, y, w, h, title, lines, fill=CREAM, size=7.4):
    c.setFillColorRGB(*fill)
    c.setStrokeColorRGB(*ACCENT)
    c.setLineWidth(1.1)
    c.roundRect(x, y, w, h, 5, stroke=1, fill=1)
    ctext(c, x + w / 2, y + h - 12, title, size=9)
    for i, ln in enumerate(lines):
        rtext(c, x + w - 6, y + h - 25 - i * 10.5, ln, size=size)


def arrow(c, x1, y1, x2, y2, dashed=False):
    c.setStrokeColorRGB(*BROWN)
    c.setLineWidth(1)
    c.setDash(3, 2) if dashed else c.setDash()
    c.line(x1, y1, x2, y2)
    c.setDash()
    import math
    ang = math.atan2(y2 - y1, x2 - x1)
    for a in (ang + 2.6, ang - 2.6):
        c.line(x2, y2, x2 + 6 * math.cos(a), y2 + 6 * math.sin(a))


def main() -> None:
    c = canvas.Canvas(str(OUT), pagesize=landscape(A4))
    c.setTitle(ar("بنية المساعد الشخصي — النموذج المرئي"))
    ctext(c, PAGE_W / 2, PAGE_H - 22, f"بنية المساعد الشخصي — النموذج المرئي (الإصدار {VERSION})", size=13)
    rtext(c, PAGE_W - 15, PAGE_H - 22, "المصدر: الكود الفعلي، لا رسم تخيلي", size=7, color=ACCENT)

    # المستخدم والمداخل
    box(c, 365, 505, 110, 42, "علي", ["تيليغرام + الموقع"], fill=LIGHT)
    box(c, 45, 415, 175, 52, "البوت الأساسي", ["@Korona404bot", "webhook: /telegram/webhook", "نص وصوت وملفات"], fill=BLUE)
    box(c, 245, 415, 150, 52, "بوت المشروع", ["webhook: /telegram/project-webhook", "للمالك فقط، حديث مشروع"], fill=BLUE)
    box(c, 420, 415, 150, 52, "الموقع", ["/chat إعدادات حسابي", "مستخدمون (للمالك) حالة"], fill=BLUE)
    box(c, 595, 415, 200, 52, "الفحص الذاتي", ["POST /admin/selftest", "مهمة خلفية بصلاحيات المالك", "عبارات حقيقية على السلاسل الحية", "تنظيف شامل قبل وبعد"], fill=GREEN)

    # سلاسل المعالجة
    box(c, 30, 255, 390, 118, "سلسلة البوت الأساسي (بالترتيب الحقيقي)", [
        "1 قائمة المسموحين + توجيه أسئلة المشروع لبوت المشروع",
        "2 مهارات مسبقة: خزنة، ربط حسابات (تقويم/إيميل/درايف)،",
        "   مستندات، فريق، وكلاء، ملاحظات، تركيز، مصادر، مكتبات…",
        "3 التذكيرات (تحليل نموذج + كشف عاري حتمي)",
        "4 المهارات ثم المساعد (محادثة كاملة)",
        "ردود صوتية حسب التفضيل، العناصر الدقيقة نص فقط",
    ], fill=CREAM)
    box(c, 445, 285, 165, 88, "رفيق المشروع", [
        "يجيب من الشجرة والتقدم فقط",
        "تحويلات حتمية: ما ليس من عمله",
        "   يُدل على البوت الأساسي بسطر",
        "تسجيل قرارات وملاحظات",
    ], fill=CREAM)
    box(c, 630, 270, 175, 103, "المشغّل (operator)", [
        "يسجل أخطاء الخدمة ببصمة بلا أسرار",
        "يشخّص بنموذج ويقترح إصلاحا",
        "«اعتمد الإصلاح» → دمج squash",
        "مراقبة 5 دقائق بعد الإقلاع",
        "تراجع تلقائي لآخر نسخة سليمة",
    ], fill=GREEN)

    # النواة
    box(c, 30, 130, 390, 100, "المساعد + موجّه النماذج", [
        "سجل قصير + ملخص ذاتي لكل محادثة",
        "استرجاع ذاكرة قبل الجواب، كتابة خلفية بعده",
        "بحث ويب مع مصادر عند الحاجة، كاش للإجابات",
        "موجّه: مزودون مجانيون، إعادة بتقطع عشوائي،",
        "تبريد وتحول للبديل، تنبيه فقط عند فشل الكل",
    ], fill=LIGHT)

    # المخازن والخدمات
    box(c, 30, 25, 175, 80, "مخازن محلية (SQLite بترحيلات)", [
        "تذكيرات، ملاحظات مشروع",
        "أخطاء/حالة/PRs المشغّل",
        "تفضيلات JSON لكل chat id",
    ], fill=CREAM)
    box(c, 220, 25, 200, 80, "الذاكرة طويلة الأمد", [
        "mem0 + Qdrant (محلي) لكل chat id",
        "تفضيلات صريحة تُخزن حرفيا + تحقق",
        "سجل حرفي D1 + متجهات Vectorize",
        "   (Cloudflare، دائمة عند توفر المفاتيح)",
    ], fill=CREAM)
    box(c, 435, 25, 175, 80, "الاتصالات الخارجية", [
        "جوجل OAuth: تقويم/إيميل/درايف",
        "   قراءة بس، رموز مشفرة Fernet",
        "بحث ويب + Resend للتصعيد",
    ], fill=CREAM)
    box(c, 625, 25, 180, 80, "النشر", [
        "GitHub (رفع ويب) → Railway",
        "Docker: Python 3.12، نسخ requirements",
        "   + app/ + bots/ + الأصول",
        "تنبيهات المشغّل لبوت المشروع",
    ], fill=GREEN)

    # الأسهم
    arrow(c, 400, 505, 130, 467)            # علي -> البوت الأساسي
    arrow(c, 430, 505, 320, 467)            # علي -> بوت المشروع
    arrow(c, 460, 505, 490, 467)            # علي -> الموقع
    arrow(c, 132, 415, 132, 373)            # webhook -> السلسلة
    arrow(c, 320, 415, 320, 373)            # بوت المشروع -> رفيق المشروع
    arrow(c, 495, 415, 330, 373)            # الموقع -> السلسلة (الدردشة تستخدم النواة نفسها)
    arrow(c, 225, 300, 225, 230)            # السلسلة -> المساعد
    arrow(c, 610, 330, 630, 325)            # رفيق المشروع -> المشغّل
    arrow(c, 717, 270, 717, 105)            # المشغّل -> النشر
    arrow(c, 120, 130, 120, 105)            # المساعد -> SQLite
    arrow(c, 225, 130, 300, 105)            # المساعد -> الذاكرة
    arrow(c, 340, 130, 500, 105)            # المساعد -> الاتصالات
    arrow(c, 620, 415, 200, 373, dashed=True)   # الفحص الذاتي -> السلسلة
    arrow(c, 640, 415, 560, 373, dashed=True)   # الفحص الذاتي -> رفيق المشروع
    c.setDash()
    rtext(c, PAGE_W - 15, 10, "قاعدة ثابتة: أي قدرة ناقصة تُقال بصراحة مع أين تُنجز؛ لا أسرار بالملفات ولا بالرسائل.", size=7, color=ACCENT)
    c.showPage()
    c.save()
    print("wrote", OUT)


if __name__ == "__main__":
    main()
