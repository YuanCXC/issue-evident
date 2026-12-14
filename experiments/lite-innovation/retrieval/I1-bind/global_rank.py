"""Check only the original global function ranks, preliminary window and primitive IDs."""
from ledger import *
prefix='runs/s2-recovery/054-cross-file-search/20261119-clean-offline299/inputs/'
def pins(G):
 tree=json.load(G.open());assert not tree['truncated']
 return {Path(x['path']).stem:x['sha'] for x in tree['tree'] if x['path'].startswith(prefix) and x['path'].endswith('.json')}
def read_intake(C,i,pin,q,rank,extra,B):
 b=(C/(i+'.json')).read_bytes();assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()==pin
 x=json.loads(b);assert x['seeds']==rank[:10]
 assert x['issue']==q
 F=list(map(tuple,x['function_keys_top400']));W=set(rank[:10]+extra);assert len(W)==15 and len(F)<=400
 fo={k for k in F if k[0] not in W};bo={k for k in B if k[0] not in W}
 return W,list(dict.fromkeys(F)),dict(global_n=len(F),unique=len(set(F)),missing_inside=len(set(F)-B-fo),outside_original=len(fo),outside_missing=len(fo-bo),untraced_outside=len(bo-fo))
if __name__=='__main__':
 R,P,C,G=map(Path,sys.argv[1:]);L=load(R/'pool.jl');E=load(R/'imports.jl');H=pins(G);counts=Counter()
 for i in sorted(load(R/'cross.jl')):
  pkt=json.load(gzip.open(P/(i+'.json.gz')));q=json.loads(pkt['terminal_prefix'].split('\n',1)[1])['issue'];B=set(map(tuple,pkt['bound']))
  W,F,t=read_intake(C,i,H[i],q,L[i]['files'],E[i]['extra'],B)
  counts.update(t);counts['issues']+=1;counts['inside_gap_cases']+=t['missing_inside']>0
 print(dict(counts))
