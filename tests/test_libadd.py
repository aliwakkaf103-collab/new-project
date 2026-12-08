import asyncio

from app.autopr import PRResult
from app.libadd import LibAdder, LibInfo, missing_module, pypi_info, pypi_name, sanity_ok

TRACE = 'Traceback (most recent call last):\n  File "app/x.py", line 1, in <module>\nModuleNotFoundError: No module named \'cv2\''
INFO = LibInfo(name="opencv-python-headless", version="4.10.0.84", summary="Wrapper for OpenCV", license="Apache 2.0",
               wheel_bytes=5 * 1024 * 1024, last_upload_days=30)


def fake_fetch(info_name="opencv-python-headless", version="4.10.0.84"):
    def f(url):
        return {"info": {"name": info_name, "version": version, "summary": "s", "license": "MIT", "classifiers": []},
                "releases": {version: [{"size": 1024, "upload-time": "2026-11-01T00:00:00", "yanked": False}]}}
    return f


class FakePR:
    def __init__(self, reqs="fastapi\n", merge_ok=True):
        self.reqs, self.merge_ok = reqs, merge_ok
        self.proposed = []
        self.merged = []

    async def read_file(self, path, ref=""):
        return self.reqs

    async def propose_change(self, slug, title, body, files, prefix="fix"):
        self.proposed.append((slug, title, body, files, prefix))
        return PRResult(url="https://github.com/x/y/pull/7", number=7)

    async def merge_pr(self, number, title=""):
        self.merged.append((number, title))
        return self.merge_ok, "abc123"


class OkSandbox:
    def __init__(self, ok=True):
        self.ok = ok

    async def run(self, requirements, package, module):
        return self.ok, "IMPORT_OK" if self.ok else "ERROR: conflict"


def mk(pr=None, ok=True, fetch=None):
    return LibAdder(pr or FakePR(), "k", sandbox=OkSandbox(ok), fetch=fetch or fake_fetch())


def test_missing_module_and_name_mapping():
    assert missing_module(TRACE) == "cv2" and missing_module("ValueError: nope") is None
    assert pypi_name("cv2") == "opencv-python-headless" and pypi_name("qrcode") == "qrcode"
    assert pypi_name("google.generativeai") == "google-generativeai"


def test_pypi_info_picks_stable_and_notes():
    info = asyncio.run(pypi_info("x", fake_fetch()))
    assert info.version == "4.10.0.84" and info.license == "MIT" and not info.notes
    stale = dict(fake_fetch()("u"))
    stale["releases"] = {"4.10.0.84": [{"size": 1024, "upload-time": "2020-01-01T00:00:00", "yanked": False}]}
    stale["info"] = dict(stale["info"], license="")
    info2 = asyncio.run(pypi_info("x", lambda url: stale))
    assert any("صيانتها" in n for n in info2.notes) and any("الرخصة" in n for n in info2.notes)
    assert not sanity_ok(info2) and sanity_ok(INFO)


def test_green_checks_auto_merge_and_tell_ali_after():
    la = mk()
    note, row = asyncio.run(la.propose("abcdef123456", "cv2"))
    assert "أضفتها بنفسي" in note and "تفويضك" in note and "براقب الصحة" in note
    assert row["merged"] and row["merge_sha"] == "abc123" and row["number"] == 7
    slug, title, body, files, prefix = la.pr.proposed[0]
    assert prefix == "lib" and "opencv-python-headless==4.10.0.84" in files["requirements.txt"]
    assert la.pr.merged and "auto" in la.pr.merged[0][1]


def test_unclear_license_stays_behind_approval():
    def f(url):
        d = fake_fetch()(url)
        d["info"] = dict(d["info"], license="", classifiers=[])
        return d
    la = mk(fetch=f)
    note, row = asyncio.run(la.propose("abcdef123456", "cv2"))
    assert "القرار إلك" in note and "اعتمد الإصلاح abcdef123456" in note and not row["merged"]
    assert la.pr.merged == []


def test_sandbox_conflict_opens_nothing_and_daily_cap():
    la = mk(ok=False)
    note, row = asyncio.run(la.propose("abcdef123456", "cv2"))
    assert "فشلت" in note and row is None and la.pr.proposed == []
    la = mk()
    for i in range(3):
        asyncio.run(la.propose(f"fp{i:010d}", "cv2"))
    note, row = asyncio.run(la.propose("fp4000000000", "cv2"))
    assert "وصلت للحد اليومي" in note and "3 مكتبات" in note and row is None


def test_unknown_package_and_already_present():
    la = mk(fetch=lambda url: (_ for _ in ()).throw(ValueError("404")))
    note, row = asyncio.run(la.propose("abcdef123456", "nopemod"))
    assert "ما لقيت حزمة" in note and row is None
    la = mk(pr=FakePR(reqs="fastapi\nopencv-python-headless==4.9\n"))
    note, row = asyncio.run(la.propose("abcdef123456", "cv2"))
    assert "موجودة أصلا" in note and row is None
