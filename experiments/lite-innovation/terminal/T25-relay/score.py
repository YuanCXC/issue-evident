from choose import *
def assess(labels):
 for k,d in json.loads(Path('freeze.json').read_text()).items():assert sha(Path(k).read_bytes())==d
 R=load();S=json.loads(zlib.decompress(base64.b64decode(Path('actions.z64').read_bytes())))
 assert len(R)==263 and all(S[m]==assign(R,m)for m in S)
 G={v['iid']:set(v['targets'])for v in map(json.loads,read(labels,'5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c').splitlines())}
 assert G.keys()=={r['iid']for r in R}
 C={};changes=[]
 prior=set('django-16408 matplotlib-22835 matplotlib-23562 pytest-5413 sympy-13647 sympy-16988 matplotlib-23563 sympy-23117 sympy-14396 django-14534 sympy-22005 sympy-24909'.split())
 scopes=dict(all=range(263),audit=[i for i,r in enumerate(R)if r['audit']],transfer=[i for i,r in enumerate(R)if r['transfer']],stricter=[i for i,r in enumerate(R)if r['iid'].split('__')[-1]not in prior])
 for m,A in S.items():
  C[m]={}
  for title,ids in scopes.items():
   O=defaultdict(Counter);F=defaultdict(set);Y=defaultdict(lambda:defaultdict(Counter));cap=Counter()
   for i in ids:
    r=R[i];a=A[i];core=set(r['core']);old=r['old'];g=G[r['iid']]
    assert old in core and len(core)==10
    def result(t):
     out=(core-{old})|{t}if t is not None else core
     assert len(out)==10;return out
    f=result(a['full']);n=len(g)
    if r[m]:
     raw={v[0]for v in r[m].values()}
     assert not raw&core
     cap.update(upstream=1,blocked=int(r['blocked']),raw_has_target=bool(g&raw),feasible_has_target=bool(g&raw and not r['blocked']),full_proposal_has_target=int(a['forced']in g),old_has_target=int(old in g and a['full']is not None))
    for k,x in a.items():
     o=result(x);hits=len(o&g);added=(o-core)&g;lost=(core-o)&g
     u=dict(act=int(x is not None),n=1,targets=n,hit=hits,one=int(n==1 and hits==1),multi=int(n>1 and hits==n),added=len(added),lost=len(lost),diff=int(o!=f),full_gains=len((f-o)&g),full_losses=len((o-f)&g))
     O[k].update(u);Y[r['repo']][k].update(u)
     if o!=f:F[k].add(r['repo'])
     if title=='all'and(added or lost):changes.append(dict(source=m,iid=r['iid'],arm=k,gain=sorted(added),loss=sorted(lost)))
   for k,v in O.items():v['diff_repos']=len(F[k])
   for y in (Y.values() if title=="all" else []):
    assert all(y['full']['act']==y[k]['act']for k in ('minus','rank','bm25','alert','plain_quota','random'))
   C[m][title]=dict(report=O,by_repo=Y if title=='all'else{},capacity=cap)
   if title=='all':
    assert O['unchanged']['hit']==194
    print(m,dict(cap),{k:(v['act'],v['hit'],v['added'],v['lost'],v['diff'],v['diff_repos'])for k,v in O.items()})
 write('results.json',(dump(C)+'\n').encode());write('paired.jsonl',(''.join(dump(x)+'\n'for x in changes)).encode())
if __name__=='__main__':
 import sys
 assess(Path(sys.argv[1]))
