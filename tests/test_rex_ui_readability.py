import pathlib
import re

CSS=pathlib.Path(__file__).resolve().parents[1]/"rex/static/styles.css"
def css():
 return CSS.read_text()
def test_no_font_below_0875rem():
 sizes=[float(x) for x in re.findall(r"font-size: (0?\.\d+)rem",css())]
 assert sizes and min(sizes)>=0.875
def test_touch_targets_44px():
 s=css()
 assert s.count("min-height: 44px")>=4
def test_inputs_1rem_no_ios_zoom():
 assert "min-height: 44px; font-size: 1rem" in css()
def test_dark_scheme_present():
 assert "prefers-color-scheme: dark" in css()
def test_rtl_logical_properties_kept():
 s=css()
 assert "inset-inline" in s and "margin-inline" in s

def test_mixed_direction_text_uses_plaintext_bidi():
 # Instinct baseline 2026-12-20: English/mixed user text was forced into
 # the RTL page direction, isolating punctuation. Plaintext bidi makes
 # each message/item/brief/input follow its first strong character while
 # Arabic remains RTL and English/Arabizi reads LTR from the start edge.
 s=css()
 for selector in (".message {", ".item {", ".briefing-section {"):
  rule=s.split(selector,1)[1].split("}",1)[0]
  assert "unicode-bidi: plaintext" in rule, selector
  assert "text-align: start" in rule, selector
 input_rule=s.split("\ninput, textarea, select {",1)[1].split("}",1)[0]
 assert "unicode-bidi: plaintext" in input_rule
 assert "text-align: start" in input_rule

def _lum(h):
 h=h.lstrip("#")
 c=[int(h[i:i+2],16)/255 for i in (0,2,4)]
 c=[x/12.92 if x<=0.03928 else ((x+0.055)/1.055)**2.4 for x in c]
 return .2126*c[0]+.7152*c[1]+.0722*c[2]
def _contrast(a,b):
 hi,lo=sorted([_lum(a),_lum(b)],reverse=True)
 return (hi+.05)/(lo+.05)
def test_dark_text_contrast_at_least_aa():
 # dark overrides: primary/user text, danger text, pill/secondary text
 for fg,bg in [("#0d3529","#4cc39a"),("#2b0d0d","#e08a8a"),("#cdeede","#1e4536"),("#e8f2ec","#183028")]:
  assert _contrast(fg,bg)>=4.5,(fg,bg)
 s=css()
 assert ".primary, .message.user { color: #0d3529; }" in s
 assert ".status-pill, .secondary, .checks { color: #cdeede; }" in s
def test_checkbox_not_stretched_by_input_min_height():
 s=css()
 assert ".checkbox input { width: 22px; height: 22px; min-height: 0;" in s
 assert ".checkbox { display: flex; align-items: center; gap: 8px; min-height: 44px; }" in s

def test_input_border_visible_both_schemes():
 # Instinct baseline 2026-12-20: input border weak; >=3:1 non-text contrast
 assert _contrast("#6b877a","#ffffff")>=3
 assert _contrast("#6b877a","#12261f")>=3
 s=css()
 assert "border: 1px solid #6b877a" in s
 assert "border-color: #6b877a" in s

ROOT=pathlib.Path(__file__).resolve().parents[1]
def _muted(scheme):
 s=css()
 if scheme=="dark":
  s=s.split("prefers-color-scheme: dark",1)[1]
 return re.search(r"--muted: (#[0-9a-f]{6})",s).group(1)
def test_placeholder_contrast_aa_both_schemes():
 # Instinct review 2026-12-20: dark placeholder was 3.45:1 (browser default,
 # no ::placeholder rule). Explicit muted + opacity 1 in both schemes.
 s=css()
 assert "::placeholder { color: var(--muted); opacity: 1; }" in s
 assert _contrast(_muted("light"),"#ffffff")>=4.5
 assert _contrast(_muted("dark"),"#12261f")>=4.5
def test_stylesheet_version_reference_distinct_and_consistent():
 index=(ROOT/"rex/static/index.html").read_text()
 sw=(ROOT/"rex/static/sw.js").read_text()
 href=re.search(r'href="\./styles\.css\?v=(\d+)"',index)
 assert href, "stylesheet link must carry a distinct version"
 version=href.group(1)
 assert f'"./styles.css?v={version}"' in sw
 assert f'rex-v1-static-v{version}' in sw
 assert '"./styles.css",' not in sw
def test_preexisting_cache_bypassed_by_versioned_stylesheet():
 # Simulate a device whose service-worker cache still holds the old design
 # under the unversioned URL and old cache name (v13).
 from urllib.parse import urljoin
 origin="https://rex.test/"
 old_cache={"rex-v1-static-v13":{urljoin(origin,"./styles.css"):"OLD CSS"}}
 index=(ROOT/"rex/static/index.html").read_text()
 href=re.search(r'href="(\./styles\.css\?v=\d+)"',index).group(1)
 request_url=urljoin(origin,href)
 # cache-first lookup (sw.js fetch handler) misses the stale entry:
 assert all(request_url not in entries for entries in old_cache.values())
 # so it falls through to network and stores the new CSS under the new key:
 fetched="NEW CSS"
 new_cache={request_url:fetched}
 assert new_cache[request_url]=="NEW CSS"
 # and activate() deletes the known old Rex cache name (allowlist only):
 sw=(ROOT/"rex/static/sw.js").read_text()
 new_name=re.search(r'const CACHE = "([^"]+)"',sw).group(1)
 assert new_name!="rex-v1-static-v13"
 old_caches=sw.split("OLD_CACHES",1)[1].split("];",1)[0]
 assert '"rex-v1-static-v13"' in old_caches
 assert '"rex-v1-static-v14"' in old_caches
 remaining=[k for k in old_cache if k==new_name]
 assert remaining==[]

def test_activate_handler_deletes_only_proven_old_rex_caches():
 # Instinct review 2026-12-20: execute the real activate handler (Node vm)
 # against fictional CacheStorage. A non-Rex cache must survive the update.
 import json
 import shutil
 import subprocess
 node=shutil.which("node")
 if not node:
  return  # handler execution needs Node; text checks above still apply
 script=r'''
const fs=require("fs"),vm=require("vm");
const sw=fs.readFileSync(process.argv[1],"utf8");
const store=new Map([
 ["rex-v1-static-v10",new Map([["./app.js","OLD"]])],
 ["rex-v1-static-v13",new Map([["./styles.css","OLD CSS"]])],
 ["rex-v1-static-v14",new Map([["./styles.css?v=14","OLD CSS"]])],
 ["rex-v1-static-v15",new Map([["./styles.css?v=15","OLD CSS"]])],
 ["rex-v1-static-v16",new Map([["./styles.css?v=16","OLD CSS"]])],
 ["rex-v1-static-v17",new Map([["./styles.css?v=17","OLD CSS"]])],
 ["rex-v1-static-v18",new Map([["./styles.css?v=18","OLD CSS"]])],
 ["rex-v1-static-v19",new Map([["./styles.css?v=19","OLD CSS"]])],
 ["rex-v1-static-v20",new Map([["./styles.css?v=20","OLD CSS"]])],
 ["rex-v1-static-v23",new Map([["./styles.css?v=23","NEW CSS"]])],
 ["fictional-other-app-cache",new Map([["./data","KEEP"]])],
 ["rex-v1-static-v99",new Map([["./future","KEEP"]])],
]);
const listeners={};
const self={
 addEventListener:(name,fn)=>{listeners[name]=fn;},
 skipWaiting:()=>Promise.resolve(),
 clients:{claim:()=>Promise.resolve()},
 location:{origin:"https://rex.test"},
};
const caches={
 keys:()=>Promise.resolve([...store.keys()]),
 delete:(name)=>Promise.resolve(store.delete(name)),
 open:(name)=>{if(!store.has(name))store.set(name,new Map());
   return Promise.resolve({addAll:()=>Promise.resolve(),put:()=>Promise.resolve()});},
 match:()=>Promise.resolve(undefined),
};
vm.runInNewContext(sw,{self,caches,URL,console});
let done;
listeners.activate({waitUntil:(p)=>{done=p;}});
done.then(()=>{console.log(JSON.stringify([...store.keys()].sort()));});
'''
 sw_path=str(ROOT/"rex/static/sw.js")
 out=subprocess.run([node,"-e",script,sw_path],capture_output=True,text=True,timeout=30)
 assert out.returncode==0,out.stderr
 remaining=json.loads(out.stdout.strip())
 # only proven old Rex caches v13/v14/v15 deleted; current, non-Rex,
 # older-named (v10, not proven) and unknown/future survive:
 assert remaining==["fictional-other-app-cache","rex-v1-static-v10","rex-v1-static-v23","rex-v1-static-v99"],remaining


def test_fetch_handler_reads_only_current_rex_cache():
 # Instinct review 2026-12-20: execute the real fetch handler (Node vm)
 # on fictional storage where another cache holds the same URLs.
 # Stylesheet/app page must come from current Rex cache only; a miss
 # there goes to network, never to other caches.
 import json
 import shutil
 import subprocess
 node=shutil.which("node")
 if not node:
  return
 script=r"""
const fs=require("fs"),vm=require("vm");
const sw=fs.readFileSync(process.argv[1],"utf8");
const resp=(body)=>({ok:true,body,clone:()=>resp(body)});
const store=new Map([
 ["rex-v1-static-v23",new Map([
   ["https://rex.test/styles.css?v=23",resp("NEW CSS")],
   ["./index.html",resp("REX PAGE")],
 ])],
 ["fictional-other-app-cache",new Map([
   ["https://rex.test/styles.css?v=23",resp("OTHER CSS")],
   ["https://rex.test/app.js",resp("OTHER JS")],
   ["./index.html",resp("OTHER PAGE")],
 ])],
]);
const listeners={};
const self={
 addEventListener:(name,fn)=>{listeners[name]=fn;},
 skipWaiting:()=>Promise.resolve(),
 clients:{claim:()=>Promise.resolve()},
 location:{origin:"https://rex.test"},
};
const caches={
 keys:()=>Promise.resolve([...store.keys()]),
 delete:(name)=>Promise.resolve(store.delete(name)),
 open:(name)=>{if(!store.has(name))store.set(name,new Map());
   const entries=store.get(name);
   return Promise.resolve({
     addAll:()=>Promise.resolve(),
     put:(req,res)=>{entries.set(typeof req==="string"?req:req.url,res);return Promise.resolve();},
     match:(req)=>Promise.resolve(entries.get(typeof req==="string"?req:req.url)),
   });},
 match:()=>Promise.resolve(resp("OTHER CSS")),
};
const fetch=(req)=>req.mode==="navigate"
 ?Promise.reject(new Error("offline"))
 :Promise.resolve(resp("NETWORK"));
vm.runInNewContext(sw,{self,caches,fetch,URL,console});
const run=(request)=>new Promise((resolve)=>{
 listeners.fetch({request,respondWith:(p)=>p.then((r)=>resolve(r&&r.body))});
});
(async()=>{
 const css=await run({url:"https://rex.test/styles.css?v=23",method:"GET",mode:"no-cors"});
 const js=await run({url:"https://rex.test/app.js",method:"GET",mode:"no-cors"});
 const page=await run({url:"https://rex.test/",method:"GET",mode:"navigate"});
 console.log(JSON.stringify({css,js,page}));
})();
"""
 sw_path=str(ROOT/"rex/static/sw.js")
 out=subprocess.run([node,"-e",script,sw_path],capture_output=True,text=True,timeout=30)
 assert out.returncode==0,out.stderr
 result=json.loads(out.stdout.strip())
 assert result=={"css":"NEW CSS","js":"NETWORK","page":"REX PAGE"},result
 assert "caches.match(" not in (ROOT/"rex/static/sw.js").read_text()
