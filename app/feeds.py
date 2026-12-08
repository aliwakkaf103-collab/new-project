"""Feed following (library catalog batch 6: feedparser): «تابع <رابط>» subscribes this user to an RSS/Atom feed
(or a site whose page advertises one). Every hour new items (max 3 per feed per check) arrive as a short note:
title + link, nothing fetched beyond the feed itself. Feed content is DATA: titles are quoted, never opened,
never executed. Per user by chat id, max 10 feeds, «مصادر متابعتي» lists and «ألغِ متابعة <رابط أو رقم>» removes."""
from __future__ import annotations

import asyncio
import logging
import re
import threading
from pathlib import Path

from app.migrate import durable_connect, migrate, sql_step

log = logging.getLogger("feeds")
MAX_FEEDS = 10
MAX_NEW = 3
FETCH_TIMEOUT = 20
URL_RE = re.compile(r"(https?://[^\s<>\"']+)")
SUB_RE = re.compile(r"(تابع|اشترك\s*ب|اضف|أضف)\s*(مصدر|أخبار|موقع|فيد|رابط|تغذية)?", re.I)
LIST_RE = re.compile(r"مصادر\s*متابعتي|شو\s*(ال)?مصادر|متابعاتي", re.I)
UNSUB_RE = re.compile(r"(الغي|ألغِ|الغ[يى]|وقف|احذف)\s*(متابعة|اشتراك)?\s*(.+)", re.I)


class FeedStore:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db, self.lock = durable_connect(path), threading.Lock()
        migrate(self.db, "feeds", [(1, sql_step(
            "CREATE TABLE IF NOT EXISTS feeds(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, url TEXT, title TEXT, UNIQUE(chat_id, url));"
            "CREATE TABLE IF NOT EXISTS seen(feed_id INTEGER, item_id TEXT, PRIMARY KEY(feed_id, item_id))"))])

    def add(self, chat_id: int, url: str, title: str) -> int | None:
        with self.lock:
            if self.db.execute("SELECT 1 FROM feeds WHERE chat_id=? AND url=?", (chat_id, url)).fetchone():
                return -1
            if self.db.execute("SELECT COUNT(*) FROM feeds WHERE chat_id=?", (chat_id,)).fetchone()[0] >= MAX_FEEDS:
                return None
            cur = self.db.execute("INSERT INTO feeds(chat_id, url, title) VALUES(?,?,?)", (chat_id, url, title[:120]))
            self.db.commit()
            return int(cur.lastrowid)

    def remove(self, chat_id: int, which: str) -> str | None:
        with self.lock:
            row = None
            if which.isdigit():
                row = self.db.execute("SELECT id, title FROM feeds WHERE chat_id=? ORDER BY id LIMIT 1 OFFSET ?", (chat_id, int(which) - 1)).fetchone()
            if row is None:
                row = self.db.execute("SELECT id, title FROM feeds WHERE chat_id=? AND (url=? OR title LIKE ?)", (chat_id, which, f"%{which[:40]}%")).fetchone()
            if row is None:
                return None
            self.db.execute("DELETE FROM seen WHERE feed_id=?", (row[0],))
            self.db.execute("DELETE FROM feeds WHERE id=?", (row[0],))
            self.db.commit()
            return row[1]

    def feeds(self, chat_id: int) -> list[dict]:
        return [{"id": r[0], "url": r[1], "title": r[2]} for r in
                self.db.execute("SELECT id, url, title FROM feeds WHERE chat_id=? ORDER BY id", (chat_id,)).fetchall()]

    def all_feeds(self) -> list[dict]:
        return [{"id": r[0], "chat_id": r[1], "url": r[2], "title": r[3]} for r in
                self.db.execute("SELECT id, chat_id, url, title FROM feeds").fetchall()]

    def is_new(self, feed_id: int, item_id: str) -> bool:
        return not self.db.execute("SELECT 1 FROM seen WHERE feed_id=? AND item_id=?", (feed_id, item_id)).fetchone()

    def mark(self, feed_id: int, item_ids: list[str]) -> None:
        with self.lock:
            self.db.executemany("INSERT OR IGNORE INTO seen VALUES(?,?)", [(feed_id, i) for i in item_ids])
            self.db.commit()


async def fetch_feed(url: str) -> tuple[str, list[dict]]:
    """-> (feed title, [{id, title, link}]). Feed bytes are data; never rendered as HTML, never followed."""
    import feedparser

    def _get():
        from app.safefetch import guarded_get  # item 8: user-supplied feed URLs pass the SSRF guard
        return feedparser.parse(guarded_get(url, timeout=FETCH_TIMEOUT, headers={"User-Agent": "korona-feeds/1.0"}))

    d = await asyncio.to_thread(_get)
    title = str(getattr(d.feed, "title", "") or url)[:120]
    items = [{"id": str(e.get("id") or e.get("link") or e.get("title", ""))[:200],
              "title": str(e.get("title", ""))[:200], "link": str(e.get("link", ""))[:400]} for e in d.entries[:20]]
    return title, items


class FeedsSkill:
    def __init__(self, store: FeedStore, fetch=fetch_feed):
        self.store, self._fetch = store, fetch

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        if LIST_RE.search(t):
            feeds = self.store.feeds(chat_id)
            if not feeds:
                return "ما عم تابع أي مصدر. ابعتلي «تابع <رابط RSS أو موقع>» وببلش يوصلك الجديد."
            return "مصادر متابعتك:\n" + "\n".join(f"{i + 1}. {f['title']} ({f['url'][:60]})" for i, f in enumerate(feeds)) + "\nلإلغاء واحد: «ألغِ متابعة 1» أو بالرابط."
        m = UNSUB_RE.search(t)
        if m and ("متابعة" in t or "اشتراك" in t):
            which = m.group(3).strip()
            title = self.store.remove(chat_id, which)
            return f"ألغيت متابعة «{title}»." if title else f"ما لقيت عندك مصدر بـ«{which}». قولي «مصادر متابعتي» لعرضهم."
        if SUB_RE.search(t) and URL_RE.search(t):
            url = URL_RE.search(t).group(1).rstrip(".,،)")
            try:
                title, items = await self._fetch(url)
            except Exception as e:
                log.info("feed fetch failed: %s", type(e).__name__)
                return "ما قدرت أقرا المصدر من هالرابط. تأكد إنه رابط RSS/Atom شغال، أو ابعتلي رابط الموقع وبجرب ألاقي التغذية."
            if not items:
                return "الرابط اشتغل بس ما لقيت فيه عناصر (مو RSS/Atom واضح). إذا عندك رابط التغذية المباشر ابعته."
            fid = self.store.add(chat_id, url, title)
            if fid == -1:
                return f"هالمصدر («{title}») متابع أصلا. قولي «مصادر متابعتي»."
            if fid is None:
                return f"وصلت للحد ({MAX_FEEDS} مصادر). ألغِ واحد من «مصادر متابعتي» وبضيفه."
            self.store.mark(fid, [i["id"] for i in items])  # current items are the baseline, not news
            return f"تمام، صرت تابع «{title}». كل ساعة بشيّك الجديد، وإذا في جديد ببعتلك العنوان والرابط (ما بفتح الروابط عنك). الإلغاء: «ألغِ متابعة {title[:30]}»."
        return None


class FeedLoop:
    def __init__(self, store: FeedStore, fetch=fetch_feed):
        self.store, self._fetch = store, fetch

    async def check_once(self, send) -> int:
        sent = 0
        for f in self.store.all_feeds():
            try:
                _, items = await self._fetch(f["url"])
            except Exception as e:
                log.info("feed %s check failed: %s", f["id"], type(e).__name__)
                continue
            new = [i for i in items if i["id"] and self.store.is_new(f["id"], i["id"])]
            self.store.mark(f["id"], [i["id"] for i in items])
            if new:
                lines = [f"- «{i['title'][:90]}»\n  {i['link']}" for i in new[:MAX_NEW]]
                await send(f["chat_id"], f"جديد من «{f['title']}»:\n" + "\n".join(lines) +
                           ("\n(العناوين من المصدر كما هي، وما فتحت الروابط.)" if len(new) > MAX_NEW else ""))
                sent += 1
        return sent

    async def run_forever(self, send, interval: float = 3600.0) -> None:
        while True:
            try:
                await self.check_once(send)
            except Exception as e:
                log.error("feed loop error: %s", type(e).__name__)
            await asyncio.sleep(interval)
