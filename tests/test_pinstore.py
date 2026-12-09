import json

from app.brain.assistant import Assistant
from app.pinstore import PinStore
from tests.test_picker import mk


class FakeD1:
    def __init__(self, rows=None):
        self._ready, self.rows, self.sql = True, rows or [], []

    async def _exec(self, sql, params):
        self.sql.append((sql.split("(")[0].strip()[:30], params))
        return self.rows if sql.startswith("SELECT") else []


def test_pick_survives_restart(tmp_path):
    p = str(tmp_path / "pins.json")
    s = PinStore(p)
    s.set(1, "llama")
    s.set(2, "gpt")
    s.clear(2)
    pinned = {}
    assert PinStore(p).load_into(pinned) == 1 and pinned == {1: "llama"}
    assert json.load(open(p)) == {"1": "llama"}


def test_corrupt_file_is_ignored(tmp_path):
    p = tmp_path / "pins.json"
    p.write_text("{not json")
    pinned = {}
    assert PinStore(str(p)).load_into(pinned) == 0 and pinned == {}


async def test_assistant_saves_and_clears_pick(tmp_path):
    r, _ = mk()
    a = Assistant(r, "s")
    a.pins = PinStore(str(tmp_path / "p.json"))
    assert "حتى بعد إعادة التشغيل" in await a.reply(5, "/model llama")
    again = {}
    PinStore(str(tmp_path / "p.json")).load_into(again)
    assert again == {5: "llama"}
    await a.reply(5, "/model auto")
    again = {}
    PinStore(str(tmp_path / "p.json")).load_into(again)
    assert again == {}


async def test_unknown_model_is_not_saved(tmp_path):
    r, _ = mk()
    a = Assistant(r, "s")
    a.pins = PinStore(str(tmp_path / "p.json"))
    await a.reply(5, "/model claude")
    assert a.pinned == {} and a.pins._d == {}


async def test_redeploy_restores_from_d1_without_overriding_newer_local(tmp_path):
    d1 = FakeD1([{"chat_id": 1, "alias": "llama"}, {"chat_id": 2, "alias": "gpt"}])
    s = PinStore(str(tmp_path / "p.json"), d1)
    pinned = {2: "gemini"}  # chosen since boot: wins
    assert await s.restore_from_d1(pinned) == 1
    assert pinned == {1: "llama", 2: "gemini"}
    again = {}
    PinStore(str(tmp_path / "p.json")).load_into(again)
    assert again == {1: "llama"}


async def test_set_mirrors_to_d1_and_no_d1_is_fine(tmp_path):
    import asyncio
    d1 = FakeD1()
    s = PinStore(str(tmp_path / "p.json"), d1)
    s.set(1, "llama")
    s.clear(1)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert [x[0][:6] for x in d1.sql] == ["INSERT", "DELETE"]
    PinStore(str(tmp_path / "q.json")).set(1, "x")  # no d1: no error
