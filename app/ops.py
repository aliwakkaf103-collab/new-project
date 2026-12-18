"""Operations: daily backup + tested restore (1.3.4, 17.3.2), health monitor with quiet alerts (6.2), usage report (17.3.1).

Backup uses SQLite's online backup API (safe while the app writes) and tar.gz for the Qdrant folder.
Alerts fire once when a check turns bad and once when it recovers
nothing in between (no noise).
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import re
import shutil
import sqlite3
import tarfile
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

log = logging.getLogger("ops")
TZ = ZoneInfo("Asia/Damascus")
DBS = ("app.db", "mem0_history.db", "prefs.json")

# 2.2.4: warn-before-depletion thresholds per provider, conservative estimates of the free daily limits
# (checked 9 كانون الأول 2026: OpenRouter :free ~50/day, Gemini flash ~1500/day, Groq ~1000+/day by model;
#  gemini-4-hydrogen joined the chain 9 كانون الأول — its free daily limit is unpublished (shown per project
#  in AI Studio only), so the shared gemini counter keeps the conservative 1000 warn threshold;
# limits shift every few weeks, so these aim low on purpose). The counter is per boot, so after a restart
# it under-counts the real day and the alert fires early, never late.
PROVIDER_WARN = {"openrouter": 40, "gemini": 1000, "groq": 800}


def backup_data(data_dir: str | Path, keep: int = 7, now: datetime | None = None) -> Path:
    data, now = Path(data_dir), now or datetime.now(TZ)
    dest = data / "backups" / now.strftime("%Y-%m-%d")
    tmp = dest.with_suffix(".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    for name in DBS:
        src = data / name
        if not src.exists():
            continue
        if name.endswith(".db"):
            a, b = sqlite3.connect(str(src)), sqlite3.connect(str(tmp / name))
            try:
                a.backup(b)
            finally:
                a.close()
                b.close()
        else:
            shutil.copy2(src, tmp / name)
    q = data / "qdrant"
    if q.is_dir():
        with tarfile.open(tmp / "qdrant.tar.gz", "w:gz") as t:
            t.add(q, arcname="qdrant")
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    olds = sorted(p for p in (data / "backups").iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name))
    for old in olds[:-keep]:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def latest_backup(data_dir: str | Path) -> Path | None:
    root = Path(data_dir) / "backups"
    if not root.is_dir():
        return None
    ds = sorted(p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name))
    return ds[-1] if ds else None


def _safe_backup_members(archive: tarfile.TarFile, data: Path) -> list[tarfile.TarInfo]:
    """Validate archive members before extraction on every supported Python version."""
    root = data.resolve()
    members = []
    for member in archive.getmembers():
        name = PurePosixPath(member.name)
        if name.is_absolute() or ".." in name.parts:
            raise ValueError(f"unsafe path in backup archive: {member.name}")
        if not (member.isfile() or member.isdir()):
            raise ValueError(f"unsupported file type in backup archive: {member.name}")
        target = (data / Path(*name.parts)).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"backup archive escapes destination: {member.name}") from exc
        members.append(member)
    return members


def _extract_backup_archive(archive: tarfile.TarFile, data: Path) -> None:
    """Use Python's data filter when available, with a validated legacy fallback."""
    members = _safe_backup_members(archive, data)
    if "filter" in inspect.signature(archive.extractall).parameters:
        archive.extractall(data, members=members, filter="data")
    else:
        # Python 3.10/3.11 has no extraction filter. The validation above rejects
        # traversal, absolute paths, links, devices, and other special members.
        archive.extractall(data, members=members)


def restore_backup(backup: str | Path, data_dir: str | Path) -> list[str]:
    """Copy a backup over the live data (run with the app stopped). Returns restored file names."""
    b, data = Path(backup), Path(data_dir)
    out = []
    for name in DBS:
        if (b / name).exists():
            for side in (data / f"{name}-wal", data / f"{name}-shm"):  # WAL: a stale sidecar would replay onto the restored file
                side.unlink(missing_ok=True)
            shutil.copy2(b / name, data / name)
            out.append(name)
    if (b / "qdrant.tar.gz").exists():
        shutil.rmtree(data / "qdrant", ignore_errors=True)
        with tarfile.open(b / "qdrant.tar.gz") as t:
            _extract_backup_archive(t, data)
        out.append("qdrant")
    return out


def disk_free_pct(path: str | Path) -> float:
    u = shutil.disk_usage(str(path))
    return 100.0 * u.free / u.total


class Health:
    """checks() -> list[(name, ok, detail)]. Alerts only on transitions."""

    def __init__(self, router, data_dir: str, chat_ids: list[int], backup_hour: int = 3,
                 clock=lambda: datetime.now(TZ), disk_fn=disk_free_pct, backup_fn=backup_data, list_fn=None):
        self.router, self.data_dir, self.chat_ids = router, data_dir, chat_ids
        self.backup_hour, self.clock, self.disk_fn, self.backup_fn = backup_hour, clock, disk_fn, backup_fn
        if list_fn is None:
            from app.linkguard import refresh_blocklist
            list_fn = refresh_blocklist
        self.list_fn = list_fn  # 7.2.3: phishing-host list, refreshed on the same daily tick
        self.last_list_error = ""
        self._bad: dict[str, str] = {}
        self.last_backup_error = ""

    def checks(self) -> list[tuple[str, bool, str]]:
        out = []
        n = len(self.router.available("fast"))
        out.append(("النماذج", n > 0, f"{n} نموذج بالسلسلة" if n else "ما في أي مزود نماذج مفعّل"))
        streak = getattr(self.router, "fail_streak", 0)
        out.append(("الردود", streak < 3, "كل المزودين فشلوا آخر " + str(streak) + " طلبات" if streak >= 3 else "طبيعية"))
        try:
            free = self.disk_fn(self.data_dir)
            out.append(("التخزين", free > 10, f"فاضي {free:.0f}%"))
        except Exception:
            out.append(("التخزين", False, "ما قدرت أقرأ مساحة التخزين"))
        lb = latest_backup(self.data_dir)
        age_ok = bool(lb) and (self.clock().date() - datetime.strptime(lb.name, "%Y-%m-%d").date()) <= timedelta(days=1)
        from app.linkguard import BLOCKLIST_MAX_AGE_DAYS, blocklist_age_days
        bpath = Path(self.data_dir) / "link_blocklist.txt"
        age = blocklist_age_days(bpath, self.clock().timestamp())
        if age is None:
            out.append(("قائمة التصيّد", True, "لسا ما نزّلت أول قائمة"))  # fine until the first daily run
        else:
            fresh = age <= BLOCKLIST_MAX_AGE_DAYS and not self.last_list_error
            out.append(("قائمة التصيّد", fresh,
                        f"عمرها {int(age)} يوم" if fresh else f"قديمة ({int(age)} يوم) أو فشل التحديث: {self.last_list_error or 'غير معروف'}"))
        used_by: dict[str, int] = {}
        for k, v in (getattr(self.router, "usage_calls", {}) or {}).items():
            used_by[k.split(":", 1)[0]] = used_by.get(k.split(":", 1)[0], 0) + v
        provs = {getattr(c, "key", "").split(":", 1)[0]
                 for chain in (getattr(self.router, "chains", {}) or {}).values() for c in chain}
        for prov in sorted(provs & set(PROVIDER_WARN)):
            used, lim = used_by.get(prov, 0), PROVIDER_WARN[prov]
            out.append((f"حصة {prov}", used < lim,
                        f"{used} طلب منذ آخر تشغيل (حد التحذير {lim})" if used < lim
                        else f"{used}/{lim} طلب منذ آخر تشغيل — السلسلة بتتحول تلقائيا للمزودين الباقيين"))
        if self.last_backup_error:
            out.append(("النسخ الاحتياطي", False, "فشل: " + self.last_backup_error))
        else:
            # no backup yet is fine until the first nightly run has had a chance
            out.append(("النسخ الاحتياطي", age_ok or lb is None, f"آخر نسخة {lb.name}" if lb else "لسا ما صار أول نسخ"))
        return out

    def transitions(self) -> list[str]:
        msgs = []
        for name, ok, detail in self.checks():
            if not ok and name not in self._bad:
                self._bad[name] = detail
                msgs.append(f"⚠️ مشكلة: {name}. {detail}")
            elif ok and name in self._bad:
                self._bad.pop(name)
                msgs.append(f"✅ رجع طبيعي: {name}. {detail}")
        return msgs

    def report(self) -> str:
        rows = [f"{'✅' if ok else '⚠️'} {n}: {d}" for n, ok, d in self.checks()]
        st = self.router.stats()
        calls, toks, fails = st["calls"], st["tokens"], st["failures"]
        lines = [f"- {k}: {v} طلب، {toks.get(k, 0)} توكن، {fails.get(k, 0)} فشل" for k, v in sorted(calls.items(), key=lambda x: -x[1])]
        use = "\n".join(lines) or "- لسا ما في استهلاك"
        return "حالة النظام:\n" + "\n".join(rows) + "\n\nالاستهلاك منذ آخر تشغيل:\n" + use + "\n\nالتكلفة: 0$ (كل المزودين مجانيين، وما في أي دفع تلقائي)."

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if re.search(r"^(/health|/usage|حالة\s*(النظام|الخدمات)|صحة\s*النظام|شو\s*(حالة|وضع)\s*(النظام|البوت)|الاستهلاك|استهلاكك|كم\s*استهلكت)\s*[؟?]*$", text.strip(), re.I):
            return self.report()
        return None

    async def run_backup_if_due(self, send, last_day: list[str]) -> None:
        now = self.clock()
        day = now.strftime("%Y-%m-%d")
        if now.hour >= self.backup_hour and last_day[0] != day:
            last_day[0] = day
            try:  # 6.1.3: three attempts with backoff (5s, 25s) before declaring the night failed
                from app.retry import with_backoff
                await with_backoff(lambda: asyncio.to_thread(self.backup_fn, self.data_dir),
                                   tries=3, base_s=5, factor=5)
                self.last_backup_error = ""
            except Exception as e:
                self.last_backup_error = type(e).__name__
                log.error("backup failed: %s", type(e).__name__)
            try:  # 7.2.3: refresh the phishing-host list; a failure keeps yesterday's file
                await asyncio.to_thread(self.list_fn, Path(self.data_dir) / "link_blocklist.txt")
                self.last_list_error = ""
            except Exception as e:
                self.last_list_error = type(e).__name__
                log.error("blocklist refresh failed: %s", type(e).__name__)

    async def run_forever(self, send, interval: float = 300.0) -> None:
        last_day = [""]
        lb = latest_backup(self.data_dir)
        if lb:
            last_day[0] = lb.name
        while True:
            try:
                await self.run_backup_if_due(send, last_day)
                for m in self.transitions():
                    for cid in self.chat_ids:
                        await send(cid, m)
            except Exception as e:
                log.error("health loop error: %s", type(e).__name__)
            await asyncio.sleep(interval)
