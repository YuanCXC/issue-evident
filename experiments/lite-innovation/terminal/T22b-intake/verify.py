"""Re-verify identity, exact historical joins and achievable score ranges; Python 3.12."""
from pathlib import Path
from collections import Counter,defaultdict
import argparse,json,base64,zlib,re,hashlib
HERE=Path(__file__).resolve().parent
def sha(b):return hashlib.sha256(b).hexdigest()
def check(f,h):
 data=f.read_bytes();assert sha(data)==h,f.name
 return data
def h(z):return sha(json.dumps(z,ensure_ascii=False,separators=(',',':')).encode())
def load(ref):
 freeze=json.loads(check(HERE/'freeze.json','b4afea841324ca9a5d48328bafe4cda513d6c785ee3e0c4bc98f7286fdbe7af9'))
 check(HERE/'protocol.txt',freeze['protocol']);check(HERE/'capture.py',freeze['method'])
 raw=zlib.decompress(base64.decodebytes((HERE/'projection.b64').read_bytes()))
 assert sha(raw)==freeze['projection']
 data=json.loads(raw);names=data['names'];X=data['issues']
 assert len(set(names))==len(names)==42
 def read(rel,hash_):
  v=list(map(json.loads,check(ref/rel,hash_).splitlines()))
  c={r['iid']:r for r in v}
  assert c.keys()==X.keys() and len(v)==len(c)==263
  return c
 R=read('reference.jsonl',freeze['reference'])
 C=read('history.jsonl','42bf2406ada445de7309361a2a0004c68feb0906b473e6ef6a49991f665eb992')
 z={};A=defaultdict(dict);total=Counter()
 for i,(keys,props,actions)in X.items():
  r=R[i];b=r['base'];old={};stag=defaultdict(list)
  for stage,q,kh,pos in C[i]['known']:
   assert len(pos)==len(set(pos))==10
   if q in old:assert old[q]==(kh,pos)
   old[q]=(kh,pos);stag[q].append(stage)
  assert old[r['base_hash']]==(h(b),r['D'])
  assert len(actions)==len(names) and set([0,*actions])==set(range(len(props)))
  assert props[0]==[r['base_hash'],r['base_tokens'],[]]
  assert len(set(a[0]for a in props))==len(props)
  total.update(history_raw=len(C[i]['known']),history_distinct=len(old),proposals=len(props)-1,changed_arms=sum(j>0 for j in actions))
  for j,(q,n,changes)in enumerate(props):
   assert re.fullmatch('[a-f0-9]{64}',q) and 0<n<=r['base_tokens']
   v=b.copy(); assert len(set(u for u,l in changes))==len(changes)
   for u,l in changes:
    assert 0<=u<len(v) and 0<=l<len(keys) and keys[l]!=v[u]
    v[u]=keys[l]
   assert len(set(v))==len(v)
   Y=None
   if q in old:
    kh,pos=old[q];assert kh==h(v) and set(pos)<=set(range(len(v)))
    Y={v[k]for k in pos}
   z[i,j]=dict(prompt=q,table=set(v),output=Y,history=stag[q])
  for a,j in zip(names,actions):A[a][i]=j
  A['214D'][i]=0
 # No labels have been opened until all prompts, positions and output joins are fixed.
 G=read('score_only.jsonl','5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c')
 for (i,j),v in z.items():
  t=set(G[i]['targets']);gold=v.pop('table')&t;v['seen']=gold
  y=v['output'];v['hit']=None if y is None else y&t
  v['min']=max(0,10-len(R[i]['base'])+len(gold))if y is None else len(v['hit'])
  v['max']=min(10,len(gold))if y is None else len(v['hit'])
 return R,G,A,z,total
EXPOSED=set('django-16408 matplotlib-22835 matplotlib-23562 pytest-5413 sympy-13647 sympy-16988 matplotlib-23563 sympy-23117'.split())
def score(ref):
 R,G,A,Z,total=load(ref)
 full=sorted(a for a in A if a.endswith('.full'));assert len(full)==3
 units={u for u in Z if u[1]}
 def isknown(u):return Z[u]['hit']is not None
 def need(u):return Z[u]['min']<Z[u]['max']
 def selected(arms):return {(i,A[a][i])for a in arms for i in R if A[a][i]}
 def count(t):
  saved={u for u in t if isknown(u)}
  return dict(unique=len(t),exact=len(saved),unknown_invariant=sum(not isknown(u)and not need(u)for u in t),unknown_variable=sum(need(u)for u in t),subjects=len({i for i,j in t}),exact_subjects=len({i for i,j in saved}),gains=sum(len(Z[u]['hit']-Z[u[0],0]['hit'])for u in saved),losses=sum(len(Z[u[0],0]['hit']-Z[u]['hit'])for u in saved))
 def comp(a,b='214D',ids=R):
  c=Counter(n=len(ids),targets=sum(len(G[i]['targets'])for i in ids));req=set()
  for i in ids:
   x=(i,A[a][i]);y=(i,A[b][i]);f=Z[x];o=Z[y]
   c.update(cap_a=len(f['seen']),cap_b=len(o['seen']),base_a=len(f['seen']-o['seen']),base_b=len(o['seen']-f['seen']))
   if x==y:continue
   c.update(forks=1,lo=f['min']-o['max'],hi=f['max']-o['min'])
   for u in [x,y]:
    if need(u):req.add(u)
    c.update(exact=int(isknown(u)),fixed_missing=int(not isknown(u) and not need(u)))
   if isknown(x)and isknown(y):
    c.update(paired=1,matched_new=len(f['hit']-o['hit']),matched_lost=len(o['hit']-f['hit']),selected_diff=int(f['output']!=o['output']))
  return [dict(c,require=len(req)),req]
 def groups(ids):
  return dict(all=list(ids),internal=[i for i in ids if R[i]['split']=='audit'],transfer=[i for i in ids if R[i]['secondary']=='transfer'],stricter=[i for i in ids if i.split('__')[-1]not in EXPOSED])
 def record(i,j):
  v=Z[i,j];base=Z[i,0]
  return dict(iid=i,prompt=v['prompt'],records=v['history'],arms=sorted(a for a,y in A.items()if y[i]==j),different_set=v['output']!=base['output'],hit=len(v['hit']),D=len(base['hit']),new=len(v['hit']-base['hit']),lost=len(base['hit']-v['hit']))
 out=dict(inputs=dict(total,arms=len(A)-1,full=len(full)),summary={'all':count(units),'all_full':count(selected(full)),'all_except_AA':count(selected([a for a in A if not a.startswith('AA.')])), 'AA_only':count(selected([a for a in A if a.startswith('AA.')])), 'AA_full':count(selected(['AA.full'])),'AC_full':count(selected(['AC.full'])),'AC_other':count(selected(['AC.other_default'])),'AB_AC_no_AA':count(units-selected([a for a in A if a.startswith('AA.')]))})
 out['matched']=[record(*u)for u in sorted(units) if isknown(u)]
 out['by_repo_full']={repo:count({u for u in selected(full) if u[0].split('__')[0]==repo}) for repo in sorted({i.split('__')[0]for i in R})}
 out['vs_D']={a:comp(a)[0]for a in sorted(A)if a!='214D'}
 out['within']={a:{b:comp(a,b)[0]for b in sorted(A)if b.split('.')[0]==a.split('.')[0]and b!=a}for a in full}
 out['focus']={}
 assert A['AB.AA']==A['AC.AA']==A['AA.full']
 for k,ids in groups(R).items():
  xs={}
  for a in ('AC.full','AC.other_default','AB.full','AA.full'):
   same=sorted([n for n in A if n.split('.')[0]==a.split('.')[0]and n!=a])
   for b in sorted(set(['214D','AA.full']+same)-{a}):
    xs[a+'-vs-'+b]=comp(a,b,ids)
  out['focus'][k]={a:r for a,(r,t)in xs.items()}
  for model in ('AC.full','AC.other_default'):
   subset=[xs[model+'-vs-'+b][1]for b in ('AA.full','AC.prior_top','214D')]
   out['focus'][k][model+'-vs-AA-prior-D-union']=len(set().union(*subset))
 assert out['focus']['all']['AA.full-vs-AA.positive_only']['require']==18
 assert out['focus']['internal']['AA.full-vs-AA.positive_only']['require']==6
 return out
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('intake',type=Path,nargs='?',default=HERE.parent/'T10-intake');p.add_argument('--output',type=Path)
 args=p.parse_args();out=score(args.intake)
 b=(json.dumps(out,sort_keys=True,ensure_ascii=False,indent=1)+'\n').encode()
 if args.output and not args.output.exists():args.output.write_bytes(b)
 assert (args.output or HERE/'results.json').read_bytes()==b
 print(json.dumps(out['inputs']));print(json.dumps(out['summary']));print('verified',sha(b))
