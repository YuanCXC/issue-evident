"""Post hoc goal alignment, reading exact earlier outputs and no new model calls."""
import hashlib,json,gzip,sys
from pathlib import Path
from collections import Counter
def read(p,blob=None):
 b=Path(p).read_bytes()
 if blob:assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()==blob
 rows=list(map(json.loads,b.splitlines()));z={t['iid']:t for t in rows};assert len(z)==len(rows);return z
def mask(i):return hashlib.sha256(('Lite-link:'+i).encode()).hexdigest()[:12]
def sha(b):return hashlib.sha256(b).hexdigest()
def load(d,f='decisions.jl'):
 a=json.load(open(d/'sealed.json'));h=sha((d/f).read_bytes());assert h==a.get('digest',a.get('pred_sha256'))
 return read(d/f),h
def collect(R,A,P):
 Gold=read(A/'gold.jsonl','0436267d090be06c16441c8138d9d722a07079d2')
 Candidate=read(A/'candidates.jsonl','da45951eb0dfd9aeeaa9f745c28dd3fcb4fb10a7')
 Terminal=read(A/'terminal.jsonl','2fbe7f2dd3b35e2dee961ed88b97e08b70b0ac4c')
 V=read(R/'views.jl');assert len(V)==263 and V.keys()==read(R/'cross.jl').keys()
 labels=read(R/'truth.jl');rank=read(R/'pool.jl');I=read(R/'imports.jl')
 pinned=json.load(open(R/'lineage.json'));assert pinned['commit']=='e136f62d289b4b92af3a233667f77d8f6e83e987'
 packets={Path(k).name:h for k,h in pinned['inputs'].items() if '/194-' in k and '/packets/' in k}
 result={}
 for i in sorted(V):
  f=i+'.json.gz';b=(P/f).read_bytes();assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()==packets[f]
  pkt=json.loads(gzip.decompress(b));assert pkt['iid']==i and pkt['snapshot_id']==Gold[i]['snapshot_id']
  gold=set(map(tuple,Gold[i]['targets']));cand=set(map(tuple,Candidate[i]['covered']['D']));term=set(map(tuple,Terminal[i]['hits']))
  bound=set(map(tuple,pkt['bound']));lib={tuple(c['key']) for c in pkt['library']};assert term<=cand<=gold and cand<=bound<=lib
  assert not rank[i]['skip'] and len(gold)==Terminal[i]['gold']
  gold_file=labels[i]['file'];assert {t[0] for t in gold}<={gold_file}
  old=rank[i]['files'][:10]+I[i]['extra'];assert len(set(old))==len(old)==15
  result[i]=dict(target=gold_file,old=old,views=V[i]['files'],hits=gold_file in old,
                 metrics=dict(issues=1,no_function=int(not gold),functions=len(gold),
                              absent_bound=len(gold-bound),absent_library=len(gold-lib),
                              absent_candidate=len(gold-cand),in_candidate=len(cand),in_terminal=len(term),absent_terminal=len(gold-term)))
 return result
def aggregate(g,ids):
 keys=next(iter(g.values()))['metrics'].keys()
 return {k:sum(g[i]['metrics'][k] for i in ids) for k in keys}
def run(R,A,P,Ma,Mb,Mc,Md,Me,Mf,Ha,Hb,Hc,Hd):
 g=collect(R,A,P);w={i for i in g if g[i]['hits']};m=set(g)-w
 report=dict(all=aggregate(g,set(g)),old_hit=aggregate(g,w),old_miss=aggregate(g,m),old_missed_but_terminal=sorted(mask(i) for i in m if g[i]['metrics']['in_terminal']),digests={},methods={})
 for d,names,special in [(Ma,('M1','M2'),False),(Mb,('M3','M4'),False),(Mc,('M5',),True),(Md,('M6','M7'),False),(Me,('M8',),True),(Mf,('M9',),False),(Ha,('H1','H2'),False),(Hb,('H3','H4'),False),(Hc,('H5','H6'),False),(Hd,('H7',),False)]:
  X,h=load(d,'choices.jl' if special else 'decisions.jl');assert X.keys()==g.keys();report['digests'][','.join(names)]=h
  for k in names:
   table={}
   for i,r in X.items():
    t=r[k] if len(names)>1 else r;n=t['n'] if 'n' in t else int(t['active']);old=g[i]['old'];f=g[i]['target'];a={}
    for arm,z in t['arms'].items():
     paths=[g[i]['views'][j] for j in z] if k=='M5' else z
     assert not set(paths)&set(old) and len(paths)==len(set(paths))==n
     a[arm]=f in old[:15-n]+paths
    table[i]=a
   hits={arm:{i for i,v in table.items() if v[arm]} for arm in table[next(iter(g))]}
   meta=json.load(open(d/(k+'-summary.json' if len(names)>1 else 'summary.json')))['all']
   assert all(len(v)==meta.get('hit15',meta.get('hits'))[p] for p,v in hits.items())
   report['methods'][k]={p:dict(hit15=len(y),gained=aggregate(g,y-w),lost=aggregate(g,w-y)) for p,y in hits.items()}
 return report
if __name__=='__main__':print(json.dumps(run(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
