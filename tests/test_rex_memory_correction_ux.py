from pathlib import Path

APP = Path("rex/static/app.js").read_text(encoding="utf-8")
SW = Path("rex/static/sw.js").read_text(encoding="utf-8")

def test_provenance_plain_arabic():
    assert "ليش بتعرف هالشي؟" in APP
    assert "memoryConfidenceLabel" in APP and "الموافقة على الاستخدام المحلي" in APP

def test_correction_diff_confirm():
    assert "قبل: «" in APP and "بحاجة مراجعة" in APP and "تأكيد التصحيح؟" in APP

def test_delete_wording_and_cache():
    assert "بيبقى سجل تدقيق بلا نص الذاكرة" in APP and "ما في استرجاع" in APP
    assert "rex-v1-static-v22" in SW
