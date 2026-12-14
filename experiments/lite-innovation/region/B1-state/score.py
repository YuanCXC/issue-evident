"""Anonymous replay of seat admissibility, discovery metrics and opportunity ceilings."""
from collections import Counter,defaultdict
from pathlib import Path
import base64,hashlib,json,math,sys,zlib
sys.path.insert(0,str(Path(__file__).resolve().parent))
from b1 import ARMS,HIST
def read(which,override):
 digest=Path(which+'.sha256').read_text().split()[0]
 if override is not None:b=Path(override).read_bytes()
 else:
  data=''.join(f.read_text()for f in sorted(Path().glob(which+'-*.z64')))
  b=zlib.decompress(base64.b64decode(data))
 assert hashlib.sha256(b).hexdigest()==digest
 rows=list(map(json.loads,b.splitlines()))
 assert len(rows)==177
 return rows
def sign(w,l):
 n=w+l
 return min(1,2*sum(math.comb(n,i)for i in range(min(w,l)+1))/2**n)
def stats():
 assert __debug__ and len(sys.argv)in (1,3)
 pred,gold=(read(w,sys.argv[i]if len(sys.argv)>1 else None)for i,w in enumerate(('pred','gold'),1))
 groups={r['group']for r in pred}
 totals=Counter();obs=Counter();records=[];opportunity=defaultdict(Counter)
 for row,(count,g)in zip(pred,gold,strict=True):
  y=set(g);assert count>=len(g)==len(y)
  base=row['base'];hist=row['hist'];offers=row['offers'];lim=row['limits']
  assert len(base)==len(set(base))in (25,26) and set(hist)==set(HIST)
  assert set(offers)<=set(ARMS)
  bits={int(k):v for k,v in row['bits'].items()};proof={int(k):v for k,v in row['proof'].items()}
  assert {k for k,v in bits.items()if v&1}==proof.keys()
  assert lim['activated']==int(bool(proof)) and lim['state_regions']==len(proof)
  assert len(bits)==lim.get('seatable',0) and all(0<=k<lim['keys'] for k in set(bits)|set(base)|y)
  totals.update(lim);totals.update(targets=count,in_wide=len(y),no_targets=int(count==0))
  ref=hist['Qfree'];ed=ref[1];dual=len(ed)==2
  assert lim['dual']==dual and (dual or not bits)
  table={};fees={}
  def restore(a,x):
   v,change=x;u=base.copy();assert v<=hist['D'][0]
   assert len({z[0]for z in change})==len(change)<=2
   for j,k,c,cap in change:
    assert 0<=j<len(base) and all(0<v1<=v2 for v1,v2 in zip(c,cap,strict=True))
    u[j]=k
   assert len(set(u))==len(u)
   table[a]=set(u);fees[a]=v
  for a in HIST:restore(a,hist[a])
  active='B1'in offers
  if dual:
   fixed=table['Qfree']-{ed[-1][1]}
   assert len(fixed)==len(base)-1 and not set(bits)&(set(base)|fixed)
  else:fixed=table['Qfree']
  for i,a in enumerate(ARMS):
   pool={k for k,v in bits.items()if v&(1<<i)}
   assert (a in offers)==bool(pool)
   if pool:
    z=offers[a][1]
    assert len(z)==2 and z[0]==ed[0] and z[1][0]==ed[1][0] and z[1][3]==ed[1][3] and z[1][1]in pool
   # Same trigger and unconstrained trigger are both reported.
   x=offers.get(a,ref)
   restore(a,x if active else ref)
   if a!='B1':restore('open_'+a,x)
  pools={a:{k for k,v in bits.items()if v&(1<<i)}for i,a in enumerate(ARMS)}
  pools['seatable']=set(bits)
  pools['full_union_missing']={k for k,v in proof.items()if v[5]}
  pools['full_minus_visible']=pools['B1']-pools['visible_only']
  pools['full_minus_card_terms']={k for k,v in proof.items()if v[4]}
  for a,pool in pools.items():
   o=opportunity[a]
   new=(pool&y)-table['Qfree']
   protected=len(fixed&y)
   refhit=len(table['Qfree']&y)
   best=protected+int(bool(pool&y))if pool else refhit
   o.update(candidates=len(pool),active_issues=int(bool(pool)),selected_possible_targets=len(pool&y),
            missed_Qfree_targets=len(new),missed_Qfree_issues=int(bool(new)),
            missed_D_targets=len((pool&y)-table['D']),
            missing_from_all_old_controls=len((pool&y)-set.union(*(table[k]for k in HIST))),
            oracle_if_forced=best,oracle_with_Qfree=max(best,refhit),
            oracle_if_B1_gate=max(best,refhit)if active else refhit)
  if active:
   k=offers['B1'][1][-1][1];span,gap,shared,nmissing,hidden,possible,length=proof[k]
   assert 1<=span<=8 and gap>=0 and shared>0 and nmissing in (1,2)and hidden<=possible and length>8
   obs.update(acted=1,both_terms_missing=int(nmissing==2),best_pair_missing_all=hidden,
              any_pair_missing_all=possible,selected_target=int(k in y),target_missing_all=int(k in y and hidden),
              new_target_vs_Qfree=int(k in y-table['Qfree']),new_target_vs_all_history=int(k in y-set.union(*(table[t]for t in HIST))),
              new_target_vs_visible=int(k in y-table['visible_only']))
  records.append((row['group'],table,fees,y))
 assert totals['targets']==186 and totals['dual']==129 and totals['in_wide']==170
 def contrast(a,b):
  d=Counter();net=Counter();codes=set()
  for group,t,c,y in records:
   plus=len(y&(t[a]-t[b]));minus=len(y&(t[b]-t[a]));v=plus-minus
   net[group]+=v;delta=int(t[a]!=t[b]);codes.add(group)if delta else None
   d.update(plus=plus,minus=minus,net=v,issues_won=int(v>0),issues_lost=int(v<0),different=delta)
  return {**d,'different_groups':len(codes),'p_exact':sign(d['issues_won'],d['issues_lost']),
          'delete_one_project_net':[min(d['net']-net[g]for g in groups),max(d['net']-net[g]for g in groups)]}
 arms={}
 for a in records[0][1]:
  arms[a]=dict(hit=sum(len(t[a]&y)for _,t,c,y in records),
    tokens=sum(c[a]for _,t,c,y in records),diff_token_max_vs_D=max(c[a]-c['D']for _,t,c,y in records),
    full_vs_this=contrast('B1',a))
 assert [arms[a]['hit']for a in ('D','S','Q','Qfree','ACalt')]==[135,137,138,138,138]
 beats=all(v['hit']<arms['B1']['hit']for a,v in arms.items()if a!='B1')
 split=all(arms[n]['full_vs_this']['different']>=6 and arms[n]['full_vs_this']['different_groups']>=2 for n in ('scatter','no_state'))
 return dict(aggregates=totals,groups=len(groups),selected_state_check=obs,arms=arms,opportunity=opportunity,
             uniform_visibility_effect=contrast('any_visibility','visible_only'),ungated_visibility_effect=contrast('open_any_visibility','open_visible_only'),
             passed_divergence=split,strictly_beats_all=beats,may_score_86=beats and split)
if __name__=='__main__':print(json.dumps(stats(),sort_keys=True,indent=1))
