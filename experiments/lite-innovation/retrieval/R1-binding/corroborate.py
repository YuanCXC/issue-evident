"""Independent R1 cross-check: no calls to selector or original scorer. Use sealed R1.local.jsonl and earlier replay directory."""
import hashlib,json,sys
from pathlib import Path
from collections import Counter
def read(p):
 rows=list(map(json.loads,Path(p).read_text().splitlines()))
 assert len(rows)==len({r['iid'] for r in rows})
 return {r['iid']:r for r in rows}
def digest(i):
 return hashlib.sha256(('Lite-M:'+i).encode()).hexdigest()[:12]
def verify(R):
 checks=[]
 for s in Path('sealed.sha256').read_text().splitlines():
  h,n=s.split();assert h==hashlib.sha256(Path(n).read_bytes()).hexdigest()
 X=read('R1.local.jsonl');assert len(X)==263 and X.keys()==read(R/'cross.jl').keys()
 pool=read(R/'pool.jl');addon=read(R/'imports.jl');out={}
 truth=read(R/'truth.jl');ref=json.loads(Path('R1.score.json').read_text())
 changes=Counter();byrepo={}
 for i,t in sorted(X.items()):
  g=truth[i]['file'];b=pool[i]['files'];e=addon[i]['extra']
  assert b[:10]==t['entry'] and list(dict.fromkeys(b[10:]+e))==t['files']
  assert pool[i]['split']==t['split'] and not pool[i]['skip']
  choices={k:{t['files'][j] for j in v} for k,v in t['a'].items()}
  assert choices['original']==set(e) and choices['rank_11_15']==set(b[10:15])
  assert all(len(v)==5 and not v.intersection(t['entry']) for v in choices.values())
  n=len(choices['full']-set(e));changes[n]+=1
  assert all(len(v-set(e))==n for k,v in choices.items() if k.endswith('_quota'))
  x={k:g in (v|set(t['entry'])) for k,v in choices.items()}
  x['any_rank']=g in set(b+e)
  x['any_direct']=g in set(b[:10]+[t['files'][int(z)] for z in t['features']])
  out[i]=(x,choices)
 labels=('all','discovery','audit');summary={}
 for label in labels:
  group=[i for i,t in X.items() if label=='all' or t['split']==label]
  hits={k:sum(out[i][0][k] for i in group) for k in out[group[0]][0]};pairs={}
  for k in out[group[0]][1]:
   paired=lambda a,b:sum(out[i][1][a]!=out[i][1][b] for i in group)
   D=[int(out[i][0]['full'])-int(out[i][0][k]) for i in group]
   pairs[k]=dict(changed=paired(k,'original'),full_changed=paired(k,'full'),full_gain=D.count(1),full_loss=D.count(-1))
  assert ref[label]==dict(n=len(group),hits=hits,differences=pairs)
  summary[label]=dict(n=len(group),hits=hits)
 comps=['original','no_query','no_unique','literal','literal_quota']
 for c in comps:
  wins=[i for i,(x,_) in out.items() if x['full'] and not x[c]]
  losses=[i for i,(x,_) in out.items() if not x['full'] and x[c]]
  drop=[sum(i.split('__')[0]!=r for i in wins)-sum(i.split('__')[0]!=r for i in losses) for r in {i.split('__')[0] for i in X}]
  byrepo[c]=dict(gain=sorted(map(digest,wins)),loss=sorted(map(digest,losses)),drop_one_repo_range=[min(drop),max(drop)])
 return dict(summary=summary,delta=byrepo,edits=dict(changes))
if __name__=='__main__':print(json.dumps(verify(Path(sys.argv[1])),sort_keys=True,indent=2))
