import asyncio

from app.feeds import FeedLoop, FeedsSkill, FeedStore

ITEMS = [{"id": "g1", "title": "خبر أول", "link": "https://x/1"}, {"id": "g2", "title": "خبر ثاني", "link": "https://x/2"}]


class FakeFetch:
    def __init__(self, title="موقع الأخبار", items=ITEMS):
        self.title, self.items = title, items
        self.calls = []

    async def __call__(self, url):
        self.calls.append(url)
        if "broken" in url:
            raise RuntimeError("404")
        if "empty" in url:
            return self.title, []
        return self.title, list(self.items)


def mk(tmp_path):
    return FeedsSkill(FeedStore(str(tmp_path / "f.db")), fetch=FakeFetch())


def test_subscribe_baseline_list_and_unsubscribe(tmp_path):
    sk = mk(tmp_path)
    out = asyncio.run(sk.try_handle(1, "تابع https://news.example/rss"))
    assert "صرت تابع «موقع الأخبار»" in out and "كل ساعة" in out
    out = asyncio.run(sk.try_handle(1, "تابع https://news.example/rss"))
    assert "متابع أصلا" in out
    out = asyncio.run(sk.try_handle(1, "مصادر متابعتي"))
    assert "1. موقع الأخبار" in out and "news.example" in out
    assert "ألغيت متابعة «موقع الأخبار»" in asyncio.run(sk.try_handle(1, "ألغِ متابعة 1"))
    assert "ما عم تابع" in asyncio.run(sk.try_handle(1, "مصادر متابعتي"))
    assert "ما لقيت" in asyncio.run(sk.try_handle(1, "ألغِ متابعة 9"))


def test_bad_feed_and_cap_and_per_user(tmp_path):
    sk = mk(tmp_path)
    assert "ما قدرت أقرا" in asyncio.run(sk.try_handle(1, "تابع https://broken.example/rss"))
    assert "مو RSS" in asyncio.run(sk.try_handle(1, "تابع https://empty.example/rss"))
    for i in range(10):
        asyncio.run(sk.try_handle(1, f"تابع https://f{i}.example/rss"))
    assert "للحد (10" in asyncio.run(sk.try_handle(1, "تابع https://f11.example/rss"))
    assert "ما عم تابع" in asyncio.run(sk.try_handle(2, "مصادر متابعتي"))  # per user
    assert asyncio.run(sk.try_handle(1, "شو الطقس")) is None


def test_loop_sends_only_new_items_and_marks_seen(tmp_path):
    st = FeedStore(str(tmp_path / "f.db"))
    ff = FakeFetch()
    sk = FeedsSkill(st, fetch=ff)
    asyncio.run(sk.try_handle(1, "تابع https://news.example/rss"))
    sent = []

    async def send(cid, text):
        sent.append((cid, text))
    loop = FeedLoop(st, fetch=ff)
    assert asyncio.run(loop.check_once(send)) == 0  # baseline was marked at subscribe
    ff.items = ITEMS + [{"id": "g3", "title": "خبر جديد", "link": "https://x/3"}]
    assert asyncio.run(loop.check_once(send)) == 1
    assert sent[0][0] == 1 and "خبر جديد" in sent[0][1] and "https://x/3" in sent[0][1] and "خبر أول" not in sent[0][1]
    assert asyncio.run(loop.check_once(send)) == 0  # seen stays seen
