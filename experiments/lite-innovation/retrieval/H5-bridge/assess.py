"""Score only after both history arms have been sealed."""
from translate import *
def alias(i):return sha(('Lite-H:'+i).encode())[:12]
def assess(m,R,M):
 frozen()
 lock=json.load(open('sealed.json'));assert sha(Path('decisions.jl').read_bytes())==lock['digest']
 X=load('decisions.jl');D=load(M);P=load(R/'pool.jl');A=load(R/'imports.jl');Y=load(R/'truth.jl');t={}
 assert len(X)==263 and X.keys()==D.keys()==load(R/'cross.jl').keys()
 roots=set();distinct=[]
 for i,row in sorted(X.items()):
  u=(D[i]['repo'],D[i]['commit'])
  if u not in roots:distinct.append(i);roots.add(u)
  rank=P[i]['files'];old=rank[:10]+A[i]['extra'];q=row[m];k=q['n'];target=Y[i]['file']
  assert len(set(old))==len(old)==15 and k in (0,1)
  W={a:set(old[:15-k]+p) for a,p in q['arms'].items()};W['original']=set(old)
  assert all(len(w)==15 for w in W.values())
  t[i]=dict(iid=i,split=P[i]['split'],active=k,reach=target in q['supported'],outside=target not in rank,hit={a:target in w for a,w in W.items()},different={a:w!=W['full'] for a,w in W.items()},beyond=len(W['full']-set(old)-set(rank)))
 def block(ids):
  h={a:{i for i in ids if t[i]['hit'][a]} for a in t[ids[0]]['hit']};paired={}
  for b in h:
   if b=='full':continue
   w=h['full']-h[b];l=h[b]-h['full'];n=len(w)+len(l)
   paired[b]=dict(gain=len(w),loss=len(l),wins=sorted(map(alias,w)),losses=sorted(map(alias,l)),different=sum(t[i]['different'][b] for i in ids),p=min(1.,2*sum(math.comb(n,j) for j in range(min(len(w),len(l))+1))/2**n))
  outside={i for i in ids if t[i]['outside']};reach={i for i in ids if t[i]['reach']};act={i for i in ids if t[i]['active']}
  return dict(n=len(ids),hits={k:len(v) for k,v in h.items()},active=len(act),pairs=paired,outside_hits={k:len(outside&v) for k,v in h.items()},pool_miss=len(reach),pool_miss_beyond50=len(reach&outside),active_miss=len(reach&act),active_miss_beyond50=len(reach&act&outside),new_seats_beyond50=sum(t[i]['beyond'] for i in ids))
 report=dict(lock=lock,all=block(list(t)),distinct_roots=block(distinct))
 for s in ('discovery','audit'):report[s]=block([i for i,v in t.items() if v['split']==s])
 repos=sorted({D[i]['repo'] for i in t})
 report['drop']=[block([i for i in t if D[i]['repo']!=r])['hits'] for r in repos]
 report['screen']=lock[m]['informative'] and all(all(report[s]['hits']['full']>v for k,v in report[s]['hits'].items() if k!='full') for s in ('discovery','audit')) and all(v['full']==max(v.values()) for v in report['drop'])
 Path(m+'-summary.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n')
 Path(m+'-case.jl').write_text(''.join(json.dumps(v,sort_keys=True)+'\n' for v in t.values()))
 for s in ('discovery','audit','all','distinct_roots'):
  z=report[s];print(s,z['n'],z['active'],z['hits'],z['pool_miss'],z['pool_miss_beyond50'],z['active_miss'],z['active_miss_beyond50'])
 for b,c in report['all']['pairs'].items():
  d=[v['full']-v[b] for v in report['drop']];print(b,c['gain'],c['loss'],min(d),max(d),c['p'])
 print('screen',report['screen'])
if __name__=='__main__':
 assert sys.argv[1] in ('H5','H6')
 assess(sys.argv[1],*map(Path,sys.argv[2:]))
