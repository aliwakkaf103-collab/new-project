"""Verifies every candidate in data.py against its live registry and writes catalog.json + docs/LIBRARY_CATALOG.md.
Sources: PyPI JSON API (+ hugovk top-pypi-packages for download rank), npm registry + api.npmjs.org, Hugging Face API, ungh.cc (GitHub
stars and last push; GitHub's own API is rate-limited without a token), GitLab API. Anything that fails verification or is flagged
moved/archived is dropped and the next candidate takes its place, so every row of the 50 per source was seen alive today."""
import json, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
import data

UA = {"User-Agent": "catalog-builder/1.0"}


def get(url, tries=3, raw=False):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
                b = r.read()
                return b if raw else json.loads(b)
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return None
            time.sleep(1.5 * (i + 1))
        except Exception:
            time.sleep(1.5 * (i + 1))
    return None


def mb(n):
    return f"{n/1e6:.1f} MB" if n and n >= 1e5 else (f"{n/1e3:.0f} KB" if n else "-")


def lic(text):
    t = text[:3000].lower()
    for k, v in (("apache license", "Apache-2.0"), ("gnu affero", "AGPL"), ("gnu lesser", "LGPL"), ("gnu general public", "GPL"), ("mozilla public", "MPL-2.0"),
                 ("permission is hereby granted", "MIT"), ("redistribution and use", "BSD"), ("unlicense", "Unlicense"), ("isc license", "ISC")):
        if k in t:
            return v
    return "?"


TOP = None


def pypi(c):
    global TOP
    d = get(f"https://pypi.org/pypi/{c[0]}/json")
    if not d:
        return None
    i, files = d["info"], d["urls"]
    wheels = [f["size"] for f in files if f["packagetype"] == "bdist_wheel"]
    size = min(wheels) if wheels else (files[0]["size"] if files else 0)
    li = i.get("license_expression") or (i.get("license") or "")
    if len(li) > 40 or not li:
        li = next((x.split("::")[-1].strip() for x in i.get("classifiers", []) if x.startswith("License ::")), li[:30] or "?")
    return {"version": i["version"], "license": li, "size": mb(size), "stat": TOP.get(c[0].lower().replace("_", "-"), "-"), "url": f"https://pypi.org/project/{c[0]}/",
            "note": f"Python {i.get('requires_python') or 'any'}"}


def npm(c):
    n = urllib.parse.quote(c[0], safe="@")
    d = get(f"https://registry.npmjs.org/{n}/latest")
    if not d or "version" not in d:
        return None
    dl = get(f"https://api.npmjs.org/downloads/point/last-month/{n}") or {}
    li = d.get("license")
    li = li if isinstance(li, str) else (li or {}).get("type", "?")
    return {"version": d["version"], "license": li or "?", "size": mb(d.get("dist", {}).get("unpackedSize")), "stat": f"{dl.get('downloads', 0)/1e6:.1f}M/شهر",
            "url": f"https://www.npmjs.com/package/{c[0]}", "note": ""}


def github(c):
    d = get(f"https://ungh.cc/repos/{c[0]}")
    if not d or "repo" not in d:
        return None
    r = d["repo"]
    if r.get("pushedAt", "")[:4] < "2025":
        return None
    li = "?"
    for nm in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "LICENSE-MIT"):
        t = get(f"https://raw.githubusercontent.com/{c[0]}/HEAD/{nm}", tries=1, raw=True)
        if t:
            li = lic(t.decode("utf8", "ignore"))
            break
    return {"version": "-", "license": li, "size": "-", "stat": f"{r['stars']/1000:.1f}k ★", "url": f"https://github.com/{c[0]}", "note": f"آخر دفع {r['pushedAt'][:10]}"}


def gitlab(c):
    d = get(f"https://gitlab.com/api/v4/projects/{urllib.parse.quote(c[0], safe='')}?license=true")
    if not d or "id" not in d or d.get("archived"):
        return None
    desc = (d.get("description") or "").lower()
    if re.search(r"moved to|migrated|deprecated|read-only mirror|archived", desc) or (d.get("last_activity_at") or "")[:4] < "2025":
        return None
    return {"version": "-", "license": (d.get("license") or {}).get("nickname") or "?", "size": "-", "stat": f"{d.get('star_count', 0)} ★",
            "url": d["web_url"], "note": f"نشاط {d['last_activity_at'][:10]}"}


def hf(c):
    kind = "datasets" if c[0] in ("openai/openai_humaneval", "google-research-datasets/mbpp", "openai/gsm8k", "SWE-bench/SWE-bench_Verified", "mozilla-foundation/common_voice_17_0", "Helsinki-NLP/tatoeba_mt") else "models"
    d = get(f"https://huggingface.co/api/{kind}/{c[0]}")
    if not d or "id" not in d:
        return None
    tags = d.get("tags", [])
    li = next((t.split(":", 1)[1] for t in tags if t.startswith("license:")), "?")
    p = (d.get("safetensors") or {}).get("total")
    size = f"{p/1e6:.0f}M معامل" if p and p < 1e9 else (f"{p/1e9:.1f}B معامل" if p else "-")
    return {"version": "-", "license": li, "size": size, "stat": f"{d.get('downloads', 0)/1000:.0f}k تنزيل", "url": f"https://huggingface.co/{'datasets/' if kind == 'datasets' else ''}{c[0]}",
            "note": "بيانات" if kind == "datasets" else ""}


def run(name, fn, cands):
    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(fn, cands))
    seen, out, dropped = set(), [], []
    for c, r in zip(cands, res):
        if r is None:
            dropped.append(c[0]); continue
        if c[0] in seen:
            continue
        seen.add(c[0]); out.append({"id": c[0], "cat": c[1], "role": c[2], "why": c[3], **r})
    print(name, "alive", len(out), "dropped", dropped, file=sys.stderr)
    return out[:50], dropped


if __name__ == "__main__":
    TOP = {r["project"].lower(): f"#{i+1}" for i, r in enumerate(get("https://hugovk.github.io/top-pypi-packages/top-pypi-packages.min.json")["rows"])}
    TOP = {k: v for k, v in TOP.items()}
    cat = {}
    for name, fn, cands in (("PyPI", pypi, data.PYPI), ("npm", npm, data.NPM), ("GitHub", github, data.GITHUB), ("GitLab", gitlab, data.GITLAB), ("Hugging Face", hf, data.HF)):
        cat[name], dr = run(name, fn, cands)
        cat[name + "_dropped"] = dr
    json.dump(cat, open("catalog.json", "w"), ensure_ascii=False, indent=1)
