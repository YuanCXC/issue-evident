"""Locate static failure-message emitters, then their same-owner callers; no dynamic claims."""
from source_U import CACHE,SPECS,CHECK,files,located
from static_J import own
from bench import *
import ast
ERROR=re.compile(r'(?<!\w)([A-Za-z_]\w*(?:Error|Exception|Warning))\b')
def leaf(t):
 if isinstance(t,ast.Name):return t.id
 if isinstance(t,ast.Attribute):return t.attr
 return ''
def inspect_function(node,qn,wanted,query):
 owner=qn.rpartition('.')[0];calls=set();events=set();untyped=set()
 for n in own(node):
  if isinstance(n,ast.Call):
   fn=n.func
   if isinstance(fn,ast.Name):calls.add(fn.id)
   elif isinstance(fn,ast.Attribute) and isinstance(fn.value,ast.Name) and fn.value.id in ('self','cls') and owner:calls.add(owner+'.'+fn.attr)
  if isinstance(n,ast.Raise) and isinstance(n.exc,ast.Call):
   kind=leaf(n.exc.func);body=n.exc
  elif isinstance(n,ast.Call) and leaf(n.func) in ('warn','warn_explicit'):
   body=n;category=next((kv.value for kv in n.keywords if kv.arg=='category'),None)
   kind=leaf(category) if category is not None else leaf(n.args[1]) if len(n.args)>1 else 'UserWarning'
  else:continue
  if not kind:continue
  tags=set()
  for v in ast.walk(body):
   if isinstance(v,ast.Constant) and isinstance(v.value,str):tags.update(words(v.value))
  events.add((kind,tuple(sorted(tags&query))))
 return events,calls
def extract_v(x):
 spec=SPECS[x.iid];assert spec[2]==x.p['snapshot_id']
 wanted=set(ERROR.findall(x.p['issue']))
 stats={'symptoms':len(wanted),'files':0,'definitions':0,'parse_errors':0,'emitters':0,'callers':0}
 if not wanted:return {},stats
 assert filehash(CACHE/(x.iid+'.tgz'))==CHECK[x.iid]
 by=defaultdict(list)
 for k in x.by:
  if k[0].endswith('.py'):by[k[0]].append(k)
 feats={};query=x.q-{v.lower() for v in wanted}
 for path,source in files(x.iid,spec[1],set(by),CACHE):
  stats['files']+=1
  try:db=located(source)
  except (UnicodeError,RecursionError,SyntaxError,ValueError):stats['parse_errors']+=1;continue
  events={};links={}
  for k in by[path]:
   rows=x.lib[x.rank[k]]['source_lines']
   fns=[fn for fn in db.get(k[1],[]) if any(fn.lineno<=a<=fn.end_lineno for a in rows)]
   if len(fns)!=1:continue
   stats['definitions']+=1
   events[k],links[k]=inspect_function(fns[0],k[1],wanted,query)
  names={k[1]:k for k in events}
  def support(pairs):
   return (max([len(v) for kind,v in pairs if kind in wanted]+[0]),int(any(kind in wanted for kind,v in pairs)),max([len(v) for kind,v in pairs]+[0]))
  for k,e in events.items():
   direct=support(e)
   bound={names[v] for v in links[k] if v in names and names[v]!=k}
   propagated=support([z for j in bound for z in events[j]])
   stats['emitters']+=int(direct[0]>0)
   stats['callers']+=int(propagated[0]>0)
   if k in x.seen:continue
   scores=(*propagated,*direct,max(direct[0],propagated[0]),int(bool(bound)))
   if any(scores):feats[k]=scores
 return feats,stats
