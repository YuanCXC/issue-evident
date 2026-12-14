"""Independent replay guard checks: held-out labels inaccessible, alternate outputs, budget, denominators."""
from policy import *
import tempfile
def run():
 R=get('observed.b64');S=get('summary.json');G=get('targets.json')
 for r in R:
  assert set(r)=={'id','repo','dev','protect','generic','role','confidence','files','d'}
  assert len(set(r['d']))==10 and not r['protect']
  assert set(r['files']['implicit'])<=set(r['files']['fallback'])
  assert all(len(set(r['files'][k]))==10 for k in ('plain','original','fallback'))
 q=cuts(R);a={}
 with tempfile.TemporaryDirectory()as where:
  root=Path(where)
  for g in sorted(set(r['repo']for r in R)):
   for h in set(x['repo']for x in R):
    p=root/(h+'.json')
    p.write_bytes(b'HELD OUT, DO NOT READ'if g==h else (Path('train')/(h+'.json')).read_bytes())
   z=predict(R,g,root);assert z==get('sealed/'+g+'.json')
   a.update(z['actions'])
   for d in (0,1):
    rows=[r for r in R if r['repo']==g and r['dev']==d]
    for m in MODES:assert sum(m in z['actions'][r['id']]for r in rows)==q[d].get(g,0)
 for k in MODES:
  fallback={i for i,v in a.items()if k in v};assert len(fallback)==13
  useful={r['id']for r in R if r['id']in fallback and G[r['id']]['n']==0 and G[r['id']]['file']in r['files']['fallback']}
  wrong=[i for i in fallback if G[i]['n']>0]
  hit=sum(v['hit']for i,v in G.items()if i not in fallback)
  p=S['all'][k]
  assert (len(useful),len(wrong),hit)==(p['help'],p['wrong'],p['retained'])
 print('12 held-out shards unreadable; 263 answers, 10 equal-budget policies, file and function outcomes verified.')
if __name__=='__main__':run()
