import re
import sys


def esc(s):
    return re.sub(r'([\\#$*_`@<>\[\]~])', r'\\\1', s)
def inline(s):
    out=[];pos=0
    for m in re.finditer(r'`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)]+)\)',s):
        out.append(esc(s[pos:m.start()]))
        if m.group(1) is not None: out.append('#raw("%s")'%m.group(1).replace('\\','\\\\').replace('"','\\"'))
        elif m.group(2) is not None: out.append('#strong[%s]'%esc(m.group(2)))
        else: out.append(esc(m.group(3)))
        pos=m.end()
    out.append(esc(s[pos:]));return ''.join(out)
def conv(md):
    L=md.split('\n');o=[];i=0
    o.append('''#set page(paper:"a4",margin:16mm,numbering:"1")
#set text(font:("Noto Naskh Arabic","Noto Sans Arabic","DejaVu Sans"),lang:"ar",dir:rtl,size:10.5pt)
#set par(justify:false,leading:0.8em)
#show raw: set text(font:"DejaVu Sans Mono",size:8.5pt,dir:ltr)
#show heading.where(level:1): set text(size:20pt)
#show heading.where(level:2): it => block(above:1.4em,below:.7em,breakable:false)[#text(size:15pt,weight:"bold")[#it.body]#line(length:100%,stroke:.5pt+gray)]
#show heading.where(level:3): set text(size:12pt)
''')
    while i<len(L):
        l=L[i]
        if l.startswith('|'):
            rows=[]
            while i<len(L) and L[i].startswith('|'):
                cells=[c.strip() for c in L[i].strip().strip('|').split('|')]
                if not all(re.fullmatch(r':?-+:?',c) for c in cells): rows.append(cells)
                i+=1
            n=len(rows[0])
            o.append('#table(columns:%d,stroke:.4pt+gray,inset:4pt,align:right,table.header(%s),%s)\n'%(n,
              ','.join('[#strong[%s]]'%inline(c) for c in rows[0]),
              ','.join('['+inline(c)+']' for r in rows[1:] for c in (r+['']*(n-len(r)))[:n])))
            continue
        m=re.match(r'(#+)\s+(.*)',l)
        if m: o.append('%s %s\n'%('='*len(m.group(1)),inline(m.group(2))))
        elif re.match(r'\s*-\s+',l): o.append('- '+inline(re.sub(r'^\s*-\s+','',l)))
        elif re.match(r'\d+\.\s',l): o.append('+ '+inline(re.sub(r'^\d+\.\s+','',l)))
        elif l.strip()=='---': o.append('#line(length:100%,stroke:.5pt+gray)')
        elif l.strip()=='': o.append('')
        else: o.append(inline(l)+'\n')
        i+=1
    return '\n'.join(o)
if __name__=='__main__':
    open(sys.argv[2],'w').write(conv(open(sys.argv[1]).read()))
