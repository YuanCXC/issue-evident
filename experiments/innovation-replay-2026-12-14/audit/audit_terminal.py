"""Independently replay terminal arms. Extra exploratory cross-check is broad voting with no context priority."""
from audit_runs import *
def choose(i,X,Q,broad=False,priority=True):
 # Derive first-in-file votes directly from 125, and intersect planner symbols literally.
 X=tuple(X); O=list(T[i]); A,B,P=(list(keys(Q[n])) for n in ('A','B','P'))
 assert len(A)==len(B)==20
 order_A={k:j for j,k in reversed(list(enumerate(A)))}
 order_B={k:j for j,k in reversed(list(enumerate(B)))}
 first=lambda ranks:set({y[0]:y for y in ranks[::-1]}.values())
 voteA=set(A[:10]) if broad else first(A);voteB=set(B[:10]) if broad else first(B)
 locked={C[i][j] for j in data['baseline'][i]['locked']}
 protected=locked|set(P)|{A[0],B[0]}|set(O[:5])
 planned={k[0] for k in P};seen={k[0] for k in O}
 removable=[j for j,x in enumerate(O) if x not in protected]
 if not removable:return tuple(O)
 drop=max(removable,key=lambda j:(O[j][0] not in planned,j))
 rank={}
 for j,k in enumerate(X):
  v=int(k in voteA)+int(k in voteB)+int(k in P)
  if k in O or v<2:continue
  # Conditional on passing the 2-of-3 vote, a locally supported plan is necessarily backed by A or B.
  rank[k]=(priority and k in P and k[0] in seen,v,k in P,-order_B.get(k,20),-order_A.get(k,20),-j)
 if rank:O[drop]=max(rank,key=rank.get)
 return tuple(O)
def target_delta(a,b,ids):
 return {i:{'added':sorted(anyhits(a,i)-anyhits(b,i)),'lost':sorted(anyhits(b,i)-anyhits(a,i))} for i in ids if anyhits(a,i)!=anyhits(b,i)}
def run():
 p=lab/'terminal'
 for fn,h in json.loads((p/'freeze.json').read_text()).items():
  if (p/fn).exists():assert hashlib.sha256((p/fn).read_bytes()).hexdigest()==h
 rr=read_checked(p/'predictions.jsonl','4a97a6328573b2d97b95d39a0f9e1b3339da6e5b732e050c73450c883e953c1f')
 q=fixture('terminal_signals.json.gz','619fd05c460089a672d6b7ede429a288ac3b8d385107c3d2ec9fbd0feba27ce6')
 split=json.loads((p/'split.json').read_text());assert set(q)==set(I)
 d={a:{} for a in rr[I[0]]['picks']};assert len(d)==13;d['broad_no_context']={}
 for i,r in rr.items():
  name='development' if i.split('__')[0] in split['dev_owners'] else ('other_seen' if i in split['other_examples_in_prior_discussion'] else 'transfer')
  assert r['split']==name
  X=keys(r['keys']);assert X==unshuffle(i,C[i])
  for a,picks in r['picks'].items():
   assert len(set(picks))==len(picks)==10 and min(picks)>=0 and max(picks)<len(X)
   d[a][i]=tuple(X[j] for j in picks)
   assert len(set(d[a][i])-set(T[i]))<=1
  assert T[i]==d['original'][i]
  for a,b,priority in [('full',False,True),('no_context',False,False),('broad_top10',True,True),('broad_no_context',True,False)]:
   x=choose(i,X,q[i],b,priority)
   if a=='broad_no_context':d[a][i]=x
   else:assert x==d[a][i],(a,i)
  for a,b in [('full','no_context'),('broad_top10','broad_no_context')]:
   assert set(T[i])-set(d[a][i])==set(T[i])-set(d[b][i])
 groups={'all':I,**{g:[i for i in I if rr[i]['split']==g] for g in ['development','other_seen','transfer']}}
 groups['minus_prior_22835']=[i for i in groups['transfer'] if i!='matplotlib__matplotlib-22835']
 z=groupscore(d,groups)
 eligible={}
 for i in I:
  det=rr[i]['details'];X=keys(rr[i]['keys'])
  pool={X[j] for j in range(len(X)) if sum(j in det[field] for field in ('A_leaders','B_leaders','named'))>=2}
  eligible[i]=pool-set(T[i]) if det['drop_order'] else set()
 for g,ids in groups.items():
  z[g]['posthoc_opportunities']={'available_but_omitted':sum(len(anyhits(C,i)-set(T[i])) for i in ids),
        'eligible':sum(len(anyhits(eligible,i)) for i in ids),
        'actual_incoming_hits':sum(len(anyhits(d['full'],i)-set(T[i])) for i in ids)}
 for g,ids in groups.items():
  z[g]['diagnostics']={'broad_with_minus_without_context':paired(d['broad_top10'],d['broad_no_context'],ids),
    'narrow_minus_broad_without_context':paired(d['no_context'],d['broad_no_context'],ids),
    'broad_minus_base':paired(d['broad_top10'],T,ids)}
  z[g]['delta']={a:target_delta(d['full'],d[a],ids) for a in ['original','no_context','broad_top10','solo_context']}
 dump('terminal_recomputed.json',z)
 (root/'terminal_extra.jsonl').write_text(''.join(json.dumps({'iid':i,'broad_no_context':[keys(rr[i]['keys']).index(x) for x in d['broad_no_context'][i]]},separators=(',',':'))+'\n' for i in I))
if __name__=='__main__':run()
