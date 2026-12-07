"""Arabic RTL PDF from markdown via Typst: python scripts/build_pdf.py in.md out.pdf"""
import sys
import tempfile
from pathlib import Path

import typst

sys.path.insert(0, str(Path(__file__).parent))
from md2typ import conv  # noqa: E402

src, out = sys.argv[1], sys.argv[2]
with tempfile.NamedTemporaryFile("w", suffix=".typ", delete=False, encoding="utf-8") as f:
    f.write(conv(Path(src).read_text(encoding="utf-8")))
typst.compile(f.name, output=out)
