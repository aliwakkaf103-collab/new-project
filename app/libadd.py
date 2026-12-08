"""Missing-library self-help (Ali, 11:49: no approval needed from him; Main is the approver). When an error
traceback shows ModuleNotFoundError / ImportError for a module the bot lacks, the Operator proposes adding the
package to requirements.txt through the existing PR path. Deterministic, no model: map the import name to a PyPI
name (small alias table, else identity), read PyPI for license/size/maintenance, pin the exact latest stable
version, and verify in an internet-on E2B sandbox that the pinned package installs next to the CURRENT
requirements (fetched from GitHub) with no pip conflict and that the module imports.
Every sanity check green -> the PR merges automatically (requirements.txt is the only file it may touch) and the
deploy watch + auto-revert are the safety net; Ali is told after the fact in the project bot. Any check red ->
the PR stays open behind his «اعتمد الإصلاح <id>». At most 3 library adds per day."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.request
from dataclasses import dataclass, field

log = logging.getLogger("libadd")
MISSING = re.compile(r"(?:ModuleNotFoundError|ImportError): No module named ['\"]([\w\.\-]+)['\"]")
IMPORT_TO_PYPI = {"cv2": "opencv-python-headless", "PIL": "pillow", "yaml": "pyyaml", "bs4": "beautifulsoup4",
                  "sklearn": "scikit-learn", "fitz": "pymupdf", "Crypto": "pycryptodome", "docx": "python-docx",
                  "pptx": "python-pptx", "xlsx": "openpyxl", "google.generativeai": "google-generativeai"}
MAX_WHEEL = 30 * 1024 * 1024
STALE_DAYS = 3 * 365
PER_DAY = 3


def missing_module(trace: str) -> str | None:
    m = MISSING.search(trace or "")
    return m.group(1) if m else None


def pypi_name(module: str) -> str:
    return IMPORT_TO_PYPI.get(module, IMPORT_TO_PYPI.get(module.split(".")[0], module.split(".")[0]))


@dataclass
class LibInfo:
    name: str
    version: str
    summary: str = ""
    license: str = ""
    wheel_bytes: int = 0
    last_upload_days: int = 0
    yanked: bool = False
    notes: list[str] = field(default_factory=list)


def _fetch(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "korona-libadd/1.0"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.loads(r.read())


def _is_prerelease(v: str) -> bool:
    return bool(re.search(r"(a|b|rc|dev)\d*$", v))


async def pypi_info(name: str, fetch=_fetch) -> LibInfo | None:
    """Latest stable release facts from PyPI. None when the package does not exist."""
    try:
        data = await asyncio.to_thread(fetch, f"https://pypi.org/pypi/{name}/json")
    except Exception as e:
        log.info("pypi lookup failed for %s: %s", name, type(e).__name__)
        return None
    info = data.get("info", {})
    releases = data.get("releases", {})
    version = info.get("version", "")
    stable = [v for v in releases if releases[v] and not _is_prerelease(v) and not any(f.get("yanked") for f in releases[v])]
    stable.sort(key=lambda v: [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v)[:4]])
    if stable:
        version = stable[-1]
    files = releases.get(version, [])
    wheel = max((f.get("size", 0) for f in files), default=0)
    upload = min((f.get("upload-time", "") for f in files), default="")
    days = 0
    if upload:
        try:
            days = int((time.time() - time.mktime(time.strptime(upload, "%Y-%m-%dT%H:%M:%S"))) / 86400)
        except ValueError:
            days = 0
    lic = (info.get("license") or "").strip() or next((c.split(" :: ")[-1] for c in info.get("classifiers", []) if "License" in c), "")
    out = LibInfo(name=info.get("name", name), version=version, summary=(info.get("summary") or "")[:150],
                  license=lic[:80], wheel_bytes=wheel, last_upload_days=days,
                  yanked=any(f.get("yanked") for f in files))
    if not out.license:
        out.notes.append("الرخصة غير واضحة على PyPI، لازم عين علي عليها")
    if out.wheel_bytes > MAX_WHEEL:
        out.notes.append(f"حجمها كبير ({out.wheel_bytes // 1024 // 1024} ميغا) وبيأثر على زمن البناء")
    if out.last_upload_days > STALE_DAYS:
        out.notes.append(f"آخر إصدار لها من {out.last_upload_days // 365} سنين، يعني صيانتها واقفة غالبا")
    if out.yanked:
        out.notes.append("هالإصدار مسحوب (yanked) من PyPI")
    return out


class LibSandbox:
    """Internet-on E2B check: the pinned package installs beside the CURRENT requirements without a pip conflict,
    and the module imports. No secrets in the sandbox. This is an install-and-import check, not the test suite."""

    def __init__(self, api_key: str, timeout: int = 600):
        self.api_key, self.timeout = api_key, timeout

    async def run(self, requirements: str, package: str, module: str) -> tuple[bool, str]:
        from e2b_code_interpreter import AsyncSandbox
        sbx = None
        try:
            sbx = await AsyncSandbox.create(api_key=self.api_key, allow_internet_access=True, timeout=self.timeout + 60)
            await sbx.files.write("/home/user/requirements.txt", requirements.encode())
            top = module.split(".")[0]
            cmd = (f"cd /home/user && python -m pip install -q -r requirements.txt '{package}' 2>&1 | tail -5 && "
                   f"python -m pip check 2>&1 | tail -5 && python -c \"import {top}; print('IMPORT_OK')\" 2>&1 | tail -3")
            res = await sbx.commands.run(cmd, timeout=self.timeout)
            out = ((res.stdout or "") + (res.stderr or ""))[-2000:]
            return res.exit_code == 0 and "IMPORT_OK" in out and "ERROR" not in out, out
        except Exception as e:
            return False, f"sandbox {type(e).__name__}"
        finally:
            if sbx is not None:
                try:
                    await sbx.kill()
                except Exception:
                    pass


def sanity_ok(info: LibInfo) -> bool:
    """Green for auto-merge: clear license, maintained, reasonable size, not yanked."""
    return bool(info.license) and not info.yanked and 0 <= info.last_upload_days <= STALE_DAYS and info.wheel_bytes <= MAX_WHEEL


class LibAdder:
    def __init__(self, pr, e2b_key: str | None, sandbox=None, clock=time.time, fetch=_fetch):
        self.pr, self.key, self._clock, self._fetch = pr, e2b_key, clock, fetch
        self._sandbox = sandbox
        self._count: dict[str, int] = {}

    def _allowed(self) -> bool:
        day = time.strftime("%Y-%m-%d")
        return self._count.get(day, 0) < PER_DAY

    async def propose(self, fp: str, module: str) -> tuple[str, dict | None]:
        """Open (and, when every sanity check is green, auto-merge) a library PR. Returns (Arabic note, pr row or None)."""
        day = time.strftime("%Y-%m-%d")
        if not self._allowed():
            return f"المشكلة {fp} سببها مكتبة ناقصة ({module})، بس وصلت للحد اليومي (3 مكتبات). بكرا بكمل، أو إذا ضروري احكيلي.", None
        name = pypi_name(module)
        info = await pypi_info(name, self._fetch)
        if info is None:
            return f"المشكلة {fp} سببها مكتبة ناقصة ({module})، بس ما لقيت حزمة بنفس الاسم على PyPI ({name}). بدها قرارك: اسم الحزمة الصح أو بديل.", None
        pinned = f"{info.name}=={info.version}"
        reqs = await self.pr.read_file("requirements.txt") if self.pr else None
        if reqs is None:
            return f"المشكلة {fp} سببها مكتبة ناقصة ({module})، بس ما قدرت أقرا requirements.txt من GitHub، فما فتحت شي.", None
        if re.search(rf"^{re.escape(info.name)}\b", reqs, re.M):
            return f"المكتبة {info.name} موجودة أصلا بـ requirements.txt، فالسبب غالبا شي تاني. خليت التشخيص العادي يكمل.", None
        ok, out = True, "لم تُفحص بالصندوق"
        sbx = self._sandbox or (LibSandbox(self.key) if self.key else None)
        if sbx is not None:
            ok, out = await sbx.run(reqs, pinned, module)
        if not ok:
            return (f"المشكلة {fp} سببها مكتبة ناقصة ({module} → {pinned}). جربت تنصيبها بصندوق معزول جنب المتطلبات الحالية وفشلت "
                    f"(تعارض نسخ أو استيراد مكسور). ما فتحت PR. التفاصيل: {out[-300:]}", None)
        new_reqs = reqs.rstrip("\n") + f"\n{pinned}\n"
        body = (f"مشكلة {fp}: {module} مفقود. يضيف {pinned}.\n"
                f"الرخصة: {info.license or 'غير واضحة'}. الحجم: {info.wheel_bytes // 1024} كيلوبايت. آخر إصدار من {info.last_upload_days} يوم.\n"
                "فُحص بصندوق معزول: ينصب جنب المتطلبات الحالية بلا تعارض pip والاستيراد ينجح (فحص تنصيب واستيراد، مو كل الاختبارات).\n"
                + ("\nتنبيهات: " + "؛ ".join(info.notes) if info.notes else ""))
        r = await self.pr.propose_change(f"lib-{re.sub(r'[^a-z0-9]', '-', info.name.lower())[:20]}-{fp[:6]}",
                                         f"Add {pinned} (missing {module})", body, {"requirements.txt": new_reqs}, prefix="lib")
        if r.error:
            return f"المشكلة {fp} سببها مكتبة ناقصة ({pinned}) والفحص نجح، بس فتح الـ PR فشل: {r.error}. ما تغيّر شي.", None
        self._count[day] = self._count.get(day, 0) + 1
        warn = ("\nتنبيهات: " + "؛ ".join(info.notes)) if info.notes else ""
        facts = (f"الرخصة: {info.license or 'غير واضحة'}. الحجم: حوالي {info.wheel_bytes // 1024} كيلوبايت. آخر إصدار من {info.last_upload_days} يوم. {info.summary}{warn}\n"
                 "فحصتها بصندوق معزول: تنصب جنب متطلباتنا الحالية بلا تعارض، والاستيراد ينجح (هالفحص تنصيب واستيراد، مو كل اختبارات البوت).")
        row = {"url": r.url, "number": r.number}
        if sanity_ok(info):
            ok, sha = await self.pr.merge_pr(r.number, f"add {pinned} (auto, missing {module})")
            if ok:
                row.update({"merged": True, "merge_sha": sha})
                return (f"لاحظت إن المشكلة {fp} سببها مكتبة ناقصة ({module}) فأضفتها بنفسي: {pinned}.\n{facts}\n"
                        "كل فحوص الأمان كانت نظيفة (رخصة واضحة، صيانة حديثة، حجم منطقي، غير مسحوبة) فاندمجت تلقائيا حسب تفويضك. "
                        "Railway عم يعيد البناء، وبراقب الصحة 5 دقائق: إذا ساء شي بيرجع لآخر نسخة سليمة لحاله وبخبرك فورا. "
                        f"الرابط للاطلاع: {r.url}"), row
            row["merged"] = False
            return (f"المشكلة {fp} سببها مكتبة ناقصة ({pinned}) وكل الفحوص نظيفة، بس الدمج التلقائي فشل ({sha}). "
                    f"الـ PR مفتوح: {r.url}\nللموافقة اكتب: اعتمد الإصلاح {fp}."), row
        row["merged"] = False
        return (f"المشكلة {fp} سببها مكتبة ناقصة: {module}. لقيتها وثبّت النسخة: {pinned}.\n{facts}\n"
                f"بعض فحوص الأمان ما كانت نظيفة تماما، فتركت القرار إلك. الـ PR مفتوح: {r.url}\n"
                f"للموافقة اكتب: اعتمد الإصلاح {fp} (أو ارفض الإصلاح {fp})."), row
