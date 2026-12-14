from select_votes import *
def score(G):
 P=list(map(json.loads,Path('offers.jsonl').read_text().splitlines()))
 for p,hs in json.loads(Path('freeze.json').read_text()).items():assert h(Path(p).read_bytes())==hs
 R=load();assert P==list(map(vote,R))
 b=G.read_bytes();assert h(b)=='5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c'
 g={v['iid']:v['targets']for v in map(json.loads,b.splitlines())}
 assert g.keys()=={r['iid']for r in R}and len(P)==len(R)==263
 prior=set('django-16408 matplotlib-22835 matplotlib-23562 pytest-5413 sympy-13647 sympy-16988 matplotlib-23563 sympy-23117 sympy-14396 django-14534 sympy-22005 sympy-24909'.split())
 scopes=dict(all=range(263),audit=[i for i,r in enumerate(R)if r['audit']],transfer=[i for i,r in enumerate(R)if r['transfer']],stricter=[i for i,r in enumerate(R)if r['iid'].split('__')[-1]not in prior])
 out={};changes=[]
 for title,ids in scopes.items():
  report=defaultdict(Counter);repos=defaultdict(lambda:defaultdict(Counter));pool=Counter()
  for i in ids:
   r=R[i];q=P[i];t=set(g[r['iid']]);a={j for j,k in enumerate(r['allids'])if k in t}
   base=set(r['core']);old=r['old'];assert old in base and len(base)==10
   def apply(x):
    s=base if x is None else (base-{old})|{x}
    assert len(s)==10;return s
   f=apply(q['picks']['full'])
   for k,v in dict(unchanged=None,**q['picks']).items():
    y=apply(v);hit=len(a&y);n=len(t);gain=sorted(a&(f-y));loss=sorted(a&(y-f))
    rec=dict(n=1,targets=n,hit=hit,act=int(y!=base),any=int(hit>0),complete=int(n>0 and hit==n),one=int(hit==n==1),multi=int(n>1 and hit==n),full_gains=len(gain),full_losses=len(loss),full_diff=int(f!=y))
    report[k].update(rec);repos[r['repo']][k].update(rec)
    if title=='all'and(gain or loss):changes.append(dict(iid=r['iid'],against=k,gain=gain,loss=loss))
   pool.update(available=bool(q['pool']),trigger=bool(q['valid']),any_pool=int(bool(a&set(q['pool']))),any_valid=int(bool(a&set(q['valid']))),harmed=int(old in a and bool(q['valid'])),out_of_pool=int(old in a and bool(q['valid'])and not a&set(q['pool'])))
  out[title]=dict(report=report,pool=pool,by_repo=repos if title=='all'else {})
  print(title,pool,{k:(v['hit'],v['full_gains'],v['full_losses'])for k,v in report.items()})
 assert out['all']['report']['unchanged']['hit']==194
 seal('results.json',(js(out)+'\n').encode());seal('paired.jsonl',(''.join(js(v)+'\n'for v in changes)).encode())
if __name__=='__main__':
 import sys
 score(Path(sys.argv[1]))
