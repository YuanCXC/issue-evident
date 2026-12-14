"""Read identity keys and structural references only. No labels."""
import sys,json,hashlib,gzip,re,math
from pathlib import Path
from collections import Counter,defaultdict
def load(p):return {v['iid']:v for v in map(json.loads,Path(p).read_text().splitlines())}
def sha(b):return hashlib.sha256(b).hexdigest()
def safe(p):
 return p.endswith('.py') and not re.search(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|docs?|benchmarks?)(?:/|[.\-_]|$)',p) and not p.rsplit('/',1)[-1].startswith(('test_','conftest')) and not p.endswith('_test.py') and not re.search(r'(?i)(?:^|/)migrations/[0-9]',p)
def history(pkt):
 keys=list(map(tuple,pkt['bound']));B=set(keys);L=pkt['library'];n=len(B)
 assert n==len(keys) and B=={tuple(c['key']) for c in L[:n]}=={tuple(c['key']) for c in L}
 assert keys==sorted(keys)
 ids={k:'F'+str(j) for j,k in enumerate(keys,1)}
 assert all(c['id']==ids[tuple(c['key'])] for c in L)
 ref=set(pkt['fallback']);protected=set()
 for opt in pkt['options']:
  protected.update(map(tuple,opt['roots']))
  for a in opt['arms'].values():
   for active in a.values():ref.update(active)
 for plan in pkt['plans']:
  for v in plan['arms'].values():
   if v is None:continue
   ref.update(v['cards'])
 protected.update(tuple(L[j]['key']) for j in ref)
 by=defaultdict(list)
 for j,c in enumerate(L):by[tuple(c['key'])].append(j)
 avail=[]
 for j,c in enumerate(L[:n]):
  k=tuple(c['key'])
  if k in protected or not safe(k[0]) or ('::'.join(k)+' ') in pkt['plan_prompt']:continue
  if not c['source_lines'] or len(c['ranges'])!=1 or len(c['source_lines'])>8:continue
  avail.append(j)
 return B,by,protected,ref,avail
def check(R,P):
 totals=Counter();len8=Counter()
 for i in sorted(load(R/'cross.jl')):
  pkt=json.load(gzip.open(P/(i+'.json.gz')))
  B,by,protected,ref,avail=history(pkt);L=pkt['library'];totals.update(dict(cases=1,identities=len(B),available=len(avail),with_donor=int(bool(avail)),with_single=int(any(len(by[tuple(L[c]['key'])])==1 for c in avail)),single=sum(len(by[tuple(L[c]['key'])])==1 for c in avail),protected=len(protected),primary=len(B),cards=len(L)))
  if avail:
   c=max(avail,key=lambda j:(len(L[j]['source_lines']),L[j]['tokens'],j));len8[len(L[c]['source_lines'])]+=1
 print(dict(totals),dict(len8))
if __name__=='__main__':check(*map(Path,sys.argv[1:]))
