"""In-bot API key entry (tree 1.3.6). A user pastes their own provider key in the chat; the bot validates it with one
tiny call, stores it encrypted per chat_id, and puts that provider AHEAD of the shared keys in their chain.

Rules: the key is never echoed back, never reaches the assistant/history/long memory (handled before them), and the
user's message holding it is deleted from the chat. Lists show provider + last 4 characters only.
"""
from __future__ import annotations

import base64
import hashlib
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from app.brain.router import Candidate
from app.migrate import migrate, sql_step

PROVIDERS: dict[str, dict] = {
    "gemini": {"prefix": ("AIza", "AQ."), "models": "gemini/gemini-3.5-flash,gemini/gemini-flash-lite-latest", "vision": True},
    "groq": {"prefix": ("gsk_",), "models": "groq/openai/gpt-oss-120b,groq/openai/gpt-oss-20b"},
    "openrouter": {"prefix": ("sk-or-",), "models": "openrouter/openrouter/free"},
    "github": {"prefix": ("github_pat_", "ghp_"), "models": "openai/openai/gpt-4.1",
               "api_base": "https://models.github.ai/inference"},
    "anthropic": {"prefix": ("sk-ant-",), "models": "anthropic/claude-haiku-4-5"},
    "openai": {"prefix": ("sk-proj-", "sk-"), "models": "openai/gpt-4o-mini"},
    "mistral": {"prefix": (), "models": "mistral/mistral-small-latest"},
    "cloudflare": {"prefix": (), "models": "openai/@cf/meta/llama-3.3-70b-instruct-fp8-fast"},
}
ALIASES = {"جيميني": "gemini", "جمني": "gemini", "google": "gemini", "جروق": "groq", "غروق": "groq",
           "اوبن راوتر": "openrouter", "openrouter": "openrouter", "جيت هاب": "github", "كلاود": "anthropic",
           "claude": "anthropic", "chatgpt": "openai", "كلاودفلير": "cloudflare"}
_TOKEN = re.compile(r"[A-Za-z0-9_\-\.]{20,}")
ADD = re.compile(r"^(?:/addkey|/key|اضف\s*مفتاح|ضيف\s*مفتاح|مفتاح\s*(?:جديد|api)|add\s*key)\b", re.I)
LIST = re.compile(r"^(?:/keys|مفاتيحي|شو\s*(?:هي\s*)?مفاتيحي|اعرض\s*مفاتيحي|list\s*keys)\s*[؟?]*$", re.I)
REMOVE = re.compile(r"^(?:/removekey|/delkey|احذف\s*مفتاح|شيل\s*مفتاح|امسح\s*مفتاح|remove\s*key)\s*(.*)$", re.I)
REMOVE_ALL = re.compile(r"^(?:احذف|شيل|امسح)\s*(?:كل\s*)?مفاتيحي\s*$|^/removekey\s+all$", re.I)


@dataclass
class Reply:
    text: str
    delete_message: bool = False  # the user's message held a secret


def mask(key: str) -> str:
    return "…" + key[-4:] if len(key) >= 8 else "…"


def scrub(text: str, *secrets: str) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "[مخفي]")
    return _TOKEN.sub(lambda m: "[مخفي]" if len(m.group()) >= 30 else m.group(), text)


class UserKeyStore:
    def __init__(self, path: str | Path, secret: str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        migrate(self.db, "user_keys", [(1, sql_step("CREATE TABLE IF NOT EXISTS user_keys(chat_id INTEGER, provider TEXT, enc BLOB, extra TEXT DEFAULT '',"
                                      " added REAL, PRIMARY KEY(chat_id, provider))"))])

    def add(self, chat_id: int, provider: str, key: str, extra: str = "") -> None:
        self.db.execute("INSERT OR REPLACE INTO user_keys VALUES(?,?,?,?,?)",
                        (chat_id, provider, self.fernet.encrypt(key.encode()), extra, time.time()))
        self.db.commit()

    def _rows(self, chat_id: int):
        out = []
        for provider, enc, extra, added in self.db.execute(
                "SELECT provider, enc, extra, added FROM user_keys WHERE chat_id=? ORDER BY added", (chat_id,)):
            try:
                out.append((provider, self.fernet.decrypt(enc).decode(), extra, added))
            except InvalidToken:
                continue  # encrypted under a different secret: unusable, never crash
        return out

    def list(self, chat_id: int) -> list[dict]:
        return [{"provider": p, "last4": mask(k), "added": time.strftime("%Y-%m-%d", time.gmtime(a))}
                for p, k, _, a in self._rows(chat_id)]

    def get(self, chat_id: int) -> list[tuple[str, str, str]]:
        return [(p, k, e) for p, k, e, _ in self._rows(chat_id)]

    def remove(self, chat_id: int, provider: str | None = None) -> int:
        if provider:
            cur = self.db.execute("DELETE FROM user_keys WHERE chat_id=? AND provider=?", (chat_id, provider))
        else:
            cur = self.db.execute("DELETE FROM user_keys WHERE chat_id=?", (chat_id,))
        self.db.commit()
        return cur.rowcount


def candidates_for(provider: str, key: str, extra: str = "", kind: str = "fast") -> list[Candidate]:
    spec = PROVIDERS[provider]
    if kind == "vision" and not spec.get("vision"):
        return []
    kw: dict = {"api_key": key}
    if provider == "cloudflare":
        kw["api_base"] = f"https://api.cloudflare.com/client/v4/accounts/{extra}/ai/v1"
    elif spec.get("api_base"):
        kw["api_base"] = spec["api_base"]
    return [Candidate(f"{provider} (مفتاحك)", m.strip(), dict(kw)) for m in spec["models"].split(",") if m.strip()]


def find_provider_word(text: str) -> str | None:
    low = normalize(text)
    for name in PROVIDERS:
        if re.search(rf"(?<![a-z]){name}(?![a-z])", low):
            return name
    for alias, name in ALIASES.items():
        if alias in low:
            return name
    return None


def normalize(t: str) -> str:
    return t.lower()


def parse_add(text: str) -> tuple[str | None, str | None, str]:
    """-> (provider, key, extra). Provider from the key's prefix, else from a word in the message."""
    tokens = _TOKEN.findall(text)
    word = find_provider_word(text)
    if word == "cloudflare":
        acct = next((t for t in tokens if re.fullmatch(r"[0-9a-f]{32}", t)), None)
        tok = next((t for t in tokens if t != acct), None)
        return ("cloudflare", tok, acct or "") if tok else (None, None, "")
    for t in tokens:
        for name, spec in PROVIDERS.items():
            if spec["prefix"] and t.startswith(spec["prefix"]):
                # sk- is also the prefix of the more specific ones: pick the most specific match
                best = max(((p, n) for n, s in PROVIDERS.items() for p in s["prefix"] if t.startswith(p)), key=lambda x: len(x[0]))
                return best[1], t, ""
    if word and tokens:
        return word, max(tokens, key=len), ""
    return None, (tokens[0] if tokens else None), ""


DEL_OK = "حذفت رسالتك من المحادثة للأمان."
DEL_FAIL = "ما قدرت أحذف رسالتك تلقائيا: احذفها بإيدك هلق (ضغطة مطولة ثم حذف عند الطرفين) للأمان."


def fill_deleted(text: str, deleted: bool | None) -> str:
    """The reply only claims the message was deleted when the delete really happened."""
    return text.replace("{DEL}", DEL_OK if deleted else DEL_FAIL).strip()


def looks_like_key(text: str) -> bool:
    return any(t.startswith(p) for t in _TOKEN.findall(text) for s in PROVIDERS.values() for p in s["prefix"])


async def default_validate(cand: Candidate) -> None:
    import litellm
    await litellm.acompletion(model=cand.model, messages=[{"role": "user", "content": "ping"}], max_tokens=8,
                              timeout=30, **cand.kwargs)


class KeyFlow:
    def __init__(self, store: UserKeyStore | None, validate=default_validate):
        self.store, self.validate = store, validate

    def candidates(self, chat_id: int, kind: str = "fast") -> list[Candidate]:
        if not self.store:
            return []
        out: list[Candidate] = []
        for p, k, e in self.store.get(chat_id):
            out += candidates_for(p, k, e, kind)
        return out

    def is_secret(self, text: str) -> bool:
        """True when the message holds (or is meant to add) a key: the caller deletes it BEFORE anything else happens."""
        return self.store is not None and bool(ADD.match(text.strip()) or looks_like_key(text))

    async def handle(self, chat_id: int, text: str) -> Reply | None:
        t = text.strip()
        if self.store is None:
            return Reply("ميزة المفاتيح الشخصية تحتاج سر تشفير بإعدادات الخادم، وطلبتها من الفريق.") if (ADD.match(t) or LIST.match(t)) else None
        if LIST.match(t):
            rows = self.store.list(chat_id)
            if not rows:
                return Reply("ما عندك مفاتيح مضافة. لإضافة مفتاح الصقه هون (مثلا مفتاح Groq بيبدأ بـ gsk_) وأنا بتحقق منه وبشغّله.")
            lines = [f"- {r['provider']} ({r['last4']}) أضيف {r['added']}" for r in rows]
            return Reply("مفاتيحك (ما بعرض المفتاح كامل أبدا):\n" + "\n".join(lines) + "\nللحذف: «احذف مفتاح groq» أو «احذف كل مفاتيحي».")
        if REMOVE_ALL.match(t):
            n = self.store.remove(chat_id)
            return Reply(f"حذفت كل مفاتيحك ({n}). رجعت للمفاتيح المشتركة." if n else "ما كان عندك مفاتيح أصلا.")
        m = REMOVE.match(t)
        if m:
            name = find_provider_word(m.group(1)) or m.group(1).strip().lower()
            if name not in PROVIDERS:
                return Reply("أي مزود بدك أحذف مفتاحه؟ مثلا: «احذف مفتاح groq». اكتب «مفاتيحي» لشوف القائمة.")
            n = self.store.remove(chat_id, name)
            return Reply(f"حذفت مفتاح {name}." if n else f"ما عندك مفتاح {name} أصلا.")
        if ADD.match(t) or looks_like_key(t):
            provider, key, extra = parse_add(t)
            if not key:
                return Reply("ابعتلي المفتاح مع اسم المزود، مثلا: ضيف مفتاح groq gsk_...", delete_message=False)
            if not provider:
                return Reply("وصلني المفتاح وحذفته من المحادثة للأمان، بس ما عرفت لأي مزود هو. ابعته مرة ثانية مع اسم المزود "
                             "(gemini, groq, openrouter, github, openai, anthropic, mistral، أو cloudflare مع رقم الحساب).",
                             delete_message=True)
            if provider == "cloudflare" and not extra:
                return Reply("Cloudflare بدها رقم الحساب (Account ID) مع الرمز: ضيف مفتاح cloudflare ACCOUNT_ID TOKEN. "
                             "{DEL}", delete_message=True)
            cands = candidates_for(provider, key, extra)
            note = ""
            last: Exception | None = None
            for c in cands:  # a wrong model id or a busy model must not reject a good key: try the next one
                try:
                    await self.validate(c)
                    last = None
                    break
                except Exception as e:
                    name = type(e).__name__
                    if name == "RateLimitError":  # the key authenticated; its quota is just used up right now
                        note = " (المفتاح صحيح بس حصته خلصت حاليا، رح يشتغل لما تتجدد)"
                        last = None
                        break
                    last = e
                    if name in ("AuthenticationError", "PermissionDeniedError"):
                        break
            if last is not None:
                why = scrub(f"{type(last).__name__}: {str(last)[:160]}", key, extra)
                return Reply(f"جربت مفتاح {provider} وما اشتغل ({why}). تأكد إنه نسخته كامل وإنه فعّال، وجرب مرة ثانية. "
                             "{DEL}", delete_message=True)
            self.store.add(chat_id, provider, key, extra)
            return Reply(f"تمام، مفتاح {provider} ({mask(key)}) اشتغل وانحفظ مشفّر{note}. من هلق بجاوبك فيه أولا، وإذا خلصت حصته برجع للمشترك. "
                         "{DEL}", delete_message=True)
        return None
