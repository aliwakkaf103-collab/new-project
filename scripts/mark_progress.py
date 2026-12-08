"""Apply docs/progress.json to the tree: python scripts/mark_progress.py docs/PROJECT_TREE.md
Idempotent: strips old markers, re-applies, rewrites the progress block. Markers: ✓ مكتمل, ◐ جزئي."""
import json
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
prog = json.loads((Path(__file__).parent.parent / "docs" / "progress.json").read_text(encoding="utf-8"))
done, partial = set(prog["done"]), prog["partial"]
lines = path.read_text(encoding="utf-8").split("\n")
out, total = [], 0
item = re.compile(r"^- (✓ |◐ |○ |✗ )?(\d+\.\d+\.\d+) (.*?)(?: \(جزئي: .*\))?$")
for ln in lines:
    m = item.match(ln)
    if m:
        total += 1
        mark, i, text = m.group(1), m.group(2), m.group(3)
        if i in done:
            ln = f"- ✓ {i} {text}"
        elif i in partial:
            ln = f"- ◐ {i} {text} (جزئي: {partial[i]})"
        elif mark in ("○ ", "✗ "):
            pass  # untracked extra/duplicate items keep their marker
        else:
            ln = f"- {i} {text}"
    out.append(ln)
txt = "\n".join(out)
txt = re.sub(r"\*\*التقدم.*?\n\n", "", txt, flags=re.S)
block = (f"**التقدم (محدّث {prog['date']}):** ✓ مكتمل: {len(done)} بند | ◐ جزئي: {len(partial)} بند | "
         f"من أصل {total} بند. {prog['note']}\n\n")
txt = txt.replace("**سجل التغييرات", block + "**سجل التغييرات", 1)
txt = re.sub(r"الإصدار [\d.]+ \|", f"الإصدار {prog['version']} |", txt, count=1)
path.write_text(txt, encoding="utf-8")
print(f"done={len(done)} partial={len(partial)} total={total}")
