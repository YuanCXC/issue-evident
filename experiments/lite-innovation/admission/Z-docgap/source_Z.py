"""Local pre-fix docstring/implementation distinction; no source or test execution."""
from source_U import CACHE,SPECS,CHECK,files,located
from static_J import own
from bench import *
import ast
def feature(x):
 spec=SPECS[x.iid];assert spec[2]==x.p['snapshot_id'] and filehash(CACHE/(x.iid+'.tgz'))==CHECK[x.iid]
 by=defaultdict(list)
 for k in x.by:
  if k[0].endswith('.py'):by[k[0]].append(k)
 corpus={};freq=Counter();stats=Counter()
 for path,src in files(x.iid,spec[1],set(by),CACHE):
  stats['files']+=1
  try:db=located(src)
  except (UnicodeError,SyntaxError,RecursionError,ValueError):stats['parse_skip']+=1;continue
  for k in by[path]:
   fns=[f for f in db.get(k[1],[]) if any(f.lineno<=ln<=f.end_lineno for ln in x.lib[x.rank[k]]['source_lines'])]
   if len(fns)!=1:continue
   f=fns[0];doc=ast.get_docstring(f,clean=False) or ''
   if doc:stats['docs']+=1
   dt=words(doc)&x.q;ct=words(k[1])&x.q
   ignore=f.body[0].value if doc else None
   tokens=set()
   for node in own(f):
    if isinstance(node,ast.Name):tokens.add(node.id)
    if isinstance(node,ast.Attribute):tokens.add(node.attr)
    if isinstance(node,ast.arg):tokens.add(node.arg)
    if isinstance(node,ast.Constant) and node is not ignore and isinstance(node.value,str):tokens.add(node.value)
   ct|=words(' '.join(sorted(tokens)))&x.q
   freq.update(dt|ct);corpus[k]=(dt,ct)
 stats['definitions']=len(corpus)
 idf={w:math.log((1+len(corpus))/(1+v)) for w,v in freq.items()}
 def support(ts):return round(sum(idf[w] for w in sorted(ts)),9)
 scores={}
 for k,(doc,code) in corpus.items():
  if k in x.seen:continue
  promise=support(doc-code);anchor=support(doc&code);impl=support(code-doc)
  gap=min(promise,anchor)
  vals=(gap,promise,anchor,support(doc),support(code),support(doc|code),min(impl,anchor),min(support(doc),support(code)))
  if any(vals):scores[k]=vals
 return scores,dict(stats)
