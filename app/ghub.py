"""GitHub read-only (11.2.4): Ali asks about his repo in chat — latest commits, open issues, pull requests,
the newest release — and gets a short Syrian-Arabic summary with the numbers quoted from the API, never
invented. Read-only by construction (GET only); unauthenticated works for public repos (60 req/hour),
the configured fine-grained token raises that. Results cached 60s per chat+kind so a repeated question
costs nothing. Failure says plainly what happened (repo not found, rate limit, network) — never «ما بقدر»."""
from __future__ import annotations

import logging
import re
import time

log = logging.getLogger("ghub")
API = "https://api.github.com"

# Everyday words (مشاكل, كوميت, طلبات السحب, إصدار) are common outside GitHub: «عندي مشاكل بالنوم», «طلبات السحب من البنك»,
# «آخر إصدار من الآيفون». So those forms only count at the START of a short ask and with a repo cue; explicit GitHub terms
# (issues, PRs, commits, ريليز, إشوات) count anywhere in a short message.
_ASK = r"(?:آخر|اخر|شو|اعرض|ورجيني|وريني|اعطيني|هات)"
_CTX = r"(?:github|جيتهب|جيت\s*هب|المستودع|الريبو|ريبو|repo|المشروع|الكود|البوت)"
COMMITS_RE = re.compile(rf"\bcommits\b|^\s*{_ASK}(?:\s+(?:آخر|اخر))?\s*(?:ال)?كوميتات|^\s*{_ASK}[^\n]{{0,30}}{_CTX}[^\n]{{0,15}}كوميت", re.I)
ISSUES_RE = re.compile(rf"\bissues\b|(?:ال)?(?:إشوات|اشوات)\b|^\s*{_ASK}\s*(?:ال)?مشاكل\s*(?:ال)?مفتوحة|^\s*{_ASK}[^\n]{{0,20}}مشاكل[^\n]{{0,20}}{_CTX}", re.I)
PRS_RE = re.compile(rf"\bpull\s*requests?\b|\bPRs?\b|^\s*{_ASK}(?:\s+(?:آخر|اخر))?\s*(?:ال)?طلبات\s*السحب\s*[؟?]*$|^\s*{_ASK}[^\n]{{0,20}}{_CTX}[^\n]{{0,15}}طلبات\s*السحب", re.I)
RELEASE_RE = re.compile(rf"(?:آخر|اخر)\s*(?:ريليز|release)\b|^\s*{_ASK}\s*(?:آخر|اخر)?\s*(?:إصدار|اصدار)[^\n]{{0,25}}{_CTX}", re.I)


async def _get(http, url: str, headers: dict) -> tuple[int, object]:
    r = await http.get(url, headers=headers, timeout=12)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, None


class GitHubReader:
    def __init__(self, repo: str, token: str = "", http=None, clock=time.time):
        self.repo, self.token, self._http, self._clock = repo, token, http, clock

    def _headers(self) -> dict:
        h = {"Accept": "application/vnd.github+json", "User-Agent": "korona-assistant"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    async def _fetch(self, path: str) -> object:
        import httpx
        if self._http is None:
            async with httpx.AsyncClient() as c:
                code, data = await _get(c, API + path, self._headers())
        else:
            code, data = await _get(self._http, API + path, self._headers())
        if code == 200:
            return data
        if code == 404:
            raise RuntimeError("repo-not-found")
        if code in (401, 403):
            raise RuntimeError("rate-or-auth")
        raise RuntimeError(f"github-{code}")

    async def commits(self, n: int = 5):
        return await self._fetch(f"/repos/{self.repo}/commits?per_page={n}")

    async def issues(self, n: int = 5):
        return await self._fetch(f"/repos/{self.repo}/issues?state=open&per_page={n}")

    async def pulls(self, n: int = 5):
        return await self._fetch(f"/repos/{self.repo}/pulls?state=all&per_page={n}")

    async def release(self):
        return await self._fetch(f"/repos/{self.repo}/releases/latest")


class GHubSkill:
    """Pre-skill: answers repo questions from the configured repo. No repo configured -> stays silent."""
    COOLDOWN = 60

    def __init__(self, reader: GitHubReader | None, clock=time.time):
        self.reader, self._clock = reader, clock
        self._last: dict[tuple[int, str], float] = {}

    def _kind(self, text: str) -> str | None:
        if RELEASE_RE.search(text):
            return "release"
        if PRS_RE.search(text):
            return "pulls"
        if COMMITS_RE.search(text):
            return "commits"
        if ISSUES_RE.search(text):
            return "issues"
        return None

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if self.reader is None or not self.reader.repo:
            return None
        if len(text.split()) > 9:  # a repo question is a short ask, never a paragraph
            return None
        kind = self._kind(text)
        if kind is None:
            return None
        now = self._clock()
        if now - self._last.get((chat_id, kind), 0) < self.COOLDOWN:
            return "لسّا جاوبتك عنها قبل أقل من دقيقة وما تغيّر شي غالبا. اسألني بعد شوي وبشيك من جديد."
        try:
            if kind == "commits":
                data = await self.reader.commits()
                out = self._fmt_commits(data)
            elif kind == "issues":
                out = self._fmt_issues(await self.reader.issues())
            elif kind == "pulls":
                out = self._fmt_pulls(await self.reader.pulls())
            else:
                out = self._fmt_release(await self.reader.release())
        except RuntimeError as e:
            return {"repo-not-found": f"ما لقيت المستودع «{self.reader.repo}» عند GitHub. تأكد من الاسم بالإعدادات.",
                    "rate-or-auth": "GitHub حدّ الطلبات هلق (أو التوكن انرفض). جرّب بعد شوي — بشتغل بلا توكن على المستودعات العامة بحد 60 طلب بالساعة."}.get(str(e), f"GitHub ما رد كما يجب هلق ({e}). جرّب بعد شوي.")
        except Exception as e:
            log.warning("github read failed: %s", type(e).__name__)
            return "الشبكة ما خلتني أوصل لـ GitHub هلق. جرّب بعد شوي."
        self._last[(chat_id, kind)] = now
        return out

    def _fmt_commits(self, data) -> str:
        if not data:
            return "ما في كوميتات ظاهرة بالمستودع."
        lines = [f"آخر {len(data)} كوميتات بـ «{self.reader.repo}»:"]
        for c in data:
            msg = (c.get("commit", {}).get("message") or "").split("\n")[0][:80]
            who = c.get("commit", {}).get("author", {}).get("name", "?")
            date = (c.get("commit", {}).get("author", {}).get("date") or "")[:10]
            lines.append(f"• {c.get('sha', '')[:7]} — {msg} ({who}، {date})")
        return "\n".join(lines)

    def _fmt_issues(self, data) -> str:
        data = [i for i in data if "pull_request" not in i]  # the issues endpoint lists PRs too
        if not data:
            return f"ما في مشاكل مفتوحة بـ «{self.reader.repo}». مرتّب."
        lines = [f"المشاكل المفتوحة بـ «{self.reader.repo}» ({len(data)}):"]
        for i in data:
            lines.append(f"• #{i.get('number')}: {(i.get('title') or '')[:80]}")
        return "\n".join(lines)

    def _fmt_pulls(self, data) -> str:
        if not data:
            return f"ما في طلبات سحب بـ «{self.reader.repo}»."
        lines = [f"آخر طلبات السحب بـ «{self.reader.repo}»:"]
        for p in data:
            state = "مفتوح" if p.get("state") == "open" else ("مدموج" if p.get("merged_at") else "مغلق")
            lines.append(f"• #{p.get('number')} ({state}): {(p.get('title') or '')[:80]}")
        return "\n".join(lines)

    def _fmt_release(self, data) -> str:
        if not isinstance(data, dict) or not data.get("tag_name"):
            return f"ما في ريليزات منشورة بـ «{self.reader.repo}»."
        return (f"آخر إصدار بـ «{self.reader.repo}»: {data['tag_name']}"
                f" — {(data.get('name') or '')[:60]} (منشور {(data.get('published_at') or '')[:10]}).")
