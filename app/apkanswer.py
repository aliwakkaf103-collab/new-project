"""APK requests (review P3): «برمجلي apk لعبه اكس أو ... نفذ فقط» came back 20+ times and got a tutorial. The bot cannot
output an APK file (no Android build chain here), so it says that in one decisive line and delivers the closest real
thing: for XO it sends a complete single-file game (xo.html) that runs in the phone browser, plus the two-step free
APK path (host the file, then pwabuilder.com). The matcher is deterministic, so every repeat ask gets the same short
answer, which is the stored fact the reviewer asked for. Never an «عينك» opener."""
from __future__ import annotations

import re

APK_RE = re.compile(r"(?:apk|اي\s*بي\s*كي|أندرويد|اندرويد|android)", re.I)
BUILD_RE = re.compile(r"(?:برمج|اعمل|سوي|ابني|اصنع|اكتب|بدي|بدّي|اريد|أريد|ممكن|نفذ|جهز|build|make|create)", re.I)
XO_RE = re.compile(r"(?:[اإ]كس\s*[أا]?و\b|\bxo\b|\bx\s*o\b|tic[\s-]?tac[\s-]?toe)", re.I)

APK_LINE = ("ملف APK الجاهز ما بيطلع من عندي: بناء الـ APK بدو بيئة أندرويد (أندرويد ستوديو وGradle) وهي مو موجودة هون، وما رح أدّعي غير هيك. "
            "اللي بقدر عليه فعلا: بكتبلك التطبيق كملف ويب واحد شغّال عالموبايل، ولتحويله APK مجانا: 1) ارفع الملف عاستضافة مجانية (Netlify Drop أو GitHub Pages)، "
            "2) افتح pwabuilder.com وحط الرابط واطلب حزمة أندرويد.")
XO_LINE = ("ملف APK الجاهز ما بيطلع من عندي: بناء الـ APK بدو بيئة أندرويد مو موجودة هون، وما رح أدّعي غير هيك. "
           "بس اللعبة نفسها جاهزة وبعتلتك ياها هلق: ملف xo.html فيه لعبة إكس أو كاملة ضد الكمبيوتر، بتشتغل بمتصفح الموبايل مباشرة. "
           "ولتحويلها APK مجانا: 1) ارفع الملف عاستضافة مجانية (Netlify Drop أو GitHub Pages)، 2) افتح pwabuilder.com وحط الرابط واطلب حزمة أندرويد.")

XO_HTML = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>إكس أو</title>
<style>
body{font-family:sans-serif;background:#f5efe4;color:#3b2f2f;text-align:center;margin:0;padding:24px}
h1{font-family:serif}#board{display:grid;grid-template-columns:repeat(3,90px);gap:8px;justify-content:center;margin:18px auto}
.cell{width:90px;height:90px;font-size:44px;border:none;border-radius:12px;background:#fff;box-shadow:0 2px 6px #0002;cursor:pointer}
.cell:disabled{cursor:default}#msg{min-height:28px;font-size:18px;margin:10px}
button#again{padding:10px 22px;font-size:16px;border:none;border-radius:10px;background:#6b4f3a;color:#fff;cursor:pointer}
</style>
</head>
<body>
<h1>إكس أو</h1>
<div id="msg">دورك، إنت X</div>
<div id="board"></div>
<button id="again">لعبة جديدة</button>
<script>
const boardEl=document.getElementById('board'),msg=document.getElementById('msg');
let cells=[],b=[],over=false;
const LINES=[[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8],[0,4,8],[2,4,6]];
function winner(x){for(const[a,c,d]of LINES)if(x[a]&&x[a]===x[c]&&x[a]===x[d])return x[a];return x.every(v=>v)?'ت':null}
function best(){const e=i=>!b[i];
 for(const[a,c,d]of LINES){const v=[b[a],b[c],b[d]],ix=[a,c,d];
  if(v.filter(x=>x==='O').length===2&&v.includes(''))return ix[v.indexOf('')];}
 for(const[a,c,d]of LINES){const v=[b[a],b[c],b[d]],ix=[a,c,d];
  if(v.filter(x=>x==='X').length===2&&v.includes(''))return ix[v.indexOf('')];}
 if(e(4))return 4;const cr=[0,2,6,8].filter(e);if(cr.length)return cr[0];
 const sd=[1,3,5,7].filter(e);return sd.length?sd[0]:b.indexOf('')}
function end(){const w=winner(b);if(w){over=true;msg.textContent=w==='ت'?'تعادل!':(w==='X'?'ربحت!':'ربح الكمبيوتر');return true}return false}
function play(i){if(over||b[i])return;b[i]='X';draw();if(end())return;
 b[best()]='O';draw();end()}
function draw(){cells.forEach((c,i)=>{c.textContent=b[i]||'';c.disabled=!!b[i]||over})}
function reset(){b=Array(9).fill('');over=false;msg.textContent='دورك، إنت X';draw()}
for(let i=0;i<9;i++){const c=document.createElement('button');c.className='cell';c.onclick=()=>play(i);boardEl.appendChild(c);cells.push(c)}
document.getElementById('again').onclick=reset;reset();
</script>
</body>
</html>
"""


class ApkAnswerSkill:
    """Decisive honest APK answer; stages the XO game file through docmaker when the ask names اكس أو."""

    def __init__(self, docmaker=None):
        self.docmaker = docmaker

    @staticmethod
    def _gate(t: str) -> bool:
        return bool(APK_RE.search(t) and BUILD_RE.search(t))

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = " ".join((text or "").split())
        if not t or len(t) > 300:
            return None
        if not self._gate(t):
            from app.arabizi import candidates
            if not any(self._gate(c) for c in candidates(t)):  # Arabizi (3.2.2): «barmajli apk la3be xo»
                return None
        if XO_RE.search(t) and self.docmaker is not None:
            self.docmaker._files[chat_id] = ("xo.html", XO_HTML.encode())
            return XO_LINE
        return APK_LINE
