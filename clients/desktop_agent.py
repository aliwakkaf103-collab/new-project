#!/usr/bin/env python3
"""Korona desktop agent: outbound-only poller. Pair once with the 6-digit code from the bot, then it polls for
jobs. A job is a script NAME plus arguments; the argv comes from THIS machine's desktop_agent.json, never from the
server, and arguments may not escape the allowed folders. Every job was approved by Ali in the bot first.
desktop_agent.json: {"token_file": ".desktop_token", "folders": ["/home/ali/projects"], "scripts": {"نسخة احتياطية": ["rsync", "-a", "projects/", "backup/"]}}"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.request

POLL = 5
TIMEOUT = 300


def post(server: str, path: str, payload: dict, timeout: int = 30) -> dict:
    req = urllib.request.Request(server.rstrip("/") + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def args_safe(args: list[str], folders: list[str]) -> bool:
    """Arguments stay inside the allowed folders; no absolute paths or traversal outside them."""
    roots = [os.path.realpath(f) for f in folders]
    for a in args:
        if a.startswith("-"):
            continue  # flags carry no paths; argv is fixed locally
        p = os.path.realpath(os.path.expanduser(a))
        if not any(p == r or p.startswith(r + os.sep) for r in roots):
            return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--code", default="")
    ap.add_argument("--name", default=os.uname().nodename)
    ap.add_argument("--config", default="desktop_agent.json")
    a = ap.parse_args()
    cfg = json.load(open(a.config))
    folders, scripts = cfg.get("folders", []), cfg.get("scripts", {})
    token_file = cfg.get("token_file", ".desktop_token")
    if a.code or not os.path.exists(token_file):
        token = secrets.token_urlsafe(24)
        res = post(a.server, "/desktop/pair", {"code": a.code, "name": a.name, "token": token,
                                               "folders": folders, "scripts": scripts})
        device_id = res["device_id"]
        with open(token_file, "w") as f:
            f.write(token + "\n" + device_id)
        os.chmod(token_file, 0o600)
        print(f"paired as {device_id}")
    else:
        token, device_id = open(token_file).read().split()[:2]  # scripts/folders register at first pairing
    print(f"agent up: {device_id}, polling every {POLL}s; scripts: {', '.join(scripts)}")
    while True:
        try:
            job = post(a.server, "/desktop/poll", {"device_id": device_id, "token": token}).get("job")
        except Exception as e:
            print(f"poll failed: {type(e).__name__}; retrying")
            time.sleep(POLL * 2)
            continue
        if job:
            name, args = job["script"], job.get("args", [])
            argv = scripts.get(name)
            if not argv or not args_safe(args, folders):
                post(a.server, "/desktop/result", {"device_id": device_id, "token": token, "id": job["id"],
                                                   "ok": False, "output": "refused: unknown script or unsafe args"})
            else:
                try:
                    r = subprocess.run(argv + args, capture_output=True, text=True, timeout=TIMEOUT)
                    out = ((r.stdout or "") + (r.stderr or ""))[-2800:]
                    post(a.server, "/desktop/result", {"device_id": device_id, "token": token, "id": job["id"],
                                                       "ok": r.returncode == 0, "output": out})
                except Exception as e:
                    post(a.server, "/desktop/result", {"device_id": device_id, "token": token, "id": job["id"],
                                                       "ok": False, "output": type(e).__name__})
        time.sleep(POLL)


if __name__ == "__main__":
    sys.exit(main())
