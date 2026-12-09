"""Images (tree 13.2.2 / 13.2.3).

Generation: Pollinations (free, no key, FLUX). The Arabic request is first turned into a short English image prompt by
the router (image models follow English far better). Gemini image models were tested: free quota is 0, so not used.
The free tier stamps a small watermark: said once in the reply. Edits are local Pillow operations, no model, no upload:
grayscale, rotate, resize, square crop, compress, convert format.
"""
from __future__ import annotations

import asyncio
import io
import logging
import random
import re
from urllib.parse import quote

import httpx

log = logging.getLogger("images")
GEN_RE = re.compile(r"(ارسم|ارسملي|ولّ?د\w*\s*(لي)?\s*صورة|صمّ?م\w*\s*(لي)?\s*صورة|اعمل\w*\s*(لي)?\s*صورة|"
                    r"انشئ\w*\s*(لي)?\s*صورة|بدي\s*صورة\s*(ل|عن)|generate\s+an?\s+image|draw\s+me|create\s+an?\s+image)", re.I)
EDIT_RE = re.compile(r"(أبيض\s*وأسود|ابيض\s*واسود|رمادي|دوّ?ر|لف\s|قلب|صغّ?ر|كبّ?ر|قصّ?|قص\s|ربّع|مربع|"
                     r"ضغط|اضغط|خفف\s*حجم|حوّ?ل\s*(ل|إلى|الى)\s*(png|jpg|jpeg|webp)|resize|crop|rotate|compress|grayscale)", re.I)
FIND_PROMPT = ("اكتب كلمات بحث إنجليزية قصيرة (2 إلى 4 كلمات) لإيجاد صورة حقيقية لهذا الموضوع على ويكيميديا كومنز. ردّ بالكلمات فقط. الموضوع: ")
PROMISE_IMG = re.compile(r"(?:جاري|عم|رح|راح|سـ?)\s*(?:أ|ا)?(?:توليد|ولّ?د|ارسم|أرسم|رسم|اعمل|أعمل|جهّ?ز|أجهّ?ز)\s*(?:لك|ليك|لي)?\s*(?:ال)?صور[ةه]")
SKIP_TITLE = re.compile(r"logo|icon|map\b|diagram|flag|\.svg|symbol|coat of arms|banner|poster|chart|stub", re.I)
UA = {"User-Agent": "KoronaBot/1.0 (personal assistant; https://github.com/aliwakkaf103-collab/new-project)"}
PROMPT = ("حوّل طلب علي لوصف صورة قصير بالإنجليزية (جملة واحدة، 25 كلمة كحد أقصى، مفصّل بصريا: الموضوع والإضاءة والأسلوب). "
          "ردّ بالوصف فقط. إذا الطلب فيه نص مكتوب بالعربية داخل الصورة تجاهله لأن النموذج ما بيرسم عربي صح.")


def parse_edit(caption: str) -> dict:
    c = caption.lower()
    ops: dict = {}
    if re.search(r"(أبيض\s*وأسود|ابيض\s*واسود|رمادي|grayscale)", c):
        ops["gray"] = True
    if re.search(r"(مربع|ربّ?ع|square)", c):
        ops["square"] = True
    m = re.search(r"(?:دوّ?ر|لف|rotate)\w*\s*(\d{2,3})?", c)
    if m:
        ops["rotate"] = int(m.group(1)) if m.group(1) and int(m.group(1)) in (90, 180, 270) else 90
    if re.search(r"(قلب\s*(الصورة)?\s*(أفقي|افقي|مرآة)|flip)", c):
        ops["flip"] = True
    m = re.search(r"(?:صغّ?ر|كبّ?ر|resize)\w*.*?(\d{2,4})\s*(%|بالمية|بالمئة|px|بكسل)?", c)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        ops["scale_pct" if unit in ("%", "بالمية", "بالمئة") else "max_side"] = n
    elif re.search(r"(صغّ?ر|resize)", c):
        ops["scale_pct"] = 50
    if re.search(r"(ضغط|اضغط|خفف\s*حجم|compress)", c):
        ops["compress"] = True
    m = re.search(r"(?:ل|إلى|الى|to)\s*(png|jpg|jpeg|webp)", c)
    if m:
        ops["format"] = {"jpg": "JPEG", "jpeg": "JPEG"}.get(m.group(1), m.group(1).upper())
    return ops


def apply_edit(data: bytes, ops: dict) -> tuple[bytes, str, str]:
    """-> (bytes, filename, description). Pure Pillow."""
    from PIL import Image, ImageOps
    src = Image.open(io.BytesIO(data))
    orig_fmt = src.format or "PNG"  # resize/rotate drop .format, so remember it
    im = ImageOps.exif_transpose(src)
    done = []
    if ops.get("square"):
        im = ImageOps.fit(im, (min(im.size), min(im.size)))
        done.append("قصّيتها مربعة")
    if ops.get("rotate"):
        im = im.rotate(-ops["rotate"], expand=True)
        done.append(f"دوّرتها {ops['rotate']}°")
    if ops.get("flip"):
        im = ImageOps.mirror(im)
        done.append("قلبتها أفقيا")
    if ops.get("scale_pct"):
        f = max(1, min(ops["scale_pct"], 400)) / 100
        im = im.resize((max(1, int(im.width * f)), max(1, int(im.height * f))), Image.LANCZOS)
        done.append(f"غيّرت الحجم لـ {ops['scale_pct']}%")
    elif ops.get("max_side"):
        s = max(16, min(ops["max_side"], 8000)) / max(im.size)
        im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
        done.append(f"غيّرت أطول ضلع لـ {ops['max_side']} بكسل")
    if ops.get("gray"):
        im = ImageOps.grayscale(im)
        done.append("حوّلتها أبيض وأسود")
    fmt = ops.get("format") or ("JPEG" if ops.get("compress") else orig_fmt)
    if fmt == "JPEG" and im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGB")
    buf = io.BytesIO()
    kw = {"quality": 60, "optimize": True} if ops.get("compress") and fmt in ("JPEG", "WEBP") else {}
    im.save(buf, format=fmt, **kw)
    if ops.get("compress"):
        done.append(f"ضغطتها ({len(data) // 1024} ك.ب ← {len(buf.getvalue()) // 1024} ك.ب)")
    ext = {"JPEG": "jpg"}.get(fmt, fmt.lower())
    return buf.getvalue(), f"edited.{ext}", "، ".join(done) or "ما في تعديل مطلوب واضح"


def shrink(data: bytes, side: int = 640, quality: int = 65) -> bytes:
    """Data-saver: a smaller JPEG for slow connections. Returns the input when it cannot be read."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data)).convert("RGB")
        im.thumbnail((side, side))
        b = io.BytesIO()
        im.save(b, format="JPEG", quality=quality, optimize=True)
        return b.getvalue() if len(b.getvalue()) < len(data) else data
    except Exception:
        return data


class Images:
    def __init__(self, router, client: httpx.AsyncClient | None = None):
        self.router, self.client = router, client

    def intent(self, text: str) -> str | None:
        """"find" (a real picture from the web), "generate" (AI picture) or None. Never needs a magic phrase (review P1/P2)."""
        from app.imgintent import classify
        c = classify(text)
        if c:
            return c[0]
        return "generate" if GEN_RE.search(text) else None

    def wants_generation(self, text: str) -> bool:
        return self.intent(text) == "generate"

    def wants_find(self, text: str) -> bool:
        return self.intent(text) == "find"

    async def find(self, text: str) -> tuple[bytes | None, str]:
        """Real picture from Wikimedia Commons (free, no key, licensed). -> (bytes or None, caption or an honest line)."""
        from app.imgintent import classify
        c = classify(text)
        subject = c[1] if c else text
        try:
            res = await self.router.complete([{"role": "user", "content": FIND_PROMPT + subject}], kind="fast")
            query = re.sub(r"[^\w\s-]", " ", res.text).strip()[:80] or subject
        except Exception:
            query = subject
        none = ("ما لقيت صورة حقيقية مناسبة لـ«" + subject + "» ببحث الصور المجاني. بدك أرسملك ياها بالذكاء الاصطناعي؟ قلّي «ارسم " + subject + "».")
        c_ = self.client or httpx.AsyncClient(timeout=30, follow_redirects=True, headers=UA)
        try:
            params = {"action": "query", "generator": "search", "gsrsearch": query + " filetype:bitmap", "gsrnamespace": "6", "gsrlimit": "10",
                      "prop": "imageinfo", "iiprop": "url|mime|extmetadata", "iiurlwidth": "1024", "format": "json"}
            r = await c_.get("https://commons.wikimedia.org/w/api.php", params=params, headers=UA)
            pages = sorted(((r.json().get("query") or {}).get("pages") or {}).values(), key=lambda p: p.get("index", 99))
            for p in pages:
                info = (p.get("imageinfo") or [{}])[0]
                title = p.get("title", "")
                if info.get("mime") not in ("image/jpeg", "image/png", "image/webp") or SKIP_TITLE.search(title) or not info.get("thumburl"):
                    continue
                img = await c_.get(info["thumburl"], headers=UA)
                if img.status_code == 200 and img.headers.get("content-type", "").startswith("image/") and len(img.content) > 5000:
                    meta = info.get("extmetadata") or {}
                    lic = re.sub(r"<[^>]+>", "", (meta.get("LicenseShortName") or {}).get("value", "")).strip()
                    cap = "هاي صورة حقيقية من ويكيميديا كومنز."
                    if lic:
                        cap += f"\nالترخيص: {lic}"
                    return img.content, cap + f"\nالمصدر: {info.get('descriptionurl', '')}"
            return None, none
        except Exception as e:
            log.warning("image find failed: %s", type(e).__name__)
            return None, "بحث الصور ما ردّ هلق (مشكلة اتصال). جرب بعد شوي، أو قلّي «ارسم " + subject + "» وبرسملك ياها."
        finally:
            if self.client is None:
                await c_.aclose()

    @staticmethod
    def wants_promise(answer: str) -> bool:
        return bool(PROMISE_IMG.search(answer))

    def wants_edit(self, caption: str | None) -> bool:
        return bool(caption and EDIT_RE.search(caption))

    async def generate(self, text: str) -> tuple[bytes | None, str]:
        """-> (image bytes or None, text for the caption/answer)."""
        try:
            res = await self.router.complete([{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
                                             kind="fast")
            prompt = res.text.strip().strip('"')[:400]
        except Exception:
            prompt = re.sub(GEN_RE, "", text).strip()[:300] or text[:300]
        url = f"https://image.pollinations.ai/prompt/{quote(prompt)}?width=1024&height=1024&nologo=true&model=flux&seed={random.randint(1, 10**6)}"
        c = self.client or httpx.AsyncClient(timeout=60, follow_redirects=True)
        try:
            for i in range(2):
                try:
                    r = await c.get(url)
                    if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and len(r.content) > 5000:
                        return r.content, "هاي الصورة. (المولّد المجاني بيحط علامة صغيرة بالزاوية.)"
                    wait = 2.0
                    if r.status_code == 402:  # free tier: 1 image per 45 s per IP, the reply says how long to wait
                        m = re.search(r"[Rr]etry after (\d+)s", r.text)
                        wait = min(float(m.group(1)) + 1, 50) if m else 46.0
                except Exception as e:
                    wait = 2.0
                    log.warning("image gen failed: %s", type(e).__name__)
                await asyncio.sleep(wait)
        finally:
            if self.client is None:
                await c.aclose()
        return None, "المولّد ما ردّ هلق، جرب بعد شوي وبرسملك ياها."

    async def edit(self, data: bytes, caption: str) -> tuple[bytes | None, str, str]:
        try:
            out, name, desc = await asyncio.to_thread(apply_edit, data, parse_edit(caption))
            return out, name, desc
        except Exception as e:
            log.warning("edit failed: %s", type(e).__name__)
            return None, "", "ما قدرت أعدّل هالملف، تأكد إنه صورة سليمة."
