import asyncio

from app.libwatch import LibWatch, LibWatchLoop, LibWatchSkill, newer, parse_requirements


def test_parse_requirements():
    reqs = parse_requirements("fastapi>=0.115\n# comment\nhttpx\n-r other.txt\ngit+https://x\nuvicorn[standard]>=0.30\n")
    names = [n for n, _ in reqs]
    assert ("fastapi", "0.115") in reqs and ("httpx", "") in reqs and ("uvicorn[standard]", "0.30") in reqs
    assert not any(n.startswith(("-", "git+")) for n in names)


def test_newer_compare():
    assert newer("0.30", "0.115") is False
    assert newer("1.0", "0.115") and newer("0.115.1", "0.115")
    assert newer("0.115", "") is False


async def test_outdated_and_report(tmp_path):
    (tmp_path / "requirements.txt").write_text("fastapi>=0.115\nhttpx>=0.27\n")
    fake = {"fastapi": "0.200", "httpx": "0.27"}

    async def fetch(name): return fake.get(name)
    w = LibWatch(tmp_path / "requirements.txt", fetch=fetch)
    out = await w.outdated()
    assert out == [("fastapi", "0.115", "0.200")]
    rep = await w.report()
    assert "fastapi" in rep and "0.200" in rep and "httpx" not in rep


async def test_report_all_current(tmp_path):
    (tmp_path / "requirements.txt").write_text("fastapi>=0.115\n")

    async def fetch(name): return "0.115"
    rep = await LibWatch(tmp_path / "requirements.txt", fetch=fetch).report()
    assert "آخر إصدار" in rep


async def test_skill_owner_only():
    class W:
        async def report(self): return "تقرير"
    s = LibWatchSkill(lambda cid: cid == 1, W())
    assert await s.try_handle(2, "تحديثات المكتبات") is None
    assert await s.try_handle(1, "شو عندك") is None
    assert await s.try_handle(1, "تحديثات المكتبات") == "تقرير"


async def test_monthly_loop_sends_once_when_due(tmp_path):
    class W:
        async def outdated(self): return [("fastapi", "0.1", "0.2")]
        async def report(self): return "في تحديثات"
    sent = []
    loop = LibWatchLoop(W(), tmp_path / "last.txt", owner_id=7)
    async def send(chat_id, text): sent.append((chat_id, text))
    task = asyncio.create_task(loop.run_forever(send))
    await asyncio.sleep(0.05)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert sent == [(7, "في تحديثات")] and not loop._due()
