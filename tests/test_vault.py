import time

from app.vault import VaultSkill, VaultStore, vault_intake


class F:
    def encrypt(self, b): return b"enc:" + b
    def decrypt(self, b): return b.removeprefix(b"enc:")


def mk():
    return VaultStore(":memory:", F())


def test_save_list_never_shows_values_and_isolation():
    s = mk()
    s.save(7, "فيسبوك", "facebook.com", "p@ss123")
    rows = s.list(7)
    assert rows[0]["name"] == "فيسبوك" and "p@ss123" not in str(rows) and "value" not in rows[0]
    assert s.list(8) == []  # another user sees nothing
    s.save(7, "فيسبوك", "facebook.com", "new-pass")  # replace
    assert len(s.list(7)) == 1 and s.get_for_site(7, "فيسبوك", "https://facebook.com/login") == "new-pass"


def test_get_for_site_host_enforcement():
    s = mk()
    s.save(7, "فيسبوك", "facebook.com", "p@ss123")
    assert s.get_for_site(7, "فيسبوك", "https://facebook.com/x") == "p@ss123"
    assert s.get_for_site(7, "فيسبوك", "https://www.facebook.com/x") == "p@ss123"
    assert s.get_for_site(7, "فيسبوك", "https://evil-facebook.com") is None
    assert s.get_for_site(7, "فيسبوك", "https://facebook.com.evil.io") is None
    assert s.get_for_site(8, "فيسبوك", "https://facebook.com") is None


def test_form_token_one_time_and_expiry():
    s = mk()
    tok = s.new_form_token(7)
    assert s.burn_form_token(tok) == 7 and s.burn_form_token(tok) is None
    tok2 = s.new_form_token(7)
    s.db.execute("UPDATE vault_tokens SET ts=?", (time.time() - 9999,))
    s.db.commit()
    assert s.burn_form_token(tok2) is None


def test_chat_intake_parse():
    assert vault_intake("احفظ سر: فيسبوك | facebook.com | p@ss123") == ("فيسبوك", "facebook.com", "p@ss123")
    assert vault_intake("احفظ سر: نتفليكس|netflix.com|x y z") == ("نتفليكس", "netflix.com", "x y z")
    assert vault_intake("احفظ شي عادي") is None and vault_intake("مرحبا") is None


async def test_skill_owner_only_status_and_link():
    s = mk()
    sk = VaultSkill(s, lambda cid: cid == 7, "https://bot.example")
    assert await sk.try_handle(8, "الخزنة") is None  # not owner: silent
    out = await sk.try_handle(7, "الخزنة")
    assert "/vault/add?t=" in out and "فاضية" in out and "ما بتنعرض" in out
    s.save(7, "فيسبوك", "facebook.com", "p@ss123")
    out = await sk.try_handle(7, "الخزنة")
    assert "فيسبوك" in out and "p@ss123" not in out
    assert "حذفت «فيسبوك»" in await sk.try_handle(7, "احذف سر فيسبوك")
    assert s.list(7) == []


async def test_chat_intake_deletes_and_saves_and_warns():
    from types import SimpleNamespace

    from bots.telegram_bot import build_router

    s = mk()
    s.save(9, "غيرو", "x.com", "zzz")
    deleted, sent = [], []

    class Msg(SimpleNamespace):
        async def delete(self): deleted.append(1)
        async def answer(self, t, **k): sent.append(t)

    r = build_router(object(), [7], vault=s)
    h = next(x for x in r.message.handlers if x.callback.__name__ == "text").callback
    m = Msg(chat=SimpleNamespace(id=7), text="احفظ سر: فيسبوك | facebook.com | p@ss123",
            from_user=SimpleNamespace(id=7, first_name="علي"), reply_to_message=None, bot=None, voice=None)
    await h(m)
    assert deleted and s.get_for_site(7, "فيسبوك", "https://facebook.com") == "p@ss123"
    assert "حذفت رسالتك" in sent[0] and "p@ss123" not in sent[0]
    assert s.get_for_site(9, "فيسبوك", "https://facebook.com") is None  # another user's vault untouched



def _skill():
    return VaultSkill(mk(), lambda cid: cid == 7, "https://bot.example")


async def test_khuzanti_routes_to_vault_not_llm():
    out = await _skill().try_handle(7, "خزنتي")
    assert out and "خزنتك" in out  # vault listing, never an LLM promise to save secrets


async def test_save_password_phrases_get_safe_link_not_llm():
    for phrase in ("احفظ كلمة سر", "احفظ كلمة السر تبعت فيسبوك", "بدي احفظ باسورد الانستا", "خزنلي كلمة مرور"):
        out = await _skill().try_handle(7, phrase)
        assert out, phrase
        assert "ما بقبلها بالشات" in out and "/vault/add?t=" in out, phrase


async def test_save_password_not_owner_falls_through():
    assert await _skill().try_handle(999, "احفظ كلمة سر") is None
