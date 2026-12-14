"""Independent enumeration against the closed-form opportunity counts."""
from io33 import *
from collections import Counter
def check_all():
 verify('freeze.sha256');verify('sealed.sha256')
 R=get('pool.b64');G=get('targets.json');Z=get('boundary.json')
 S={i:v for p in Path('seats').glob('*.json')for i,v in get(p)['seats'].items()}
 for name,rows in [('all',R),('dev',[r for r in R if r['dev']]),('audit',[r for r in R if not r['dev']])]:
  c=Counter();gain=set();relax=set()
  for r in rows:
   i=r['id'];d=r['p'];g=G[i];real=g['file'];hits=set(g['hit'])
   assert len(d)==10
   valid=[]
   for j in range(10):
    if d.index(d[j])==j:continue
    valid.append(j);c.update(slots=1,risk_slots=int(j in hits))
    rest=d[:j]+d[j+1:];assert set(rest)==set(d)
    for file in r['wide']:
     output=rest+[file];assert len(output)==10 and file not in rest
     c.update(wide_pairs=1)
     success=not g['n']and real not in d and real in output
     if success:relax.add(i)
     if file in r['new']:
      c.update(pairs=1,safe_pairs=int(j not in hits),empty_new_file_pairs=int(success))
      if success:gain.add(i)
   s=S[i];assert valid==s['eligible']
   if valid:
    assert s['duplicate']==valid[-1]and s['low']in valid
    c.update(duplicate_at_risk=int(s['duplicate']in hits),low_at_risk=int(s['low']in hits),chosen_differ=int(s['low']!=s['duplicate']))
  c.update(empty_new_file_tasks=len(gain),wide_empty_new_file_tasks=len(relax))
  assert gain=={v['id']for v in Z[name]['opportunity']if v['strict']} and relax=={v['id']for v in Z[name]['opportunity']}
  assert all(x==Z[name]['totals'][k]for k,x in c.items())
  print(name,'brute force:',c['pairs'],c['wide_pairs'],'opportunities:',len(gain),len(relax))
if __name__=='__main__':check_all()
