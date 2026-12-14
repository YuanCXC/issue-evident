"""Scoring-only extraction. Never use labels or edit statuses in routing."""
from observe import *
def read(p,g,R):
 return {iid(b):json.loads(b)for b in blob(p,g).splitlines()if iid(b)in R}
def project(C,S,G,T):
 verify('freeze.sha256');verify('sealed.sha256')
 R=cohort(C);A=read(G,'0436267d090be06c16441c8138d9d722a07079d2',R)
 D=read(T,'2fbe7f2dd3b35e2dee961ed88b97e08b70b0ac4c',R)
 F=read(S/'runs/s1-file-selection/045-curaloc-model-prompt/20261119-file-window-coverage/rows.jsonl','b2f532f1d002b8d418f2c2e9477dab61537fa14a',R)
 U=read(S/'runs/s2-recovery/112-dir-import-downstream/20261123-full299/rows.jsonl','12af54e6bde4b3881e0c671bdf24c05bda34d94e',R)
 assert A.keys()==R.keys()==D.keys()==F.keys()==U.keys()
 X={r['id']:r for r in get('observed.b64')};out={}
 for i in sorted(R,key=aid):
  a=A[i];d=D[i];x=X[aid(i)];path,=F[i]['gold_files'];f,=a['files']
  assert a['snapshot_id']==R[i]['snapshot_id']and a['base_commit']==R[i]['commit']
  assert f['status']=='aligned' and path==f['old_path']==f['new_path']
  tags={v['status']for v in f['edits']};old={tuple(key)for key in a['targets']}
  assert bool(old)==('original_function' in tags)and all(key[0]==path for key in old)
  ed={tuple(z['target'])for z in f['edits']if z['status']=='original_function'}
  assert old==ed
  selected=[tuple(z)for z in d['selected']];assert len(set(selected))==10
  assert [sha(dump([i,*z]))for z in selected]==x['d']
  hit=len(old.intersection(selected));assert len(d['hits'])==hit and len(old)==d['gold']
  first=F[i]['files'][:10];assert first==U[i]['s1_10']
  cand=choices(selected,first,U[i]['extra'])
  assert {k:[filehash(i,j)for j in t]for k,t in cand.items()}==x['files']
  out[aid(i)]=dict(n=len(old),hit=hit,file=filehash(i,path),new=int('new_function'in tags))
 assert sum(row['n']for row in out.values())==276 and sum(row['hit']for row in out.values())==184
 store('targets.json',out)
 print('checked 159/045/112 and D 263; old-target free',sum(not r['n']for r in out.values()))
if __name__=='__main__':
 import sys
 project(*map(Path,sys.argv[1:5]))
