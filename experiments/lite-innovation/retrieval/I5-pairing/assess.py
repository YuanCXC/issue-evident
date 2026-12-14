"""Score ONLY the 177 sealed discovery items. No scores from other partitions."""
from engine import *
def score(R,P,Y):
 frozen();H=json.load(open('sealed.json'));assert sha(Path('decisions.jl').read_bytes())==H['digest']
 ids=selected(R);X=load('decisions.jl');assert X.keys()==ids
 b=Y.read_bytes();assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()=='0436267d090be06c16441c8138d9d722a07079d2'
 truth={z['iid']:z for z in chosen_lines(Y,ids)};assert truth.keys()==ids
 Z={}
 for i,r in sorted(X.items()):
  y=truth[i];assert y['snapshot_id']==r['snapshot_id']
  pkt=json.load(gzip.open(P/(i+'.json.gz')));B=set(map(tuple,pkt['bound']));g=set(map(tuple,y['targets']));missing=set(map(hashkey,g-B))
  s=r['donor'];v=r['I5'];old=g&B;arms={'original':old}
  for a,c in v['arms'].items():
   if not c:arms[a]=old;continue
   before=tuple(s['key']);after=tuple(c['key']);assert before in B and after not in B
   u=B-{before}|{after};assert len(u)==len(B)
   arms[a]=u&g
  Z[i]=dict(repo=y['repo'],targets=len(g),raw=len(missing&set(v['raw'])),line=len(missing&set(v['line'])),hits={a:len(t) for a,t in arms.items()},edits={a:[len(t-old),len(old-t)] for a,t in arms.items()},pairs={a:[len(arms['full']-t),len(t-arms['full'])] for a,t in arms.items()})
 def totals(ids):
  return {a:sum(Z[i]['hits'][a] for i in ids) for a in next(iter(Z.values()))['hits']}
 scores=totals(Z);drop=[totals([i for i,r in Z.items() if r['repo']!=k]) for k in sorted({r['repo'] for r in Z.values()})]
 t={k:sum(v[k] for v in Z.values()) for k in ('targets','raw','line')};assert scores['original']==170 and t['targets']==186
 out=dict(lock=H,hits=scores,drop=drop,diagnostic=t)
 for tag in ('edits','pairs'):
  values={}
  for a in scores:
   signal=[v[tag][a] for v in Z.values()];gain=sum(x for x,y in signal);loss=sum(y for x,y in signal);wins=sum(x>y for x,y in signal);losses=sum(x<y for x,y in signal);n=wins+losses
   values[a]=dict(gain=gain,loss=loss,wins=wins,losses=losses,tied_exchange=sum(x==y==1 for x,y in signal),p=min(1.,2*sum(math.comb(n,j) for j in range(min(wins,losses)+1))/2**n))
  out[tag]=values
 out['advance']=H['informative'] and all(scores['full']>v for a,v in scores.items() if a!='full') and all(s['full']==max(s.values()) for s in drop)
 Path('case.jl').write_text(''.join(json.dumps(dict(iid=i,**v),sort_keys=True)+'\n' for i,v in Z.items()))
 return out
if __name__=='__main__':print(json.dumps(score(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
