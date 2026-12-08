import asyncio

from app.snapshot import SNAP_Q, SnapStore, snap_answer


class FakeDocs:
    def __init__(self):
        self.calls = []

    async def read(self, data, name, mime, instruction="", chat_id=None):
        self.calls.append((data, name, mime, instruction))
        return "بهالصورة قطة على طاولة."


def test_short_snapshot_questions_match_and_chat_does_not():
    for q in ("شو هاد؟", "شو مكتوب بالصورة؟", "مين بالصورة", "اوصف الصورة", "اقرا اللي بالصورة", "شو عم يقول بالصورة؟"):
        assert SNAP_Q.search(q), q
    for q in ("شو رأيك بهاد الموضوع الطويل شوي؟", "شو أخبارك", "ابني لي صورة قطة", "شو هاد الشي اللي صار معي مبارح بالشغل وكيف لازم اتصرف مع مديري"):
        assert not SNAP_Q.search(q), q


def test_store_freshness_window_and_size_cap():
    now = [1000.0]
    st = SnapStore(clock=lambda: now[0])
    st.set(1, b"x" * 100)
    assert st.fresh(1) == b"x" * 100
    now[0] += 601
    assert st.fresh(1) is None
    st.set(1, b"y" * (6 * 1024 * 1024 + 1))
    assert st.fresh(1) is None
    st.set(1, b"ok")
    st.set(2, b"other")
    assert st.fresh(1) == b"ok" and st.fresh(2) == b"other"


def test_snap_answer_uses_last_photo_with_the_question():
    docs = FakeDocs()
    st = SnapStore(clock=lambda: 1.0)
    st.set(1, b"jpeg-bytes")
    out = asyncio.run(snap_answer(docs, st, 1, "شو هاد؟"))
    assert out == "بهالصورة قطة على طاولة."
    data, name, mime, instruction = docs.calls[0]
    assert data == b"jpeg-bytes" and mime == "image/jpeg" and instruction == "شو هاد؟"
    assert asyncio.run(snap_answer(docs, st, 1, "اشرحلي درس الرياضيات كامل بالتفصيل مع أمثلة محلولة")) is None
    assert asyncio.run(snap_answer(docs, st, 3, "شو هاد؟")) is None  # no photo for this chat
    assert asyncio.run(snap_answer(None, st, 1, "شو هاد؟")) is None  # docs disabled
