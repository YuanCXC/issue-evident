"""Post-seal support diagnostic, not realized recall."""
from opportunity import *
def audit(R,P,Y):
 fixed();s=json.load(open('sealed.json'));assert sha(Path('decisions.jl').read_bytes())==s['digest']
 b=Y.read_bytes();assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()=='0436267d090be06c16441c8138d9d722a07079d2'
 gold=load(Y);labels=load(R/'pool.jl');X=load('decisions.jl');assert X.keys()==load(R/'cross.jl').keys() and len(X)==263
 groups=defaultdict(Counter)
 for i,x in X.items():
  pkt=json.load(gzip.open(P/(i+'.json.gz')));assert gold[i]['snapshot_id']==x['snapshot_id']==pkt['snapshot_id']
  B=set(map(tuple,pkt['bound']));g=set(map(tuple,gold[i]['targets']));missing=set(map(digest,g-B));allgold=set(map(digest,g))
  w=dict(n=1,original=len(B&g),targets=len(g),missing=len(missing))
  for k in levels:
   z=x['available'][k];assert len(z)==len(set(z))
   t=len(set(z)&missing);assert t==sum(h in z for h in allgold)
   w[k]=t;w[k+'_cases']=int(t>0)
  for a in ('all',labels[i]['split']):groups[a].update(w)
 assert groups['all']['missing']==23 and groups['all']['targets']==276
 return dict(lock=s,counts={k:dict(v) for k,v in groups.items()},run_ranking=groups['all']['fit']>0)
if __name__=='__main__':print(json.dumps(audit(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
