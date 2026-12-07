"""The single-page web chat (inline CSS and JS, no external assets). Cream background, dark brown buttons, serif title: a
minimal look to match the reference design. Messages are inserted with textContent (never innerHTML), links are built as anchors."""

PAGE = r"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex,nofollow">
<title>المساعد</title>
<style>
:root{--bg:#f6f3ee;--card:#fffdf9;--ink:#2a1f1b;--muted:#8a7f76;--line:#e6ded3;--brown:#4a2e2a;--brown2:#5d3b36;--user:#4a2e2a;--err:#b3402e}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%;margin:0}
body{background:var(--bg);color:var(--ink);font-family:system-ui,-apple-system,"Segoe UI",Tahoma,Arial,sans-serif;font-size:16px;line-height:1.55}
.serif{font-family:Georgia,"Times New Roman",serif;letter-spacing:.2px}
button,input,textarea{font:inherit;color:inherit}
.view{display:none;height:100dvh;flex-direction:column}
.view.on{display:flex}
/* login */
#login{justify-content:center;align-items:center;padding:24px}
.box{width:100%;max-width:420px}
.box h1{font-size:30px;margin:0 0 6px;font-weight:600}
.box p{color:var(--muted);margin:0 0 22px}
.field{width:100%;padding:14px 14px;border:1px solid var(--line);border-radius:12px;background:var(--card);outline:none;direction:ltr;text-align:left;font-size:17px}
.field:focus{border-color:var(--brown)}
.btn{width:100%;margin-top:14px;padding:14px;border:0;border-radius:12px;background:var(--brown);color:#fff;font-weight:600;cursor:pointer;font-size:16px}
.btn:active{background:var(--brown2)}
.btn.ghost{background:var(--card);color:var(--ink);border:1px solid var(--line)}
.btn[disabled]{opacity:.55}
.hint{font-size:13px;color:var(--muted);margin-top:18px}
.msg-err{color:var(--err);font-size:14px;min-height:20px;margin-top:10px}
/* chat */
header{display:flex;align-items:center;justify-content:space-between;padding:14px 18px;padding-top:max(14px,env(safe-area-inset-top));border-bottom:1px solid var(--line);background:var(--bg)}
header .t{font-size:22px;font-weight:600}
.menu{position:relative}
.dots{border:0;background:none;font-size:24px;cursor:pointer;padding:4px 10px;color:var(--muted)}
.pop{position:absolute;left:0;top:36px;background:var(--card);border:1px solid var(--line);border-radius:10px;box-shadow:0 6px 24px rgba(60,40,30,.12);min-width:140px;display:none;z-index:5}
.pop.on{display:block}
.pop button{display:block;width:100%;text-align:right;border:0;background:none;padding:12px 16px;cursor:pointer}
#feed{flex:1;overflow-y:auto;padding:18px 14px 8px;display:flex;flex-direction:column;gap:10px;scroll-behavior:smooth}
.row{display:flex}
.row.u{justify-content:flex-start}
.row.b{justify-content:flex-end}
.bub{max-width:min(86%,640px);padding:10px 14px;border-radius:16px;white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere}
.u .bub{background:var(--user);color:#fff;border-bottom-right-radius:5px}
.b .bub{background:var(--card);border:1px solid var(--line);border-bottom-left-radius:5px}
.bub a{color:inherit;text-decoration:underline}
.empty{margin:auto;color:var(--muted);text-align:center;padding:0 24px}
.typing{color:var(--muted);font-size:14px;padding:0 18px 6px;min-height:24px}
form{display:flex;gap:10px;align-items:flex-end;padding:10px 14px;padding-bottom:max(12px,env(safe-area-inset-bottom));background:var(--bg);border-top:1px solid var(--line)}
textarea{flex:1;resize:none;max-height:140px;min-height:46px;padding:11px 14px;border:1px solid var(--line);border-radius:14px;background:var(--card);outline:none;line-height:1.4}
textarea:focus{border-color:var(--brown)}
.send{flex:0 0 46px;height:46px;border:0;border-radius:50%;background:var(--brown);color:#fff;font-size:20px;cursor:pointer}
.send[disabled]{opacity:.5}
@media(min-width:760px){#chat{max-width:760px;margin:0 auto;width:100%;border-inline:1px solid var(--line)}}
</style>
</head>
<body>
<div id="login" class="view">
  <div class="box">
    <h1 class="serif">تسجيل الدخول</h1>
    <p>بنبعتلك رمز على تيليغرام لتدخل.</p>
    <div id="s1">
      <input id="cid" class="field" inputmode="numeric" autocomplete="off" placeholder="رقم حسابك على تيليغرام">
      <button id="sendc" class="btn">إرسال الرمز</button>
    </div>
    <div id="s2" style="display:none">
      <input id="code" class="field" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="الرمز المكوّن من 6 أرقام">
      <button id="verify" class="btn">دخول</button>
      <button id="back" class="btn ghost">رجوع</button>
    </div>
    <div id="lerr" class="msg-err"></div>
    <div class="hint">أسهل طريقة: اكتب <b>/web</b> للبوت على تيليغرام وبيبعتلك رابط دخول مباشر.</div>
  </div>
</div>
<div id="linkv" class="view" style="justify-content:center;align-items:center;padding:24px">
  <div class="box">
    <h1 class="serif">رابط الدخول</h1>
    <p>اضغط للدخول إلى محادثتك.</p>
    <button id="uselink" class="btn">دخول</button>
    <div id="kerr" class="msg-err"></div>
  </div>
</div>
<div id="chat" class="view">
  <header><div id="title" class="t serif">المساعد</div>
    <div class="menu"><button class="dots" id="dots" aria-label="القائمة">&#8943;</button>
      <div class="pop" id="pop"><button id="logout">تسجيل الخروج</button></div></div></header>
  <div id="feed"></div>
  <div class="typing" id="typing"></div>
  <form id="f"><textarea id="inp" rows="1" placeholder="اكتب رسالتك..." enterkeyhint="send"></textarea>
    <button class="send" id="sendb" type="submit" aria-label="إرسال">&#10148;</button></form>
</div>
<script>
const $=id=>document.getElementById(id);
const show=v=>{for(const x of document.querySelectorAll('.view'))x.classList.toggle('on',x.id===v)};
async function api(path,opt){const r=await fetch(path,Object.assign({credentials:'same-origin',headers:{'Content-Type':'application/json','X-Requested-With':'web-chat'}},opt));
  let j={};try{j=await r.json()}catch(e){}return{ok:r.ok,status:r.status,j}}
function linkify(el,text){const re=/(https?:\/\/[^\s<>"')\]]+)/g;let last=0,m;
  while((m=re.exec(text))){if(m.index>last)el.appendChild(document.createTextNode(text.slice(last,m.index)));
    const a=document.createElement('a');a.href=m[1];a.target='_blank';a.rel='noopener noreferrer';a.textContent=m[1];el.appendChild(a);last=m.index+m[1].length}
  if(last<text.length)el.appendChild(document.createTextNode(text.slice(last)))}
function add(role,text){const e=$('feed').querySelector('.empty');if(e)e.remove();
  const row=document.createElement('div');row.className='row '+(role==='user'?'u':'b');
  const b=document.createElement('div');b.className='bub';linkify(b,text);row.appendChild(b);$('feed').appendChild(row);
  $('feed').scrollTop=$('feed').scrollHeight}
function empty(){const d=document.createElement('div');d.className='empty';d.textContent='اكتب أي شي وبجاوبك. المحادثة نفسها اللي على تيليغرام.';$('feed').appendChild(d)}
async function boot(){
  if(location.pathname==='/web/login'&&location.hash.startsWith('#t=')){show('linkv');return}
  const r=await api('/web/api/me');
  if(!r.ok){show('login');return}
  $('title').textContent=r.j.bot||'المساعد';document.title=r.j.bot||'المساعد';
  show('chat');
  const h=await api('/web/api/history');
  if(h.ok&&h.j.messages.length){for(const m of h.j.messages)add(m.role,m.text)}else empty();
  $('inp').focus()}
$('uselink').onclick=async()=>{const t=decodeURIComponent(location.hash.slice(3));history.replaceState(null,'','/chat');
  const r=await api('/web/api/link',{method:'POST',body:JSON.stringify({t})});
  if(r.ok){boot()}else{$('kerr').textContent='الرابط منتهي أو مستخدم. اكتب /web للبوت لرابط جديد.'}};
$('sendc').onclick=async()=>{const id=parseInt($('cid').value.trim(),10);$('lerr').textContent='';
  if(!id){$('lerr').textContent='اكتب رقم حسابك (أرقام فقط).';return}
  $('sendc').disabled=true;const r=await api('/web/api/code',{method:'POST',body:JSON.stringify({chat_id:id})});$('sendc').disabled=false;
  if(r.status===429){$('lerr').textContent='محاولات كتير، جرب بعد شوي.';return}
  $('s1').style.display='none';$('s2').style.display='block';$('code').focus()};
$('back').onclick=()=>{$('s2').style.display='none';$('s1').style.display='block';$('lerr').textContent=''};
$('verify').onclick=async()=>{const id=parseInt($('cid').value.trim(),10);
  const r=await api('/web/api/verify',{method:'POST',body:JSON.stringify({chat_id:id,code:$('code').value.trim()})});
  if(r.ok){boot()}else{$('lerr').textContent=r.status===429?'محاولات كتير، جرب بعد شوي.':'الرمز غلط أو منتهي.'}};
$('dots').onclick=e=>{e.stopPropagation();$('pop').classList.toggle('on')};
document.addEventListener('click',()=>$('pop').classList.remove('on'));
$('logout').onclick=async()=>{await api('/web/api/logout',{method:'POST'});$('feed').textContent='';show('login')};
const inp=$('inp');
inp.addEventListener('input',()=>{inp.style.height='auto';inp.style.height=Math.min(inp.scrollHeight,140)+'px'});
inp.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('f').requestSubmit()}});
let busy=false;
$('f').onsubmit=async e=>{e.preventDefault();const text=inp.value.trim();if(!text||busy)return;
  busy=true;$('sendb').disabled=true;add('user',text);inp.value='';inp.style.height='auto';$('typing').textContent='عم بكتب...';
  const r=await api('/web/api/send',{method:'POST',body:JSON.stringify({text})});
  $('typing').textContent='';busy=false;$('sendb').disabled=false;
  if(r.status===401){show('login');return}
  add('bot',r.ok?r.j.reply:(r.status===429?'بطّء شوي، رسائل كتير.':'ما وصلت الرسالة، جرب كمان مرة.'));inp.focus()};
boot();
</script>
</body>
</html>
"""
