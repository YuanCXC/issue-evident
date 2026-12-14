from select31 import *
from tempfile import TemporaryDirectory
def run():
 # No raw or true response file. A current repository answer is deliberately unreadable.
 R=get('candidate.b64')
 with TemporaryDirectory() as x:
  p=Path(x)
  for repo in sorted(set(r['repo']for r in R)):
   d={r['id']:{a[0]:(1<<10)-1 for a in r['tables']}for r in R if r['repo']==repo and r['dev']}
   store(str(p/(repo+'.json')),d)
  (p/'sympy.json').write_text('this held-out shard must not be accessed')
  z=select(R,'sympy',p)
  assert all(not t or max(map(abs,t['common']))==0 for t in z['pred'].values())
  assert all(t[1]['full']==t[1]['direct']for t in z['budget'].values())
 for r in R:
  for q in r['pairs']:
   j,w,X=design(r,q)
   assert X.shape==(len(w),44)
   rev=[q[1],q[0],q[2],[-a for a in q[3]],[[-a for a in z]for z in q[4]]]
   jj,ww,XX=design(r,rev)
   assert np.array_equal(X,-XX)and np.array_equal(j,jj)and np.array_equal(w,ww)
 print('Held-out shard unavailable; no audit labels; zero flips; reverse antisymmetry: OK')
if __name__=='__main__':run()
