import asyncio

from app.securityscan import SecurityScanSkill, summarize

A_CLEAN = {"ok": True, "vulns": [], "error": ""}
A_VULN = {"ok": True, "vulns": [{"name": "requests", "version": "2.19.0", "id": "CVE-2018-18074", "fix": "2.20.0"}], "error": ""}
A_ERR = {"ok": False, "vulns": [], "error": "pip-audit مو مثبتة بالصورة"}
C_CLEAN = {"ok": True, "count": 0, "sev": {}, "top": [], "error": ""}
C_FIND = {"ok": True, "count": 2, "sev": {"LOW": 1, "MEDIUM": 1}, "top": ["x.py:3 hardcoded password"]}


def mk(audit, code, owner=True):
    return SecurityScanSkill(lambda cid: owner, root=".", audit=lambda p: audit, code=lambda d: code)


def test_owner_scan_clean_and_findings():
    out = asyncio.run(mk(A_CLEAN, C_CLEAN).try_handle(1, "افحص الأمان"))
    assert "ما في ثغرات معروفة" in out and "نظيف" in out and "ما غيّرت" in out
    out = asyncio.run(mk(A_VULN, C_FIND).try_handle(1, "ثغرات المشروع"))
    assert "1 ثغرة" in out and "requests 2.19.0" in out and "2.20.0" in out and "MEDIUM: 1" in out
    out = asyncio.run(mk(A_ERR, C_CLEAN).try_handle(1, "افحص الأمان"))
    assert "ما اشتغل" in out and "نظيف" in out  # partial failure is honest, not fatal


def test_friend_gets_nothing_and_other_text_passes():
    assert asyncio.run(mk(A_CLEAN, C_CLEAN, owner=False).try_handle(5, "افحص الأمان")) is None
    assert asyncio.run(mk(A_CLEAN, C_CLEAN).try_handle(1, "شو الطقس")) is None


def test_summarize_never_claims_fix():
    out = summarize(A_VULN, C_FIND)
    assert "ما غيّرت ولا شي" in out
