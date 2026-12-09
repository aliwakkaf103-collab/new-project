"""Remember each chat's manual model pick (/model llama) across restarts and redeploys.
Local JSON file first (survives restarts), plus a Cloudflare D1 mirror when the durable store is active (survives redeploys on
Railway's temporary disk). Never raises: a failed write only means the pick may need repeating after the next redeploy.
Stores the alias text only, never keys. Per chat id."""
from __future__ import annotations

import asyncio
import json
import logging
import os

log = logging.getLogger("pinstore")


class PinStore:
    def __init__(self, path: str, d1=None):
        self.path, self.d1 = path, d1  # d1: a D1Log (has _exec and _ready) or None
        self._d: dict[str, str] = {}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self._d = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            pass

    def load_into(self, pinned: dict[int, str]) -> int:
        n = 0
        for k, v in self._d.items():
            try:
                pinned.setdefault(int(k), v)
                n += 1
            except ValueError:
                continue
        return n

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._d, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("pin save failed: %s", type(e).__name__)

    def _mirror(self, sql: str, params: list) -> None:
        if self.d1 is None or not getattr(self.d1, "_ready", False):
            return
        try:
            task = asyncio.get_running_loop().create_task(self.d1._exec(sql, params))
        except RuntimeError:
            return  # sync caller: local file already has it
        task.add_done_callback(lambda t: None if t.cancelled() or t.exception() is None
                               else log.error("d1 pin write failed: %s", type(t.exception()).__name__))

    def set(self, chat_id: int, alias: str) -> None:
        self._d[str(chat_id)] = alias
        self._save()
        self._mirror("INSERT INTO model_pins(chat_id, alias) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET alias=excluded.alias", [chat_id, alias])

    def clear(self, chat_id: int) -> None:
        if self._d.pop(str(chat_id), None) is not None:
            self._save()
        self._mirror("DELETE FROM model_pins WHERE chat_id=?", [chat_id])

    async def restore_from_d1(self, pinned: dict[int, str]) -> int:
        """After a redeploy the local file is gone: pull the durable copy (local picks made since boot win)."""
        if self.d1 is None or not getattr(self.d1, "_ready", False):
            return 0
        await self.d1._exec("CREATE TABLE IF NOT EXISTS model_pins(chat_id INTEGER PRIMARY KEY, alias TEXT)", [])
        n = 0
        for r in await self.d1._exec("SELECT chat_id, alias FROM model_pins", []):
            if r.get("chat_id") not in pinned and r.get("alias"):
                pinned[int(r["chat_id"])] = str(r["alias"])
                self._d[str(r["chat_id"])] = str(r["alias"])
                n += 1
        if n:
            self._save()
        return n
