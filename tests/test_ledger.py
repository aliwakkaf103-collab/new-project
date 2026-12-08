import asyncio
from datetime import date, datetime
from types import SimpleNamespace as NS

from openpyxl import load_workbook

from app.ledger import Fix, Ledger, LedgerStore, Receipt, build_xlsx, month_from_text, safe_cell
from bots.telegram_bot import build_router

A, B = 1, 2
NOW = datetime(2026, 12, 7, 12, 0).timestamp()


class LR:
    def __init__(self, receipt, fix=None):
        self.receipt, self.fix = receipt, fix

    async def complete_structured(self, msgs, model, kind="fast", **k):
        return self.receipt if model is Receipt else self.fix


def mk(tmp_path, receipt=None, fix=None):
    r = receipt or Receipt(is_receipt=True, merchant="سوبرماركت الشام", date_iso="2026-12-05", amount=45.5, currency="usd", category="food")
    return Ledger(LedgerStore(":memory:"), LR(r, fix), str(tmp_path), clock=lambda: NOW)


async def test_opt_in_required_then_confirm_saves_only_after_yes(tmp_path):
    led = mk(tmp_path)
    assert await led.offer(A, "إيصال") == ""  # not opted in: nothing read
    assert "فعّلت" in await led.try_handle(A, "فعّل دفتر الإيصالات")
    assert await led.offer(B, "إيصال") == ""  # per user
    o = await led.offer(A, "سوبرماركت الشام 45.5")
    assert "45.5 USD" in o and "إيه" in o
    assert led.store.month(A, "2026-12") == []  # nothing saved yet
    assert "انحفظ" in await led.try_handle(A, "إيه")
    assert led.store.month(A, "2026-12") == [("2026-12-05", "سوبرماركت الشام", "food", 45.5, "USD")]
    assert led.store.month(B, "2026-12") == []


async def test_correction_then_confirm_and_no_discards(tmp_path):
    led = mk(tmp_path, fix=Fix(amount=54.5, merchant="مخبز"))
    await led.try_handle(A, "فعّل دفتر الإيصالات")
    await led.offer(A, "x")
    assert "54.5" in await led.try_handle(A, "المبلغ 54.5 والتاجر مخبز")
    await led.try_handle(A, "إيه")
    assert led.store.month(A, "2026-12")[0][1:] == ("مخبز", "food", 54.5, "USD")
    await led.offer(A, "x")
    assert "ما حفظته" in await led.try_handle(A, "لا")
    assert len(led.store.month(A, "2026-12")) == 1


async def test_duplicates_unknown_currency_non_receipts_and_ttl(tmp_path):
    led = mk(tmp_path)
    await led.try_handle(A, "فعّل دفتر الإيصالات")
    await led.offer(A, "x")
    await led.try_handle(A, "إيه")
    await led.offer(A, "x")
    assert "مسجل قبل" in await led.try_handle(A, "إيه")
    led.router.receipt = Receipt(is_receipt=True, merchant="م", amount=10, currency="")
    assert "عملة غير واضحة" in await led.offer(A, "x")
    assert "العملة" in await led.try_handle(A, "إيه")
    led.router.receipt = Receipt(is_receipt=False)
    assert await led.offer(A, "صورة قطة") == ""
    led.router.receipt = Receipt(is_receipt=True, amount=-5, currency="USD")
    assert await led.offer(A, "x") == ""
    led.router.receipt = Receipt(is_receipt=True, merchant="م", amount=3, currency="USD")
    await led.offer(A, "x")
    led.clock = lambda: NOW + 4000
    assert await led.try_handle(A, "إيه") is None  # expired confirmation


async def test_export_xlsx_has_totals_per_currency_and_neutralises_formulas(tmp_path):
    led = mk(tmp_path)
    await led.try_handle(A, "فعّل دفتر الإيصالات")
    for merchant, amt, cur in (("=HYPERLINK(\"http://x\")", 10, "USD"), ("محل", 20, "USD"), ("سوري", 5000, "SYP")):
        led.router.receipt = Receipt(is_receipt=True, merchant=merchant, date_iso="2026-12-02", amount=amt, currency=cur)
        await led.offer(A, "x")
        await led.try_handle(A, "إيه")
    msg = await led.try_handle(A, "ملف المصاريف لشهر كانون الأول")
    assert "3 إيصال" in msg and "30.00 USD" in msg and "5,000.00 SYP" in msg
    f = led.take_file(A)
    wb = load_workbook(f)
    ws = wb.active
    assert ws["A1"].value == "التاريخ" and ws["D6"].value.startswith("=SUMIF") and ws["D7"].value.startswith("=SUMIF")
    assert not str(ws["B2"].value).startswith("=")
    assert led.take_file(A) is None and led.take_file(B) is None
    assert "ما في إيصالات" in await led.try_handle(A, "ملف المصاريف لشهر 2026-01")
    assert "شلت" in await led.try_handle(A, "احذف آخر إيصال")


def test_month_parsing_and_safe_cell():
    t = date(2026, 12, 7)
    assert month_from_text("مصاريف", t) == "2026-12"
    assert month_from_text("الشهر الماضي", t) == "2026-11"
    assert month_from_text("مصاريف تشرين الثاني", t) == "2026-11"
    assert month_from_text("كانون الثاني", t) == "2026-01"
    assert month_from_text("الشهر الماضي", date(2026, 1, 3)) == "2025-12"
    assert safe_cell("=1+1") == "'=1+1" and safe_cell("@x") == "'@x" and safe_cell(5) == 5
    build_xlsx([], "2026-12", __import__("pathlib").Path("/tmp/empty_ledger.xlsx"))


async def test_file_handler_reads_receipt_and_offers_when_opted_in(tmp_path):
    led = mk(tmp_path)
    await led.try_handle(A, "فعّل دفتر الإيصالات")
    sent, seen_caps = [], []

    class Docs:
        async def read(self, data, name, mime, caption, chat_id=None):
            seen_caps.append(caption)
            return "إيصال سوبرماركت"

    class Bot:
        async def download(self, f):
            import io
            return io.BytesIO(b"img")

        async def send_chat_action(self, *a, **k):
            pass

    class Msg(NS):
        async def answer(self, t, **k):
            sent.append(t)

    r = build_router(NS(), [1], docs=Docs(), ledger=led)
    h = next(x for x in r.message.handlers if x.callback.__name__ == "on_file").callback
    m = Msg(bot=Bot(), chat=NS(id=A), caption=None, document=None, photo=[NS(file_size=10)], from_user=None)
    await asyncio.wait_for(h(m), 5)
    assert "اذكر بوضوح" in seen_caps[0] and any("أضيفه لدفتر" in s for s in sent)
    sent.clear()
    m2 = Msg(bot=Bot(), chat=NS(id=B), caption=None, document=None, photo=[NS(file_size=10)], from_user=None)
    await h(m2)
    assert "اذكر بوضوح" not in seen_caps[-1] and not any("دفتر" in s for s in sent)
