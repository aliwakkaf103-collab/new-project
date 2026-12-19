import re,pathlib
CSS=pathlib.Path(__file__).resolve().parents[1]/"rex/static/styles.css"
def css(): return CSS.read_text()
def test_no_font_below_0875rem():
 sizes=[float(x) for x in re.findall(r"font-size: (0?\.\d+)rem",css())]
 assert sizes and min(sizes)>=0.875
def test_touch_targets_44px():
 s=css(); assert s.count("min-height: 44px")>=4
def test_inputs_1rem_no_ios_zoom():
 assert "min-height: 44px; font-size: 1rem" in css()
def test_dark_scheme_present():
 assert "prefers-color-scheme: dark" in css()
def test_rtl_logical_properties_kept():
 s=css(); assert "inset-inline" in s and "margin-inline" in s

def _lum(h):
 h=h.lstrip("#"); c=[int(h[i:i+2],16)/255 for i in (0,2,4)]
 c=[x/12.92 if x<=0.03928 else ((x+0.055)/1.055)**2.4 for x in c]
 return .2126*c[0]+.7152*c[1]+.0722*c[2]
def _contrast(a,b):
 hi,lo=sorted([_lum(a),_lum(b)],reverse=True); return (hi+.05)/(lo+.05)
def test_dark_text_contrast_at_least_aa():
 # dark overrides: primary/user text, danger text, pill/secondary text
 for fg,bg in [("#0d3529","#4cc39a"),("#2b0d0d","#e08a8a"),("#cdeede","#1e4536"),("#e8f2ec","#183028")]:
  assert _contrast(fg,bg)>=4.5,(fg,bg)
 s=css(); assert ".primary, .message.user { color: #0d3529; }" in s
 assert ".status-pill, .secondary, .checks { color: #cdeede; }" in s
def test_checkbox_not_stretched_by_input_min_height():
 s=css(); assert ".checkbox input { width: 22px; height: 22px; min-height: 0;" in s
 assert ".checkbox { display: flex; align-items: center; gap: 8px; min-height: 44px; }" in s

def test_input_border_visible_both_schemes():
 # Instinct baseline 2026-12-20: input border weak; >=3:1 non-text contrast
 assert _contrast("#6b877a","#ffffff")>=3
 assert _contrast("#6b877a","#12261f")>=3
 s=css(); assert "border: 1px solid #6b877a" in s
 assert "border-color: #6b877a" in s
