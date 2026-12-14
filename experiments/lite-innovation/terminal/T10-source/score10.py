"""Only compare scored arms after the unlabelled discriminability gate. Other counters are oracle diagnostics."""
from t10 import *
def groups(r):
 return ['all',r['split'],'prior_'+r['prior_check'],'repo:'+r['iid'].split('__')[0]]
def p(w,l):
 if w+l==0:return None
 return round(min(1.,2*sum(math.comb(w+l,k)for k in range(min(w,l)+1))/2**(w+l)),7)
def score(L,k,gate):
 stats=Counter();A={a:Counter()for a in ['full','minus','lex','ordinary','T7','D']}if gate else {}
 for r,q,g in L:
  assert r['iid']==g['iid']==q['iid']
  T=set(r['base']);O=set(r['original']);V=r['victim'];G=set(g['target']);N=g['n'];W=set(q[k]['pool']);I=q[k]['offers']
  assert W.isdisjoint(O|T|set(r['old_eligible'])) and (not I or set(I)<=W)
  gold_new=G-(O|set(r['old_eligible']))
  M=len(G&T);C=len(G&(O-{V}))+int(bool(G&W)) if I else M
  fork=int(bool(I)and I[0]!=I[1])
  stats.update(n=1,marked=int(N>0),targets=N,in_table=len(G),T7=M,original=len(G&O),outside=len(gold_new),
    eligible=len(W&G),eligible_cases=int(bool(W&G)),active=int(bool(I)),fork=fork,
    fork_opportunity_cases=int(fork and bool(G&W)),fork_feasible_gain=int(fork and C>M),admitted_cost=len((T-O)&G)if I else 0,
    displaced_original=int(bool(I)and V in G),mandatory_cap=C,abstain_cap=max(C,M))
  if not gate:continue
  X={a:((O-{V})|{I[j]} if I else T)for j,a in enumerate(['full','minus','lex','ordinary'])}
  assert all(len(x)==10 for x in X.values())and len({tuple(sorted(O-x))for x in X.values()})==1
  X.update(T7=T,D=O);Y=X['full']&G
  for a,x in X.items():
   H=G&x;A[a].update(hit=len(H),gain=len(H-T),loss=len((G&T)-H),single=int(N==1 and bool(H)),multi=int(N>1 and len(H)==N),macro=len(H)/N if N else 0,full_fork=int(X['full']!=x),full_gain=len(Y-H),full_loss=len(H-Y),w=int(len(Y)>len(H)),l=int(len(Y)<len(H)))
 for a,x in A.items():x['p']=p(x['w'],x['l']);x['macro']=round(x['macro']/max(1,stats['marked']),9)
 return dict(opportunity=stats,scores=A or None)
if __name__=='__main__':
 for f,s in json.loads(Path('sealed.json').read_bytes()).items():assert h(f)==s
 screen=json.loads(Path('screen.json').read_bytes())
 L=list(zip(rows('projected.jsonl'),rows('offers.jsonl'),rows('labels.jsonl')))
 assert len(L)==263
 S={k:{a:score([x for x in L if a in groups(x[0])],k,screen[k]['score'])for a in sorted({g for r,_,_ in L for g in groups(r)})}for k in ('X','R')}
 write('summary.json',js(S))
 for k,Z in S.items():
  for a in ['all','prior_audit','transfer']:
   d=Z[a];print(k,a,dict(d['opportunity']))
   if d['scores']:print([(v,c['hit'],c['gain'],c['loss'])for v,c in d['scores'].items()])
