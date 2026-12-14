"""AN: archived deterministic branches; no label or model inference."""
from common import *
from itertools import zip_longest,combinations,permutations
def plan_rows(p,m,L):
 N=len(p['bound']);F=p['fallback'];keys=[tuple(c['key']) for c in L]
 ix={k:j for j,k in enumerate(keys[:N])};assert len(ix)==N and set(ix)==set(map(tuple,p['bound']))
 assert F==list(range(len(F)))
 ids=[ix[k] for k in keys];cost=[c['tokens'] for c in L];assert min(cost)>0
 prefix=p['terminal_prefix'];constant=m.count(m.header+prefix+m.end);cap=p['terminal_cap']
 body={x['id']:x for x in p['options']}
 roots={z:{ix[tuple(r)] for r in o['roots'] if tuple(r) in ix} for z,o in body.items()}
 linecache={};out={};memo={};n=0
 assert [tuple(plan['options']) for plan in p['plans']]==[z for t in (1,2,3) for z in permutations(body,t)]
 for plan in p['plans']:
  ops=tuple(plan['options'])
  for mode in ('one_hop','behavior'):
   opts=[body[z]['arms'][mode] for z in ops]
   rem=cap-constant;accepted=[];src={}
   def pick(j,z):
    nonlocal rem
    if j is not None and cost[j]<=rem and ids[j] not in src:
     src[ids[j]]=z;accepted.append(j);rem-=cost[j]
   for lists in ([o['heads'] for o in opts],[o['rest'] for o in opts]+[F]):
    for rnd in zip_longest(*lists):
     for a,j in enumerate(rnd):pick(j,ops[a] if a<len(ops) else None)
   for j in range(len(F),N):pick(j,None)
   rec=plan['arms'][mode]
   if rec is None:assert len(accepted)<10;continue
   assert accepted==rec['cards'] and cap-rem==rec['input']
   order=tuple(accepted)
   if order not in memo:
    memo[order]=digest(prefix+''.join(L[j]['text'] for j in order))
   assert memo[order]==rec['sha256']
   for j in accepted:
    if j not in linecache:linecache[j]=len(lines(L[j]))
   out[(mode,ops)]=(set(src),{j for j,z in src.items() if z==ops[-1]},cap-rem,sum(linecache[j] for j in accepted))
   n+=1
 return out,roots,n,len(memo)
def study(p,m,L):
 out,roots,total,unique=plan_rows(p,m,L)
 gid=set(p['base']);d={j for j,k in enumerate(p['keys'][:len(p['bound'])]) if k in gid}
 assert len(d)==len(gid)
 stat=Counter(routes=total,distinct=unique,options=len(roots),foreign_roots=len(set.union(set(),*roots.values())-d))
 scores=defaultdict(Counter)
 for (mode,P),(before,_,__,___) in out.items():
  if len(P)>2:continue
  eligible=[z for z in roots if z not in P and (mode,P+(z,)) in out]
  for x,y in combinations(eligible,2):
   A,sa,ca,la=out[mode,P+(x,)];B,sb,cb,lb=out[mode,P+(y,)]
   stat['rawpairs']+=1
   same=len(A)==len(B) and len(sa)==len(sb) and len(sa)>0
   tight=same and ca==cb and la==lb
   if same:stat['matched']+=1
   if tight:stat['tight']+=1
   for add,control,U,V,attr in ((x,y,A,B,sa),(y,x,B,A,sb)):
    possible=(roots[add]-roots[control])-before-d
    stat['all_exposures']+=len(possible)
    if same:stat['matched_exposures']+=len(possible)
    if tight:stat['tight_exposures']+=len(possible)
    for j in possible:
     s=scores[j];won=int(j in attr and j not in V);lost=int(j in V and j not in U)
     if won:stat['any_direct_wins']+=1
     s['all']+=1;s['all_direct']+=won;s['all_loss']+=lost
     if same:
      s['op']+=1;s['direct']+=won;s['passive']+=lost;s['unbound']+=int(j in U and j not in V)
      if won:stat['matched_direct_wins']+=1
      if lost:stat['matched_passive_losses']+=1
     if tight:
      s['tight']+=1;s['tight_direct']+=won;s['tight_passive']+=lost
     assert not (won and lost)
 positive=[j for j,s in scores.items() if s['direct']>s['passive']]
 stat['positive']=len(positive)
 stat['positive_tight']=sum(s['tight_direct']>s['tight_passive'] for s in scores.values())
 return dict(id=kh(p['iid']),stats=dict(stat),features=sorted((j,dict(s)) for j,s in scores.items()))
def run():
 verify_files();check_file('AN-concept.sha256');check_file('inventory.sha256')
 d=Reader();rows=[];count=Counter();issues=Counter();tick=time.time()
 for i in sorted(d.ref):
  p=d.packet(i);L=p['lib'][:len(p['lib'])-len(d.add[i]['extra'])]
  r=study(p,d.m,L);rows.append(r);count.update(r['stats']);issues.update(k for k,v in r['stats'].items() if v)
  if len(rows)%25==0:print(len(rows),round(time.time()-tick,1),count['routes'],count['matched'],issues['positive'],flush=True)
 assert {r['id'] for r in rows}==SCOPE and len(rows)==177
 f=Path('results/projection.jl');f.write_text(''.join(json.dumps(r,separators=(',',':'),sort_keys=True)+'\n' for r in rows))
 agg=dict(tasks=len(rows),counts=dict(count),cases={k:issues[k] for k in count},digest=filehash(f),opportunity_gate=issues['positive']>=8)
 Path('results/inventory.json').write_text(json.dumps(agg,indent=1,sort_keys=True)+'\n');print(agg)
if __name__=='__main__':run()
