"""7.2.1: spoken mail alert rules — deterministic parse, per-chat storage, watermark polling, one alert per message."""
from app.mailrules import MailRules, MailRuleStore, matches, parse_add


def test_parse_add_sender_only_and_with_subject():
    assert parse_add("نبهني إذا إجاني إيميل من مديري") == ("مديري", "")
    assert parse_add("نبهني لما يوصلني بريد من علي وعنوانه فيه فاتورة") == ("علي", "فاتورة")
    assert parse_add("خبرني اول ما يجيني ميل من bank@syriatel.sy") == ("bank@syriatel.sy", "")
    assert parse_add("نبهني إذا إجاني إيميل") is None  # no sender, no rule
    assert parse_add("شو أخبارك") is None


def test_matching_is_normalised_substring():
    assert matches("علي", "", "علي وكاف <ali@x.com>", "مرحبا")
    assert matches("ali", "", "Ali Wakkaf <ali@x.com>", "مرحبا")  # latin pattern, latin sender
    assert matches("manager@corp.com", "", "The Manager <manager@corp.com>", "hi")
    assert matches("مديري", "فاتورة", "مديري <m@x.com>", "فاتورة الشهر")
    assert not matches("مديري", "فاتورة", "مديري <m@x.com>", "سلامات")  # subject rule not met
    assert not matches("سامر", "", "علي <a@x.com>", "فاتورة")


async def test_add_list_cancel_flow():
    clock = [1000.0]
    mr = MailRules(MailRuleStore(), clock=lambda: clock[0])
    out = await mr.try_handle(7, "نبهني إذا إجاني إيميل من مديري وعنوانه فيه فاتورة")
    assert "من «مديري»" in out and "«فاتورة»" in out and "مو مربوط" in out  # no fetcher: honest note, still saved
    lst = await mr.try_handle(7, "شو تنبيهات الإيميل؟")
    assert "مديري" in lst and "فاتورة" in lst
    assert (await mr.try_handle(7, "الغي تنبيه الإيميل من مديري")).startswith("ألغيت")
    assert "ما في تنبيهات بريد شغالة" in (await mr.try_handle(7, "شو تنبيهات الإيميل"))
    assert (await mr.try_handle(7, "الغي تنبيهات الإيميل")) == "ما في تنبيهات بريد شغالة أصلا."
    assert (await mr.try_handle(7, "نبهني إذا وصل الذهب 5000")) is None  # price alerts stay with Alerts
    assert await mr.try_handle(7, "مرحبا") is None


async def test_per_chat_isolation():
    mr = MailRules(MailRuleStore())
    await mr.try_handle(7, "نبهني إذا إجاني إيميل من أحمد")
    assert "أحمد" not in await mr.try_handle(8, "شو تنبيهات الإيميل")


async def test_poll_alerts_once_and_advances_watermark():
    sent = []

    async def send(c, t):
        sent.append((c, t))

    msgs = [
        {"id": "m1", "from": "مديري <boss@corp.com>", "subject": "فاتورة الشهر", "ts": 900.0},
        {"id": "m2", "from": "صديق <f@x.com>", "subject": "سهرة", "ts": 950.0},
    ]

    async def fetcher(chat_id, after):
        return [m for m in msgs if m["ts"] > after]

    clock = [1000.0]
    mr = MailRules(MailRuleStore(), fetcher=fetcher, clock=lambda: clock[0])
    await mr.try_handle(7, "نبهني إذا إجاني إيميل من مديري")
    assert await mr.poll_once(send) == 1
    assert "مديري" in sent[0][1] and "فاتورة الشهر" in sent[0][1]
    assert await mr.poll_once(send) == 0  # watermark + fired set: no repeat
    msgs.append({"id": "m3", "from": "مديري <boss@corp.com>", "subject": "ثانية", "ts": 1100.0})
    assert await mr.poll_once(send) == 1  # only the new one
    assert "ثانية" in sent[1][1]


async def test_poll_first_lookback_and_fetch_failure():
    async def send(c, t):
        pass

    seen_after = []

    async def fetcher(chat_id, after):
        seen_after.append(after)
        return []

    clock = [10000.0]
    mr = MailRules(MailRuleStore(), fetcher=fetcher, clock=lambda: clock[0])
    await mr.try_handle(7, "نبهني إذا إجاني إيميل من أحمد")
    await mr.poll_once(send)
    assert seen_after == [10000.0 - 86400]  # first poll looks back one day

    async def broken(chat_id, after):
        raise OSError("gmail down")
    mr2 = MailRules(MailRuleStore(), fetcher=broken, clock=lambda: clock[0])
    await mr2.try_handle(7, "نبهني إذا إجاني إيميل من أحمد")
    assert await mr2.poll_once(send) == 0  # fetch failure: quiet, retried next pass


async def test_gmail_recent_adapter():
    import app.gmail as gm

    calls = []

    async def fake_get(url, access, params):
        calls.append((url, params))
        if url.endswith("/messages"):
            return 200, {"messages": [{"id": "m1"}, {"id": "m2"}]}
        if url.endswith("/m1"):
            return 200, {"internalDate": "1700000000000",
                         "payload": {"headers": [{"name": "From", "value": "Boss <b@x.com>"},
                                                 {"name": "Subject", "value": "hello"}]}}
        return 200, {"internalDate": "1700000060000",
                     "payload": {"headers": [{"name": "From", "value": "Shop <s@y.com>"},
                                             {"name": "Subject", "value": "عرض"}]}}

    orig = gm._get
    gm._get = fake_get
    try:
        mail = gm.GoogleMail.__new__(gm.GoogleMail)  # skip OAuth plumbing; stub what recent() touches
        async def fresh(chat_id): return "tok"
        mail._fresh_access = fresh
        recs = await mail.recent(7, 1699999000.0)
    finally:
        gm._get = orig
    assert [r["id"] for r in recs] == ["m1", "m2"]
    assert recs[0]["from"] == "Boss <b@x.com>" and recs[0]["ts"] == 1700000000.0
    assert calls[0][1]["q"] == "after:1699999000"


async def test_gmail_recent_revoked_drops_tokens():
    import app.gmail as gm

    async def fake_get(url, access, params):
        return 401, {}

    dropped = []
    orig = gm._get
    gm._get = fake_get
    try:
        mail = gm.GoogleMail.__new__(gm.GoogleMail)
        async def fresh(chat_id): return "tok"
        mail._fresh_access = fresh
        mail.store = type("S", (), {"drop": lambda self, cid, svc: dropped.append((cid, svc))})()
        assert await mail.recent(7, 0) == []
        assert dropped == [(7, "gmail")]
    finally:
        gm._get = orig
