"""Only original 214-D display is eligible. Whole function matches are diagnostics only."""
from source import *
from predict import rank
import keyword,sys
FUN=(ast.FunctionDef,ast.AsyncFunctionDef)
SCOPES=(*FUN,ast.ClassDef,ast.Lambda,ast.GeneratorExp,ast.ListComp,ast.SetComp,ast.DictComp)
SIMPLE=(ast.Assign,ast.AnnAssign,ast.AugAssign,ast.Expr,ast.Raise,ast.Return,ast.Delete,ast.Assert)
def nodes(v):
 if isinstance(v,SCOPES):return
 yield v
 for child in ast.iter_child_nodes(v):yield from nodes(child)
def index(txt):
 out=collections.defaultdict(list)
 def visit(n,k):
  if isinstance(n,(*FUN,ast.ClassDef)):k=(*k,n.name)
  if isinstance(n,FUN):out['.'.join(k)].append(n)
  for ch in ast.iter_child_nodes(n):visit(ch,k)
 visit(ast.parse(txt),());return out
def blank(n):
 return isinstance(n,ast.Expr) and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str)
def parts(s):
 if blank(s):return []
 return [t for t in nodes(s) if isinstance(t,(*SIMPLE,ast.expr)) and not isinstance(t,ast.Expr)]
def blocks(fn):
 for v in [fn,*(n for s in fn.body for n in nodes(s))]:
  for _,b in ast.iter_fields(v):
   if isinstance(b,list) and b and all(isinstance(n,ast.stmt) for n in b):yield b
def shape(t):return ast.dump(t,include_attributes=False).replace('ctx=Store()','ctx=Load()')
def trim(s):
 s=s.strip()
 if re.match(r'^(if|elif|while)\s+',s):s=s.split(None,1)[1].removesuffix(':').strip()
 return s
def parse(s):
 s=trim(s)
 if not s or len(s)>4096:return None
 try:
  b=ast.parse(s).body
  if len(b)!=1 or not isinstance(b[0],SIMPLE) or blank(b[0]):return None
  return shape(b[0].value if isinstance(b[0],ast.Expr) else b[0])
 except (SyntaxError,ValueError,RecursionError):return None
def token(t):
 if isinstance(t,ast.Name):return t.id
 if isinstance(t,ast.Attribute):
  z=token(t.value);return z+'.'+t.attr if z else ''
 return ''
def named(t,obj):
 return not obj or any(token(x)==obj or isinstance(x,ast.Attribute) and x.attr==obj for x in nodes(t))
def span(t):return [t.lineno,t.col_offset,t.end_lineno,t.end_col_offset]
def local_edges(fn,rel):
 # Scope: simple finite syntax; no control-flow graph or alias resolution.
 if rel=='guard':
  for s in fn.body:
   for n in nodes(s):
    if not isinstance(n,(ast.If,ast.While)):continue
    for b in n.body:
     if isinstance(b,SIMPLE):
      for y in parts(b):yield n.test,y,n.lineno,b.end_lineno
 elif rel=='handoff':
  for s in fn.body:
   for n in nodes(s):
    if not isinstance(n,ast.Call):continue
    for arg in n.args+[v.value for v in n.keywords]:
     for x in parts(arg):
      for y in (n.func,n):yield x,y,n.lineno,n.end_lineno
 elif rel=='flow':
  excluded={k for s in fn.body for n in nodes(s) if isinstance(n,(ast.Nonlocal,ast.Global)) for k in n.names}
  for block in blocks(fn):
   for a,f in enumerate(block):
    if not (isinstance(f,ast.Assign) and len(f.targets)==1 and isinstance(f.targets[0],ast.Name)):continue
    obj=f.targets[0].id
    if obj in excluded:continue
    for g in block[a+1:]:
     if not isinstance(g,SIMPLE) or any(isinstance(n,ast.NamedExpr) for n in nodes(g)):break
     for y in parts(g):
      if any(isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load) and n.id==obj for n in nodes(y)):
       for x in (f,f.targets[0],f.value):yield x,y,f.lineno,g.end_lineno
     if isinstance(g,(ast.Return,ast.Raise)) or any(isinstance(n,ast.Name) and n.id==obj and not isinstance(n.ctx,ast.Load) for n in nodes(g)):break
def lookup(c,fn,seen,X,Y,N):
 terms={s for s in (X,Y,N) if s};obj=c['subject'].strip()
 matches=collections.defaultdict(list);d={}
 for s in fn.body:
  for n in parts(s):
   # Restrict untyped search to operations on actually visible lines.
   if all(i in seen for i in range(n.lineno,n.end_lineno+1)):
    u=shape(n)
    if u in terms:matches[u].append(n)
 def best(t):
  if not t:return []
  return min((span(x)+span(y) for x in matches[X] for y in matches[t]
              if span(x)!=span(y) and (named(x,obj) or named(y,obj))
              and all(i in seen for i in range(min(x.lineno,y.lineno),max(x.end_lineno,y.end_lineno)+1))),
             key=lambda v:rank(v,c['line']),default=[])
 raw=[best(Y),best(N)]
 P1,P2,V1,V2=set(),set(),set(),set()
 for x,y,lo,hi in local_edges(fn,c['relation']):
  if type(x) not in (*SIMPLE,ast.Name,ast.Attribute,ast.Call) and not isinstance(x,ast.expr):continue
  if shape(x)!=X:continue
  k=shape(y)
  if k not in (Y,N) or not (named(x,obj) or named(y,obj)) or span(x)==span(y):continue
  v=tuple(span(x)+span(y))
  W,T=(P1,V1) if k==Y else (P2,V2)
  W.add(v)
  if all(i in seen for i in range(lo,hi+1)):T.add(v)
 def stats(p,n):return [len(p),len(n),sum(x[:4]==y[:4] and x[4:]!=y[4:] for x in p for y in n)]
 return sorted(V1),sorted(V2),stats(P1,P2)+stats(V1,V2),raw
def lexical(s,seen):
 parts=re.findall(r'\w+|[^\s\w]',trim(s))
 if not parts:return []
 rx=re.compile(r'\s*'.join(map(re.escape,parts)));out=[]
 for n,line in seen.items():
  for m in rx.finditer(line):out.append([n,len(line[:m.start()].encode()),n,len(line[:m.end()].encode())])
 return out
def textpair(x,y,seen,hint):
 if not x or not y:return []
 return min((a+b for a in lexical(x,seen) for b in lexical(y,seen) if a!=b
             and all(k in seen for k in range(min(a[0],b[0]),max(a[2],b[2])+1))),
            key=lambda v:rank(v,hint),default=[])
def query(c,keys,cards,docs,tables):
 key=c['path'],c['symbol'];obj=c['subject'].strip()
 q=dict(k=keys.index(key) if key in keys else -1,r=c['relation'],a=c['line'],s='ok',
        d='present' if c['reject'].strip() else 'empty',h=[0]*6,p=[],n=[],l=[[],[]],u=[[],[]],v=[])
 def skip(r):q['s']=r;return q
 if DENY.search(key[0]):return skip('screened')
 if q['k']==-1:return skip('no_card')
 if c['relation'] not in ('guard','flow','handoff'):return skip('unspecified')
 seen=visible(cards[q['k']],docs[key[0]]);q['v']=list(seen)
 owners=tables[key[0]].get(key[1],[])
 if len(owners)!=1:return skip('ambiguous_owner' if len(owners)>1 else 'no_exact_owner')
 fn=owners[0]
 if not fn.lineno<=min(seen)<=max(seen)<=fn.end_lineno:return skip('owner_span')
 X,Y,N=map(parse,(c['when'],c['effect'],c['reject']))
 if c['reject'].strip():
  if c['reject'].strip()==c['effect'].strip() or (N and N==Y):q['d']='same';N=None
  elif not N:q['d']='unparsed'
 q['l']=[textpair(c['when'],c['effect'],seen,c['line']),
         textpair(c['when'],c['reject'],seen,c['line']) if q['d']!='same' else []]
 if not X or not Y:return skip('invalid_pair')
 if obj and not all(t.isidentifier() and not keyword.iskeyword(t) for t in obj.split('.')):return skip('invalid_object')
 q['p'],q['n'],q['h'],q['u']=lookup(c,fn,seen,X,Y,N)
 return q
def main(*args):
 out=args[-1];z=[];ledger=[]
 for i,lead,sig,keys,cards,checks,texts in records(*args[:-1]):
  tables={p:index(src) for p,src in texts.items()}
  lead['q']=[query(c,keys,cards,texts,tables) for c in checks]
  z.append(lead);ledger.append(sig)
 v=encode(z);info=dict(commit=PIN,input_chain=sha(encode(ledger)),projection=sha(v))
 (out/'features.jsonl').write_bytes(v);(out/'origin.json').write_text(j(info)+'\n')
 print(j(info))
if __name__=='__main__':main(*map(P,sys.argv[1:]))
