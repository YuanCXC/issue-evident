"""New identity discovery from lexical source graph. No labels or target code execution."""
from policy import *
from static_J import files,own,FUN
import ast,tokenize,io,warnings
warnings.filterwarnings('ignore',category=SyntaxWarning)
ROOT=Path(os.environ.get('PREFX_CACHE','snapshots'))
SOURCE=json.loads(Path('static_manifest.json').read_text())
DIGEST=json.loads(Path('source_digests.json').read_text())
def indexes(src):
 tree=ast.parse(src);by=defaultdict(list)
 def visit(scope,path=(),owner=None):
  for t in ast.iter_child_nodes(scope):
   if isinstance(t,FUN):
    s=path+(t.name,);by['.'.join(s)].append((t,owner));visit(t,s,None)
   elif isinstance(t,ast.ClassDef):visit(t,path+(t.name,),path+(t.name,))
   else:visit(t,path,owner)
 visit(tree)
 return {k:v[0] for k,v in by.items() if len(v)==1}
def callgraph(node,owner,decl):
 focus=set();calls=[]
 for t in own(node):
  if isinstance(t,ast.Call):calls.append(t)
  ex=None
  if isinstance(t,(ast.Return,ast.Yield,ast.YieldFrom)):ex=t.value
  if isinstance(t,ast.Raise):ex=t.exc
  if isinstance(t,(ast.Assert,ast.If,ast.IfExp,ast.While)):ex=t.test
  if ex is not None:
   focus.update(v for v in (ex,*own(ex)) if isinstance(v,ast.Call))
 out=[set() for _ in range(4)]
 for t in calls:
  f=t.func;bound=None
  if isinstance(f,ast.Name):short=f.id;bound=short
  elif isinstance(f,ast.Attribute):
   short=f.attr
   if isinstance(f.value,ast.Name) and f.value.id in ('self','cls') and owner:bound='.'.join((*owner,short))
  else:continue
  out[3].add(short)
  if t in focus:out[2].add(short)
  if bound in decl:
   out[1].add(bound)
   if t in focus:out[0].add(bound)
 return out
def decode(src):return src.decode(tokenize.detect_encoding(io.BytesIO(src).readline)[0]).splitlines()
def packcard(k,raw,ln):
 return dict(key=list(k),source_lines=list(ln),text='\n'.join(str(n)+': '+raw[n-1] for n in ln))
def display(x,k,node,raw):
 a=node.lineno;b=node.body[0].lineno
 header=list(range(a,max(a+1,b)))
 while len(header)>1 and (not raw[header[-1]-1].strip() or raw[header[-1]-1].lstrip().startswith('#')):header.pop()
 body=[]
 for t in node.body:
  if isinstance(t,ast.Expr) and isinstance(t.value,ast.Constant) and isinstance(t.value.value,str):continue
  if isinstance(t,(ast.Return,ast.Assign,ast.AnnAssign,ast.AugAssign,ast.Raise,ast.Expr,ast.Assert,ast.Delete)):
   body=list(range(t.lineno,t.end_lineno+1))
  break
 groups=[]
 for nums in [sorted(set(header+body)),header,body]:
  if not nums or len(nums)>x.lmax or nums in groups or max(nums)>len(raw):continue
  groups.append(nums);card=packcard(k,raw,nums);c=render(card,x.seat)
  if x.d.m.count(c['source'])>x.smax or x.d.m.count(compact(c))>x.lim:continue
  return card,c
def mainrow(d,iid,old):
 x=Context(d,iid);profile,sc=geometry(x);assert len(profile)>=2 and x.seat==old['seat']
 repo,rev,snapshot=SOURCE[iid]
 assert x.p['snapshot_id']==snapshot and filehash(ROOT/(iid+'.tgz'))==DIGEST[iid]
 near=tuple(old['methods']['S']['arms']['full']['key']);interval=tuple(old['methods']['S']['arms']['interval']['key'])
 lexical=tuple(old['methods']['S']['arms']['lex']['key'])
 assert max(profile,key=lambda k:(sc['full'](profile[k]),-x.rank[k]))==near
 assert max(profile,key=lambda k:(sc['interval'](profile[k]),-x.rank[k]))==interval
 assert max(profile,key=lambda k:(sc['lex'](profile[k]),-x.rank[k]))==lexical
 def span(k):
  ns=x.lib[x.rank[k]]['source_lines'];return min(ns),max(ns)
 scopes=x.paths;hidden=set(x.keys)|set(map(tuple,x.p['bound']));anchors=x.base[:10]
 new={};prepared={};stats=Counter();allhash=[];sha={}
 for path,src in files(iid,rev,scopes,ROOT):
  stats['files']+=1;sha[path]=hashlib.sha256(src).hexdigest()
  try:decl=indexes(src);raw=decode(src)
  except (SyntaxError,UnicodeError,RecursionError):stats['parse_errors']+=1;continue
  voters=[Counter() for _ in range(4)];loc=[]
  for t in anchors:
   if t[0]!=path or t not in x.by:continue
   loc.append(span(t))
   if t[1] in decl:
    node,owner=decl[t[1]]
    for i,targets in enumerate(callgraph(node,owner,decl)):voters[i].update(targets)
  stats['unique_defs']+=len(decl)
  for name,(node,owner) in decl.items():
   k=(path,name)
   if k in hidden:continue
   stats['unindexed']+=1;allhash.append(digest(compact(k)))
   dc=display(x,k,node,raw)
   if not dc:continue
   stats['affordable']+=1
   card,c=dc;prepared[k]=(card,c)
   lexicalmatch=x.info((words(c['source'])|words(name))&x.weights.keys())
   short=node.name;claims=tuple(v[name if i<2 else short] for i,v in enumerate(voters))
   first=min(card['source_lines']);last=max(card['source_lines'])
   dist=min([abs(first-lo) for lo,hi in loc] or [10**7])
   inter=min([max(0,first-hi,lo-last) for lo,hi in loc] or [10**7])
   new[k]=(*claims,dist,inter,lexicalmatch)
 def proposal(m):return min(new,key=m) if new else None
 def priority(k):return (new[k][4],-new[k][6],k)
 choices={'near':near,'interval':interval,'all_near':near,'all_interval':interval,'lex':lexical}
 for i,arm in enumerate(['full','no_role','no_owner','neither']):
  k=proposal(lambda k:(-new[k][i],priority(k)))
  choices[arm]=k if k and new[k][i]>0 else near
 for arm,ix,ox in [('all_near',4,0),('all_interval',5,3)]:
  incumbent=choices[arm]
  k=proposal(lambda k:(new[k][ix],-new[k][6],k))
  if k and (new[k][ix],-new[k][6])<(profile[incumbent][ox],-profile[incumbent][-1]):choices[arm]=k
 k=proposal(lambda k:(-new[k][6],k))
 if k and new[k][6]>profile[lexical][-1]:choices['lex']=k
 arms={}
 for name,k in choices.items():
  if k in profile:
   a={**x.encode(k),'expanded':False}
  else:
   assert k not in hidden and k[0] in scopes
   j=len(x.lib)
   if k not in x.memo:
    card,c=prepared[k];x.lib.append(card);x.keys.append(k);x.known[k]=(j,c,set())
   a={**x.encode(k),'expanded':True,'ln':prepared[k][0]['source_lines'],'sha':sha[k[0]],'signals':new[k]}
  arms[name]=a
 r=x.result;r.update(arms=arms,stats=dict(stats),allhash=sorted(allhash),admissible=sorted([(digest(compact(k)),[int(t>0) for t in v[:4]]) for k,v in new.items()]))
 return r
def main():
 verify('frozen_M.sha256')
 p=Path('results/S.jsonl')
 assert filehash(p)=='ceceb196971bc70a4779f708c943b5980e1e63e4d7608c1cefad00964d820b43'
 old=readmap(p)
 assert set(SOURCE)==set(DIGEST)=={iid for iid,r in old.items() if not is_prior(iid) and not r['excluded'] and r.get('methods',{}).get('S',{}).get('arms')}
 assert len(SOURCE)==189
 d=Data();total=Counter();t=time.time()
 with Path('results/M.jsonl').open('w',encoding='utf-8') as out:
  for i,iid in enumerate(sorted(SOURCE)):
   result=mainrow(d,iid,old[iid]);total.update(result['stats'])
   out.write(compact(result)+'\n')
   if i%20==0:print(i+1,round(time.time()-t,1),dict(total),flush=True)
 print('processed',dict(total))
 h=filehash('results/M.jsonl');print('sha256',h,flush=True)
 Path('results/M.sha256').write_text(h+'  results/M.jsonl\n')
if __name__=='__main__':main()
