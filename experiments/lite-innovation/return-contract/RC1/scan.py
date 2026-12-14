"""RC1 offline extraction. Input tree must hold the pinned materials; no loading subject modules."""
import ast,collections,gzip,io,json,re,sys,tarfile,warnings
from collections import Counter,defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import io_ds as b
from observe import GUARD,STRICT,marks,CALLWORD,BAD,FORBID
from contracts import Module,analyze
RDHASH='9f5867f56e6da55fd50d6b34f6653d2fcc522b43517fcdc84e1a7b0e4912295d'
def setup(home):
 p=home/'admission-ai/cache';b.ROOT=p;b.ARCH=home/'retrieval/downstream'
 cases,b.PINS=b.provenance(home/'terminal/origin/cohort.json',home/'retrieval/git-tree.json')
 b.CASES={i:v for i,v in cases.items()if v['split']=='discovery'}
 order=b.cohort_order(b.CASES)
 old=[json.loads(ln)for ln in b.check(home/'slice/RD1-public/observations.jl',RDHASH).splitlines()]
 assert len(order)==len(old)==177 and sum(t['blocked']for t in old)==6
 assert all(t['g']==b.root_group(b.CASES,i)for i,t in zip(order,old))
 allowed={i:b.CASES[i] for i,x in zip(order,old)if not x['blocked']}
 valid={}
 for i in allowed:
  packet=load(i)
  if not GUARD.search(issue(packet)):valid[i]=allowed[i]
 b.Q=b.table(b.check(home/'admission-next2/results/Q.jsonl',b.QHASH),valid,lambda x:x['arms']['no_missing'])
 b.ORIG=b.table(b.blob(p/b.D,b.PINS[b.D]),valid,lambda x:{k:x['arms']['D'][k]for k in ('table','estimate','sha256')})
 b.EXTRA=b.table(b.blob(p/b.E,b.PINS[b.E]),valid,lambda x:x['extra'])
 b.IFACE=json.loads(b.blob(p/b.INT,b.PINS[b.INT]))
 b.HEADER='<|im_start|>system\n'+b.IFACE['request_config']['system']+'<|im_end|>\n<|im_start|>user\n'
 b.END='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
 sys.path.insert(0,str((p/'deps').resolve()))
 import tokenizers
 assert tokenizers.__version__=='0.22.1'
 b.check(p/'tokenizer.json',b.THASH);b.TOK=tokenizers.Tokenizer.from_file(str(p/'tokenizer.json'))
 return [(j,i,x,i in valid)for j,(i,x)in enumerate(zip(order,old))]
def load(i):
 path=b.P+i+'.json.gz';m=json.loads(gzip.decompress(b.blob(b.ROOT/path,b.PINS[path])))
 assert m['iid']==i and m['snapshot_id']==b.CASES[i]['snapshot_id']and b.CASES[i]['split']=='discovery'
 return m
def issue(p):return json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
def inspect(i,pool,lib,keys,by,counts):
 if not pool:return {}
 meta=b.CASES[i];filename=b.ARCH/(i+'.tgz')
 assert filename.stat().st_size<80000000
 raw=b.check(filename,meta['archive']);counts['archives']+=1
 files=defaultdict(list)
 for r in sorted(pool):
  path,q=keys[r]
  if not b.safe(path)or any(BAD.match(t)for t in q.split('.')):counts['filtered']+=1;continue
  files[path].append(r)
 db={};seen=set()
 with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz')as t:
  for o in t:
   prefix,_,p=o.name.partition('/')
   assert prefix==meta['repo'].split('/')[-1]+'-'+meta['commit']and '..'not in p.split('/') and not p.startswith('/')
   if p not in files or not o.isfile()or o.size>4000000:continue
   assert not o.issym()and not o.islnk()and p not in seen
   seen.add(p);counts['bytes']+=o.size;assert counts['bytes']<=180000000
   try:
    src=t.extractfile(o).read().decode('utf-8-sig');root=ast.parse(src)
   except (SyntaxError,ValueError,UnicodeError,RecursionError):counts['skipped']+=len(files[p]);continue
   lines=src.replace('\r\n','\n').replace('\r','\n').split('\n')
   lookup=defaultdict(list)
   def walk(n,names=()):
    if isinstance(n,(*b.FN,ast.ClassDef)):
     names=names+(n.name,)
     if isinstance(n,b.FN):lookup[n.name].append(('.'.join(names),n))
    for child in ast.iter_child_nodes(n):walk(child,names)
   walk(root)
   counts['files']+=1;module=Module(root)
   for r in files[p]:
    f=b.bind(lines,lookup,keys[r],[lib[j]for j in by[r]])
    if not f:counts['unverified']+=1;continue
    db[r]=analyze(module,f)
   if len(seen)==len(files):break
 counts['missing']=sum(len(files[p])for p in files.keys()-seen)
 counts['verified']=len(db)
 assert sum(counts[x]for x in ('filtered','skipped','missing','verified','unverified'))==len(pool)
 return db
def main(arg):
 j,i,old,allowed=arg
 out=dict(id=j,repo=old['g'],guard='rd1'if old['blocked']else 'additional' if not allowed else None)
 if not allowed:return out
 pk=load(i);text=issue(pk);assert not GUARD.search(text)
 obs=marks(text)
 # Very generous: every matched call-shaped token, no binding, arguments or observation required.
 tok=Counter(n for n in CALLWORD.findall(text)if not BAD.match(n)and not FORBID.search(n))
 lib=pk['library']+b.EXTRA[i];q=b.words(text)
 keys,lids,by,_,rare=b.batches(lib,len(pk['bound']),q)
 assert sorted(set(keys))==list(map(tuple,pk['bound']))
 leaves=defaultdict(list)
 for r,k in enumerate(keys):
  name=k[1].split('.')[-1]
  if name in tok:leaves[name].append(r)
 ob=defaultdict(list)
 for i0,ch,call,w in obs:
  assert call[-1]in tok and (ch in STRICT)==(w is not None)
  ob[call[-1]].append([ch,w])
 stats=Counter();pool={r for group in leaves.values()for r in group}
 db=inspect(i,pool,lib,keys,by,stats)
 base=b.ORIG[i];orig=base['table'];edits=b.Q[i]['swaps']
 assert b.meter(i,text,lib,orig)==(base['sha256'],base['estimate'])
 table=list(orig);existing={lids[x]for x in orig}
 assert len(existing)==len(orig)
 for pos,card in edits:table[pos]=card
 assert b.meter(i,text,lib,table)==(b.Q[i]['hash'],b.Q[i]['tokens'])
 if len(edits)==2:
  z=edits[1][0];lim=b.costs(b.render(lib[orig[z]],z))
  fixed={lids[c]for n,c in enumerate(table)if n!=z}
  assert len(fixed)==len(orig)-1
  qid=lids[edits[1][1]];did=lids[orig[z]]
 def option(r):
  ans=dict(in_D=int(r in existing),in_Q=int(len(edits)==2 and r==qid),relax=0,fit=0,meter=None,prop=db.get(r))
  if len(edits)!=2 or r in fixed:return ans
  reg=b.legal(lib,by[r],z,lim,rare)
  if not reg:return ans
  card,_,_=reg
  t=list(table);t[z]=card
  cost=b.costs(b.render(lib[card],z));assert all(x<=y for x,y in zip(cost,lim))
  total=b.meter(i,text,lib,t)[1];ans['meter']=cost+[total]
  if total>base['estimate']:return ans
  ans['relax']=1
  if r not in existing:ans['fit']=1
  return ans
 groups=[]
 for name in sorted(leaves.keys()|ob.keys()):
  choices=[option(r)for r in leaves[name]]
  groups.append(dict(n=tok[name],obs=ob[name],cand=choices))
 old_seen=sum(x[0]=='seen'for x in old['records'])
 out.update(old_seen=old_seen,groups=groups,trace=dict(stats),vocab=len(tok),nslots=len(edits),caps=lim+[base['estimate']]if len(edits)==2 else None)
 return out
if __name__=='__main__':
 assert __debug__ and sys.version_info[:2]==(3,12)
 import concurrent.futures
 work=setup(Path(sys.argv[1]).resolve())
 with concurrent.futures.ProcessPoolExecutor(max_workers=2)as pool:
  for row in pool.map(main,work):print(b.js(row),flush=True)

