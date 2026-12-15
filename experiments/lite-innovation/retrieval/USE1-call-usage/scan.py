"""USE1. Source files and Issue strings are data only. No project import or execution."""
from pathlib import Path
import ast,builtins,concurrent.futures,keyword,math,re,sys,warnings
from collections import Counter,defaultdict
sys.path.insert(0,str(Path(__file__).resolve().parent))
from inputs import BAD,HIDE,GUARD,lineok,cases,tree,js
from replay import choose
warnings.filterwarnings('ignore',category=SyntaxWarning)
FNS=(ast.FunctionDef,ast.AsyncFunctionDef)
NEST=(*FNS,ast.ClassDef,ast.Lambda)
SKIP=re.compile(r'__\w+__|;|\\|\b(?:import|with|raise|globals|locals|getattr|setattr|input|settrace|breakpoint|compile|eval|exec|memoryview)\b')
STOP=set(keyword.kwlist)|set('the and that this now more than before not you are for our then new was have should had such same after like would will does but with out can from contains all into most let here use get set got find occurs may code import print def class true false raise self none return pass try while except elif else when which has isinstance any method type name index value values other example only object python line example data one file'.split())
IDENT=re.compile(r'[a-zA-Z_][a-zA-Z_0-9]{2,80}')
def lex(s):return (x for x in IDENT.findall(s.lower()) if x not in STOP)
def bm25(txt,tf):
 q=set(lex(txt));n=len(tf);df=Counter(w for t in tf for w in q&t.keys())
 lens=[sum(t.values())for t in tf];avg=sum(lens)/n or 1
 return [round(sum(math.log((n+1)/(.5+df[w]))*2.2*t[w]/(t[w]+1.2*(.25+.75*L/avg))for w in sorted(q&t.keys())),7)for t,L in zip(tf,lens)]
def good(s):return bool(s)and not BAD.match(s)and not HIDE.search(s)and not GUARD.search(s)
def origin(o):
 if isinstance(o,(ast.Name,ast.Attribute)):return 'ref'
 if isinstance(o,ast.Subscript):return 'index'
 if isinstance(o,ast.Call):return 'call'
 if isinstance(o,(ast.List,ast.Tuple,ast.Set,ast.Dict)):return 'container'
 if isinstance(o,ast.Constant):return 'literal'
 if isinstance(o,(ast.Compare,ast.BinOp,ast.BoolOp,ast.UnaryOp)):return 'operator'
def usage(c,p):
 if isinstance(p,(ast.Assign,ast.AnnAssign,ast.AugAssign,ast.NamedExpr))and c is p.value:return 'assign'
 if isinstance(p,ast.Expr):return 'standalone'
 if isinstance(p,(ast.Return,ast.Yield,ast.YieldFrom)):return 'return'
 if isinstance(p,ast.keyword):return 'arg'
 if isinstance(p,ast.Call)and c is not p.func:return 'arg'
 if isinstance(p,ast.Attribute)and p.value is c:return 'attribute'
 if isinstance(p,ast.Subscript):return 'subscript'if p.value is c else 'selector'
 if isinstance(p,(ast.If,ast.While,ast.IfExp,ast.Assert))and p.test is c:return 'condition'
 if isinstance(p,(ast.List,ast.Tuple,ast.Set,ast.Dict)):return 'container'
 if isinstance(p,(ast.BinOp,ast.UnaryOp,ast.BoolOp,ast.Compare)):return 'operator'
 if isinstance(p,(ast.For,ast.AsyncFor,ast.comprehension))and c is p.iter:return 'iteration'
def points(body):
 # Keep direct expression parents, do not descend through another named or anonymous definition.
 stack=[(k,None)for k in reversed(body)]
 while stack:
  c,p=stack.pop()
  if isinstance(c,NEST):continue
  if isinstance(c,ast.Call):yield c,p
  stack.extend((a,c)for a in reversed(list(ast.iter_child_nodes(c))))
def trace(c,p,query=False):
 if isinstance(c.func,ast.Name):
  name=c.func.id
  if name in vars(builtins):return
 elif isinstance(c.func,ast.Attribute):name=c.func.attr
 else:return
 if not good(name)or any(isinstance(o,ast.Starred)for o in c.args)or any(not good(k.arg)for k in c.keywords):return
 kws=tuple(sorted(k.arg for k in c.keywords))
 if len(set(kws))!=len(kws):return
 shape=(len(c.args),kws)
 use=usage(c,p)
 if query and not use:return
 for slot,o in [*enumerate(c.args),*((k.arg,k.value)for k in c.keywords)]:
  kind=origin(o)
  if query and not kind:continue
  yield (name,slot,kind,use,shape)
def patterns(text):
 out=[];seen=set()
 for v in text.splitlines():
  t=re.sub(r'^(?:>>>|In\s*\[\d+\]\s*:)\s*','',v.strip(' \t\r\n\x60'))
  if len(t)>550 or '('not in t or not t.isprintable()or not lineok(t)or SKIP.search(t):continue
  try:root=ast.parse(t)
  except (RecursionError,ValueError,SyntaxError,OverflowError):continue
  if len(root.body)!=1 or not isinstance(root.body[0],(ast.Assign,ast.AnnAssign,ast.Return,ast.Expr,ast.Assert))or sum(1 for _ in ast.walk(root))>160:continue
  for c,p in sorted(points(root.body),key=lambda t:(t[0].col_offset,-t[0].end_col_offset)):
   for t in trace(c,p,True):
    if t[:4]in seen:continue
    out.append(t);seen.add(t[:4])
 return out
def topdefs(tree):
 for f in tree.body:
  if isinstance(f,FNS)and good(f.name):yield f
  if isinstance(f,ast.ClassDef)and good(f.name):
   for k in f.body:
    if isinstance(k,FNS)and good(k.name):yield k
def witnesses(s,qs,index,bad,stats):
 try:root=ast.parse(s)
 except (ValueError,OverflowError,SyntaxError,RecursionError):stats['parse_skips']+=1;return {}
 stats['parsed']+=1
 defs=list(topdefs(root));named={m.name for m in defs if m.lineno not in bad}
 stats['definitions']+=len(defs)
 byq=defaultdict(set)
 for f in defs:
  if f.lineno in bad:continue
  local=defaultdict(set)
  for c,p in points(f.body):
   k=c.func.id if isinstance(c.func,ast.Name)else c.func.attr if isinstance(c.func,ast.Attribute)else None
   if k not in index:continue
   if any(t in bad for t in range(c.lineno,c.end_lineno+1)):continue
   for name,slot,kind,use,form in trace(c,p):
    for j in index[name].get(slot,()):
     a=qs[j]
     b=int(kind==a[2])+2*int(use==a[3])+4*int(form==a[4])
     local[j].add(b)
  for j,v in local.items():byq[j].add(tuple(sorted(v)))
 return {j:(int(qs[j][0]in named),sorted(group))for j,group in byq.items()}
def probe(arg):
 row,text,files,meta,path=arg
 if row['guard']:return row
 qs=patterns(text);row['n']=len(files);row['queries']=[['p'if isinstance(q[1],int)else 'k',q[2],q[3]]for q in qs]
 if not qs:return row
 index=defaultdict(lambda:defaultdict(list))
 for j,q in enumerate(qs):index[q[0]][q[1]].append(j)
 tf=[Counter()for _ in files];answers=[[]for _ in qs];stats=Counter()
 for i,s in tree(files,meta,path,stats):
  goodlines=[];bad=set()
  for n,t in enumerate(s.splitlines(),1):
   if lineok(t):goodlines.append(t)
   else:bad.add(n)
  tf[i]=Counter(lex('\n'.join(goodlines)))
  if not any(k in s for k in index):stats['no_name']+=1;continue
  for j,(decl,groups)in witnesses(s,qs,index,bad,stats).items():answers[j].append((i,decl,groups))
 row['stats']=dict(sorted(stats.items()))
 row['matches']=[sorted(v)for v in answers]
 row['bm']=bm25('\n'.join(t for t in text.splitlines()if lineok(t)),tf)
 row['choice']=choose(row)
 return row
if __name__=='__main__':
 assert __debug__ and sys.version_info[:2]==(3,12)
 with concurrent.futures.ProcessPoolExecutor(max_workers=2)as pool:
  for row in pool.map(probe,cases(Path(sys.argv[1]).resolve())):print(js(row),flush=True)
