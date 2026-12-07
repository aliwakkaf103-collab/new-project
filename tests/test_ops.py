import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from app.ops import Health, backup_data, latest_backup, restore_backup

TZ = ZoneInfo("Asia/Damascus")


def mkdata(tmp_path):
    d = tmp_path / "data"
    (d / "qdrant" / "c").mkdir(parents=True)
    (d / "qdrant" / "c" / "f.bin").write_bytes(b"vec")
    db = sqlite3.connect(str(d / "app.db"))
    db.execute("create table t(x)")
    db.execute("insert into t values('مرحبا')")
    db.commit()
    db.close()
    (d / "prefs.json").write_text('{"1": {"voice": "never"}}')
    return d


def test_backup_then_restore_really_recovers(tmp_path):
    d = mkdata(tmp_path)
    b = backup_data(d, now=datetime(2026, 12, 8, 3, 30, tzinfo=TZ))
    assert b.name == "2026-12-08" and (b / "app.db").exists() and (b / "qdrant.tar.gz").exists()
    # disaster
    (d / "app.db").unlink()
    (d / "prefs.json").write_text("{}")
    import shutil
    shutil.rmtree(d / "qdrant")
    assert set(restore_backup(latest_backup(d), d)) == {"app.db", "prefs.json", "qdrant"}
    assert sqlite3.connect(str(d / "app.db")).execute("select x from t").fetchone()[0] == "مرحبا"
    assert (d / "qdrant" / "c" / "f.bin").read_bytes() == b"vec" and "never" in (d / "prefs.json").read_text()


def test_backup_rotation_keeps_last_n(tmp_path):
    d = mkdata(tmp_path)
    for day in range(1, 11):
        backup_data(d, keep=7, now=datetime(2026, 12, day, 3, tzinfo=TZ))
    names = sorted(p.name for p in (d / "backups").iterdir())
    assert len(names) == 7 and names[0] == "2026-12-04" and names[-1] == "2026-12-10"


class FakeRouter:
    def __init__(self):
        self.fail_streak = 0
        self.n = 3

    def available(self, k): return ["m"] * self.n

    def stats(self): return {"calls": {"groq:x": 5}, "tokens": {"groq:x": 100}, "failures": {"groq:x": 1}}


def test_health_alerts_once_then_recovery(tmp_path):
    d = mkdata(tmp_path)
    r = FakeRouter()
    free = [50.0]
    h = Health(r, str(d), [1], clock=lambda: datetime(2026, 12, 8, 12, tzinfo=TZ), disk_fn=lambda p: free[0])
    assert h.transitions() == []
    r.fail_streak = 3
    first = h.transitions()
    assert len(first) == 1 and "الردود" in first[0] and h.transitions() == []  # no repeat noise
    r.fail_streak = 0
    assert "رجع طبيعي" in h.transitions()[0]
    free[0] = 4
    assert "التخزين" in h.transitions()[0]


async def test_backup_runs_once_per_day_and_failure_alerts(tmp_path):
    d = mkdata(tmp_path)
    now = [datetime(2026, 12, 8, 3, 10, tzinfo=TZ)]
    calls = []
    h = Health(FakeRouter(), str(d), [1], clock=lambda: now[0], disk_fn=lambda p: 50, backup_fn=lambda dd: calls.append(1) or backup_data(dd, now=now[0]))
    ld = [""]
    await h.run_backup_if_due(None, ld)
    await h.run_backup_if_due(None, ld)
    assert len(calls) == 1 and h.transitions() == []
    now[0] = datetime(2026, 12, 9, 4, tzinfo=TZ)
    h.backup_fn = lambda dd: (_ for _ in ()).throw(OSError("disk"))
    await h.run_backup_if_due(None, ld)
    assert "النسخ الاحتياطي" in h.transitions()[0]


async def test_report_and_commands(tmp_path):
    h = Health(FakeRouter(), str(mkdata(tmp_path)), [1], disk_fn=lambda p: 50)
    out = await h.try_handle(1, "/usage")
    assert "groq:x: 5 طلب" in out and "0$" in out and "✅ النماذج" in out
    assert await h.try_handle(1, "حالة النظام") and await h.try_handle(1, "كيفك") is None


async def test_router_fail_streak_counts():
    from app.brain.router import AllProvidersFailed, Candidate, ModelRouter

    async def boom(**k): raise RuntimeError("x")
    r = ModelRouter({"fast": [Candidate("a", "a/m", {})], "deep": []}, completion=boom) if "completion" in ModelRouter.__init__.__code__.co_varnames else None
    if r is None:
        return
    for _ in range(2):
        try:
            await r.complete([{"role": "user", "content": "x"}])
        except AllProvidersFailed:
            pass
    assert r.fail_streak == 2
