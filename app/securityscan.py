"""Security self-audit (library catalog batch 10: pip-audit for dependency CVEs + bandit for code).
Owner only: «افحص الأمان» runs pip-audit over requirements.txt (queries the public OSV database, network)
and bandit over app/ (static, no network), then a short honest summary: counts by severity and the top
findings with their fix hint. Never auto-fixes; results are data. Runs bounded (90s) in a thread."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
from pathlib import Path

log = logging.getLogger("securityscan")
SCAN_RE = re.compile(r"^(افحص|افحصي|فحص)\s*(ال)?(أمان|ثغرات|سيكيورتي)|ثغرات المشروع", re.I)
TIMEOUT = 90


def _pip_audit(req_path: str) -> dict:
    try:
        p = subprocess.run(["pip-audit", "-r", req_path, "-f", "json", "--progress-spinner", "off"],
                           capture_output=True, text=True, timeout=TIMEOUT)
        data = json.loads(p.stdout or "{}")
        deps = data.get("dependencies", [])
        vulns = [{"name": d["name"], "version": d["version"], "id": v.get("id", ""), "fix": ",".join(v.get("fix_versions", []))}
                 for d in deps for v in d.get("vulns", [])]
        return {"ok": True, "vulns": vulns, "error": ""}
    except FileNotFoundError:
        return {"ok": False, "vulns": [], "error": "pip-audit مو مثبتة بالصورة"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "vulns": [], "error": "فحص الثغرات طول أكتر من ٩٠ ثانية"}
    except Exception as e:
        return {"ok": False, "vulns": [], "error": type(e).__name__}


def _bandit(app_dir: str) -> dict:
    try:
        p = subprocess.run(["bandit", "-r", app_dir, "-f", "json", "-q"],
                           capture_output=True, text=True, timeout=TIMEOUT)
        data = json.loads(p.stdout or "{}")
        res = data.get("results", [])
        sev = {}
        for r in res:
            sev[r.get("issue_severity", "?")] = sev.get(r.get("issue_severity", "?"), 0) + 1
        top = [f"{r.get('filename','').split('/')[-1]}:{r.get('line_number','')} {r.get('issue_text','')[:80]}" for r in res[:5]]
        return {"ok": True, "count": len(res), "sev": sev, "top": top, "error": ""}
    except FileNotFoundError:
        return {"ok": False, "count": 0, "sev": {}, "top": [], "error": "bandit مو مثبتة بالصورة"}
    except Exception as e:
        return {"ok": False, "count": 0, "sev": {}, "top": [], "error": type(e).__name__}


def summarize(audit: dict, code: dict) -> str:
    parts = []
    if audit["ok"]:
        n = len(audit["vulns"])
        if n:
            lines = "\n".join(f"- {v['name']} {v['version']}: {v['id']}" + (f" (الإصلاح بالترقية إلى {v['fix']})" if v["fix"] else "") for v in audit["vulns"][:8])
            parts.append(f"ثغرات الحزم (pip-audit/OSV): {n} ثغرة:\n{lines}")
        else:
            parts.append("ثغرات الحزم (pip-audit/OSV): ما في ثغرات معروفة بالاعتماديات الحالية.")
    else:
        parts.append(f"فحص الحزم ما اشتغل: {audit['error']}.")
    if code["ok"]:
        if code["count"]:
            sev = ", ".join(f"{k}: {v}" for k, v in sorted(code["sev"].items()))
            parts.append(f"فحص الكود (bandit): {code['count']} ملاحظة ({sev}). أبرزها:\n" + "\n".join("- " + t for t in code["top"]))
        else:
            parts.append("فحص الكود (bandit): نظيف، بلا ملاحظات.")
    else:
        parts.append(f"فحص الكود ما اشتغل: {code['error']}.")
    parts.append("هاد تقرير آلي: بقرّب الصورة بس ما بيغني عن مراجعة حقيقية، وما غيّرت ولا شي.")
    return "\n\n".join(parts)


class SecurityScanSkill:
    def __init__(self, is_owner, root: str | Path = ".", audit=_pip_audit, code=_bandit):
        self.is_owner, self.root = is_owner, Path(root)
        self._audit, self._code = audit, code

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        if not SCAN_RE.search(text.strip()):
            return None
        if not self.is_owner(chat_id):
            return None  # whitelist replies for friends; no internals leak
        audit, code = await asyncio.gather(
            asyncio.to_thread(self._audit, str(self.root / "requirements.txt")),
            asyncio.to_thread(self._code, str(self.root / "app")))
        return summarize(audit, code)
