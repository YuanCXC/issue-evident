"""Independent post hoc scoring checks: shortlist arbitration, W2 out-of-fold ridge switches and available pool audit."""
from audit_runs import *
from statistics import fmean,pstdev
def attrib():
 y=read_checked(lab/'terminal/attribution_predictions.jsonl','58f27358ca6a725c1bb507892990734c9aada063343f92d6934ea356052f8bcc')
 x=read_checked(lab/'terminal/predictions.jsonl','4a97a6328573b2d97b95d39a0f9e1b3339da6e5b732e050c73450c883e953c1f')
 q=fixture('terminal_signals.json.gz','619fd05c460089a672d6b7ede429a288ac3b8d385107c3d2ec9fbd0feba27ce6')
 d={a:{} for a in y[I[0]]['picks']}
 for i in I:
  assert y[i]['split']==x[i]['split']
  X=keys(x[i]['keys']);O=T[i]
  for a in d:d[a][i]=tuple(X[j] for j in y[i]['picks'][a])
  assert O==d['original'][i]
  assert d['restricted'][i]==tuple(X[j] for j in x[i]['picks']['solo_context'])
  P=set(keys(q[i]['P']));A=keys(q[i]['A']);B=keys(q[i]['B'])
  candidates=[k for k in X if k in P and k not in O];paths={k[0] for k in O}
  candidates.sort(key=lambda k:(B.index(k) if k in B else 20,A.index(k) if k in A else 20))
  for a in ['restricted','no_file']:
   sel=[k for k in candidates if a=='no_file' or k[0] in paths];ans=list(O)
   if sel and x[i]['details']['drop_order']:
    ans[O.index(X[x[i]['details']['drop_order'][0]])]=sel[0]
   assert tuple(ans)==d[a][i]
  assert d['same_trigger'][i]==(d['no_file'][i] if O!=d['restricted'][i] else O)
 groups={'all':I,**{g:[i for i in I if x[i]['split']==g] for g in ['development','other_seen','transfer']}}
 z=groupscore(d,groups,full='restricted')
 for g,ix in groups.items():
  z[g]['vs_original']={a:paired(dd,T,ix) for a,dd in d.items()}
 dump('attribution_recomputed.json',z)
def extra():
 w=lab/'workflow'
 x=read_checked(w/'out/w2_rows.jsonl','f5ce05389fc59164dfb5e0038ebac3d70ca6cd16328d4e61f5008e96bfa47b12')
 y=read_checked(w/'out/rows.jsonl','c34cf3b112ccae540c427dcb52a36354d614325fcf07a0bb1b1af5377a3ffb51')
 q=fixture('terminal_signals.json.gz','619fd05c460089a672d6b7ede429a288ac3b8d385107c3d2ec9fbd0feba27ce6')
 if (w/'cache/125_candidates.jsonl').exists():
  # Extra source check when raw public inputs were downloaded.
  from slim_inputs import verified
  v={k:verified(w/'cache'/k,m['sha256']) for k,m in json.loads((w/'w2_inputs.json').read_text())['records'].items()}
  for r in v['125_candidates.jsonl']:
   i=r['iid']; B=r['cand']['B'];A=keys(q[i]['A']);b=keys(q[i]['B'])
   f=[]
   for start in (0,10):
    J=range(start,start+10)
    order=[abs((19-A[::-1].index(b[j]))-j)/20 if b[j] in A else 1 for j in J]
    hidden=[1-(B[j]['use_end']+1-B[j]['start'])/(B[j]['end']+1-B[j]['start']) for j in J]
    f.extend([len(set(A[start:start+10])&set(b[start:start+10]))/10,fmean(order),fmean(hidden),len({b[j][0] for j in J})])
    val=fmean((a-fmean(order))*(c-fmean(hidden)) for a,c in zip(order,hidden))
    assert abs(val-x[i]['x'][9+start//10])<1e-10
   assert max(abs(a-b) for a,b in zip(f+[r['n_sub_queries']],x[i]['x']))<1e-10
  for r in v['125_rows.jsonl']:assert r['arms']['B']['final']==x[r['iid']]['cheap']
  for r in v['125_requests.jsonl']:
   if r['stage']=='B' and r['status']=='ok':
    assert r['prompt_tokens']+r['completion_tokens']==x[r['iid']]['tokens125']
 d={a:{} for a in x[I[0]]['cheap_route']}
 for i,r in x.items():
  a=keys(r['cheap']);b=keys(r['expensive'])
  assert set(a)<=set(keys(q[i]['B'])) and len(a)==len(set(a))==10
  assert keys(q[i]['B'])[:10]==unshuffle(i,C[i])[:10]
  assert b==T[i] and set(keys(r['gold']))==G[i]
  assert r['repo'].replace('__','/')==R[i] and r['design']==y[i]['design'] and r['transfer']==y[i]['transfer']
  assert r['tokens214']==y[i]['plan_tokens']+y[i]['historical_terminal_tokens']
  assert r['ec']==len(set(b)&G[i]) and r['cc']==len(set(a)&G[i])
  assert r['budget_gain']==r['ec']-r['cc'] and r['risk125']==len(G[i])-r['cc']
  for arm in d:d[arm][i]=a if r['cheap_route'][arm] else b
 folds=json.loads((w/'out/w2_folds.json').read_text())
 for repo in sorted(set(R.values())):
  train=[i for i in I if R[i]!=repo and not x[i]['design']]
  test=[i for i in I if R[i]==repo]
  models=folds[x[test[0]]['repo']]
  for arm,n,t in [('full',11,'budget_gain'),('minus_link',9,'budget_gain'),('risk',11,'risk125')]:
   m=models[arm];coef=m['coef'];assert len(coef)==n and m['target']==t and m['n']==len(train)
   assert abs(m['penalty']-0.1*len(train))<1e-9
   mu=[fmean(x[i]['x'][j] for i in train) for j in range(n)]
   sd=[pstdev(x[i]['x'][j] for i in train) or 1 for j in range(n)]
   intercept=fmean(x[i][t] for i in train)
   assert max(abs(a-b) for a,b in zip(mu+sd+[intercept],m['mu']+m['sigma']+[m['intercept']]))<1e-9
   M={i:[(v-a)/b for v,a,b in zip(x[i]['x'][:n],mu,sd)] for i in train+test}
   yh={i:intercept+sum(c*a for c,a in zip(coef,vs)) for i,vs in M.items()}
   # Positive ridge penalty -> unique minimizer. Check gradient rather than fit via the same algorithm.
   for j,u in enumerate(coef):
    assert abs(fmean((x[i][t]-yh[i])*M[i][j] for i in train)-.1*u)<1e-9
   for i in test:assert abs(yh[i]-x[i]['pred'][arm])<1e-9
  for b in (False,True):
   ids=[i for i in test if x[i]['design']==b]
   for arm in d:
    chosen={i for i in ids if x[i]['cheap_route'][arm]}
    n=(len(ids)//3 if arm not in ['all_125','all_214'] else (len(ids) if arm=='all_125' else 0))
    key=lambda i:(x[i]['pred'].get(arm,0),hashlib.sha256(('W2-fixed:'+i).encode()).hexdigest())
    assert chosen==set(sorted(ids,key=key)[:n])
 groups={'all':I,'not_named':[i for i in I if not x[i]['design']],'transfer':[i for i in I if x[i]['transfer']]}
 z=groupscore(d,groups)
 for g,ix in groups.items():
  z[g]['tokens']={a:sum(x[i]['tokens125' if x[i]['cheap_route'][a] else 'tokens214'] for i in ix) for a in d}
  z[g]['route_forks']={a:sum(x[i]['cheap_route'][a]!=x[i]['cheap_route']['full'] for i in ix) for a in d}
  z[g]['cheap_count']={a:sum(x[i]['cheap_route'][a] for i in ix) for a in d}
 dump('w2_recomputed.json',z)
def opportunities():
 y=read_checked(lab/'candidate/results/opportunity.jsonl','dc12f2e0815451cb89895d2ef2d5930680754bd66518f6584ae5e3dfbc4ee204')
 z=read_checked(lab/'candidate/results/predictions.jsonl','fafd7dc13480a9305369744a915c6f822857134d57e9c628057a8cdd3d521738')
 for i,r in y.items():
  a=z[i]['A'];assert r['split']==z[i]['split']
  d=r['hit_ceiling'];assert 0<=d['siblings']<=d['siblings_raw']<=len(G[i]-set(C[i]))
  opts=a.get('choices',[])
  assert d['zero_choice']==len({tuple(x[0]) for x in opts}&(G[i]-set(C[i])))
  if opts:
   for name,f in [('full',lambda t:(-t[1],t[2],t[4])),('abl',lambda t:(t[2],t[4])),('support',lambda t:(-t[3],t[2],t[4]))]:
    assert min(opts,key=f)[0]==a[name]['key']
 ans={}
 for g,ids in [('all',I),('not_named',[i for i in I if y[i]['split']!='design'])]:
  ans[g]={n:{'targets':sum(y[i]['hit_ceiling'][n] for i in ids),'issues':sum(y[i]['hit_ceiling'][n]>0 for i in ids)} for n in y[I[0]]['hit_ceiling']}
 dump('opportunity_recomputed.json',ans)
if __name__=='__main__':attrib();extra();opportunities()
