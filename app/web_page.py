"""The single-page web chat (inline CSS and JS, no external assets). Cream background, dark brown buttons, serif title: a
minimal look to match the reference design. Messages are inserted with textContent (never innerHTML), links are built as anchors."""

PAGE = r"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex,nofollow">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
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
/* app shell */
#app{position:relative}
.pane{display:none;flex:1;min-height:0;flex-direction:column}
.pane.on{display:flex}
.page{flex:1;overflow-y:auto;padding:18px 16px 110px;max-width:640px;width:100%;margin:0 auto}
.page h2{font-size:24px;margin:4px 0 14px;font-weight:600}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 16px;margin-bottom:12px}
.card h3{margin:0 0 4px;font-size:16px}
.card p{margin:0 0 10px;color:var(--muted);font-size:14px}
.seg{display:flex;gap:6px;flex-wrap:wrap}
.seg button{flex:1;min-width:64px;padding:10px 8px;border:1px solid var(--line);border-radius:12px;background:var(--bg);cursor:pointer;font-size:14px}
.seg button.on{background:var(--brown);color:#fff;border-color:var(--brown)}
.sm{width:auto;margin:0;padding:10px 16px;font-size:14px}
.li{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 0;border-top:1px solid var(--line)}
.li:first-child{border-top:0}
.li small{color:var(--muted);display:block;font-size:12px}
.li .x{border:1px solid var(--line);background:var(--bg);border-radius:10px;padding:7px 12px;cursor:pointer;font-size:13px;color:var(--err)}
.kv{display:flex;justify-content:space-between;padding:9px 0;border-top:1px solid var(--line)}
.kv:first-of-type{border-top:0}
.kv b{direction:ltr}
.ok{color:#3b6b3b;font-size:14px;min-height:20px;margin-top:8px}
.row2{display:flex;gap:8px;align-items:stretch}
.row2 .field{flex:1;min-width:0}
nav#nav{position:fixed;bottom:max(14px,env(safe-area-inset-bottom));left:50%;transform:translateX(-50%);display:flex;gap:2px;background:var(--brown);border-radius:999px;padding:6px;box-shadow:0 8px 28px rgba(40,22,18,.28);z-index:10;max-width:calc(100vw - 20px)}
nav#nav button{border:0;background:none;color:#e9dfd6;padding:9px 13px;border-radius:999px;cursor:pointer;font-size:13px;display:flex;flex-direction:column;align-items:center;gap:1px;min-width:56px}
nav#nav button i{font-style:normal;font-size:17px;line-height:1}
nav#nav button.on{background:#f6f3ee;color:var(--brown)}
#pane-chat form{padding-bottom:84px}
#pane-chat .typing{padding-bottom:2px}
@media(min-width:760px){#app{max-width:760px;margin:0 auto;width:100%;border-inline:1px solid var(--line)}}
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
<div id="app" class="view">
  <header><div id="title" class="t serif">المساعد</div><div class="menu"><span id="who" style="color:var(--muted);font-size:14px"></span></div></header>
  <section id="pane-chat" class="pane on">
    <div id="feed"></div>
    <div class="typing" id="typing"></div>
    <form id="f"><textarea id="inp" rows="1" placeholder="اكتب رسالتك..." enterkeyhint="send"></textarea>
      <button class="send" id="sendb" type="submit" aria-label="إرسال">&#10148;</button></form>
  </section>
  <section id="pane-settings" class="pane"><div class="page">
    <h2 class="serif">الإعدادات</h2>
    <div class="card"><h3>اسم المساعد</h3><p>الاسم اللي بتناديه فيه، وبيجاوب عليه بتيليغرام كمان.</p>
      <div class="row2"><input id="botname" class="field" style="direction:rtl;text-align:right" maxlength="20" placeholder="مثلا: كورونا"><button id="savename" class="btn sm">حفظ</button></div></div>
    <div class="card"><h3>طريقة الرد</h3><p>بتيليغرام فقط (الموقع نص دايما). «صوت بس» يعني ما يوصلك نص مع الصوت.</p>
      <div class="seg" id="seg-voice"><button data-v="auto">تلقائي</button><button data-v="always">صوت ونص</button><button data-v="only">صوت بس</button><button data-v="never">كتابة بس</button></div></div>
    <div class="card"><h3>طول الرد</h3><p>يطبق على الموقع وتيليغرام.</p>
      <div class="seg" id="seg-length"><button data-v="short">مختصر</button><button data-v="normal">عادي</button><button data-v="detailed">مفصّل</button></div></div>
    <div id="sok" class="ok"></div>
  </div></section>
  <section id="pane-sessions" class="pane"><div class="page">
    <h2 class="serif">حسابي</h2>
    <div class="card"><h3>المتصفحات المسجّلة</h3><p>كل متصفح دخلت منه. اطلع من أي واحد ما بتعرفه.</p><div id="slist"></div>
      <button id="others" class="btn ghost sm" style="margin-top:10px">خروج من كل المتصفحات الثانية</button></div>
    <button id="logout" class="btn">تسجيل الخروج من هالمتصفح</button>
    <div id="aok" class="ok"></div>
  </div></section>
  <section id="pane-admin" class="pane"><div class="page">
    <h2 class="serif">المستخدمون</h2>
    <div class="card"><h3>إضافة مستخدم</h3><p>رقم حسابه على تيليغرام. الحذف بيقفل جلساته على الموقع فورا.</p>
      <div class="row2"><input id="newid" class="field" inputmode="numeric" placeholder="رقم الحساب"><button id="adduser" class="btn sm">إضافة</button></div></div>
    <div class="card"><h3>المسموح لهم</h3><div id="ulist"></div></div>
    <div id="uok" class="ok"></div>
  </div></section>
  <section id="pane-status" class="pane"><div class="page">
    <h2 class="serif">الحالة</h2>
    <div class="card" id="stat"></div>
  </div></section>
  <nav id="nav"></nav>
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
  startApp(r.j);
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
$('logout').onclick=async()=>{await api('/web/api/logout',{method:'POST'});$('feed').textContent='';show('login')};
const TABS=[['chat','محادثة','\u{1F4AC}'],['settings','إعدادات','\u2699'],['sessions','حسابي','\u{1F464}'],['admin','مستخدمون','\u{1F465}'],['status','الحالة','\u{1F4CA}']];
let ME={};
function startApp(me){ME=me;const t=me.bot||'المساعد';$('title').textContent=t;document.title=t;$('who').textContent=me.name||'';
  const nav=$('nav');nav.textContent='';
  for(const [k,l,ic] of TABS){if(k==='admin'&&!me.owner)continue;const b=document.createElement('button');b.dataset.k=k;
    const i=document.createElement('i');i.textContent=ic;const s=document.createElement('span');s.textContent=l;b.append(i,s);b.onclick=()=>tab(k);nav.appendChild(b)}
  show('app');const h=location.hash.slice(1);tab(TABS.some(x=>x[0]===h&&(h!=='admin'||me.owner))?h:'chat',true)}
function tab(k,first){for(const p of document.querySelectorAll('.pane'))p.classList.toggle('on',p.id==='pane-'+k);
  for(const b of $('nav').children)b.classList.toggle('on',b.dataset.k===k);
  if(!first||k!=='chat'){({settings:loadSettings,sessions:loadSessions,admin:loadUsers,status:loadStatus}[k]||(()=>{}))()}
  if(k==='chat')setTimeout(()=>$('feed').scrollTop=$('feed').scrollHeight,0)}
function say(id,t,err){const e=$(id);e.textContent=t;e.style.color=err?'var(--err)':'';setTimeout(()=>{if(e.textContent===t)e.textContent=''},3500)}
function mark(seg,v){for(const b of $(seg).children)b.classList.toggle('on',b.dataset.v===v)}
async function loadSettings(){const r=await api('/web/api/settings');if(r.status===401){show('login');return}if(!r.ok)return;
  $('botname').value=r.j.bot;mark('seg-voice',r.j.voice);mark('seg-length',r.j.length)}
async function saveSet(body,seg,v){const r=await api('/web/api/settings',{method:'POST',body:JSON.stringify(body)});
  if(r.ok){if(seg)mark(seg,v);say('sok','انحفظ');if(r.j.bot!==null&&r.j.bot!==undefined){ME.bot=r.j.bot;$('title').textContent=r.j.bot||'المساعد'}}else say('sok','ما انحفظ، جرب كمان مرة.',1)}
$('savename').onclick=()=>saveSet({bot:$('botname').value});
$('seg-voice').onclick=e=>{const v=e.target.dataset.v;if(v)saveSet({voice:v},'seg-voice',v)};
$('seg-length').onclick=e=>{const v=e.target.dataset.v;if(v)saveSet({length:v},'seg-length',v)};
function li(main,sub,btn){const d=document.createElement('div');d.className='li';const l=document.createElement('div');l.textContent=main;
  if(sub){const s=document.createElement('small');s.textContent=sub;l.appendChild(s)}d.appendChild(l);if(btn)d.appendChild(btn);return d}
function xbtn(label,fn){const b=document.createElement('button');b.className='x';b.textContent=label;b.onclick=fn;return b}
async function loadSessions(){const r=await api('/web/api/sessions');if(!r.ok)return;const box=$('slist');box.textContent='';
  for(const s of r.j.sessions){const d=new Date(s.since*1000).toLocaleString('ar');
    box.appendChild(li(s.device+(s.current?' (هذا الجهاز)':''),'منذ '+d,s.current?null:xbtn('خروج',async()=>{await api('/web/api/sessions/revoke',{method:'POST',body:JSON.stringify({id:s.id})});loadSessions()})))}}
$('others').onclick=async()=>{const r=await api('/web/api/sessions/revoke',{method:'POST',body:JSON.stringify({id:'*'})});say('aok',r.ok?'تم الخروج من المتصفحات الثانية':'صار خطأ',!r.ok);loadSessions()};
function drawUsers(list){const box=$('ulist');box.textContent='';
  for(const u of list){box.appendChild(li((u.name||'بدون اسم')+(u.owner?' (المالك)':''),String(u.id),u.owner?null:xbtn('حذف',async()=>{
    if(!confirm('حذف '+(u.name||u.id)+' ؟ بتنقفل جلساته فورا.'))return;const r=await api('/web/api/admin/users/remove',{method:'POST',body:JSON.stringify({id:u.id})});
    if(r.ok){drawUsers(r.j.users);say('uok','انحذف')}else say('uok','ما انحذف',1)})))}}
async function loadUsers(){const r=await api('/web/api/admin/users');if(r.ok)drawUsers(r.j.users)}
$('adduser').onclick=async()=>{const id=parseInt($('newid').value.trim(),10);if(!id){say('uok','اكتب رقم الحساب (أرقام فقط)',1);return}
  const r=await api('/web/api/admin/users/add',{method:'POST',body:JSON.stringify({id})});
  if(r.ok){$('newid').value='';drawUsers(r.j.users);say('uok',r.j.new?'انضاف':'موجود من قبل')}else say('uok','ما انضاف',1)};
function dur(s){const d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);return(d?d+' يوم ':'')+(h?h+' ساعة ':'')+m+' دقيقة'}
async function loadStatus(){const r=await api('/web/api/status');if(!r.ok)return;const box=$('stat');box.textContent='';
  const rows=[['الحالة','شغّال'],['الإصدار',r.j.version||'-'],['مدة التشغيل',dur(r.j.uptime_s)]];if(r.j.users!=null)rows.push(['عدد المستخدمين',String(r.j.users)]);
  for(const [k,v] of rows){const d=document.createElement('div');d.className='kv';const a=document.createElement('span');a.textContent=k;const b=document.createElement('b');b.textContent=v;d.append(a,b);box.appendChild(d)}}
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
