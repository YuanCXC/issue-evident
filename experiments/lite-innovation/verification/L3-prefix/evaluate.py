"""Exact replay. Uses anonymous L1 projection plus only the trivalent results and costs from the L3 projector."""
import json,hashlib,sys
from pathlib import Path
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parent))
import file_policy as F
def sha(b):return hashlib.sha256(b).hexdigest()
def project(raw,types,cost,pre,mode,reveal):
 seen=dict(pre);opened=[]
 if mode=='vector':
  choices=sorted(set(v[2] for i,v in enumerate(raw) if i not in seen))
  for f in choices:
   opened.append(f);seen.update(reveal(f))
  assert len(seen)==len(raw)
 conjs=F.terms(raw)
 while True:
  proved,unknown=F.pending(conjs,raw,seen)
  if not unknown:break
  j,=F.schedule('no_cover',raw,unknown,cost)
  assert j not in opened
  opened.append(j);seen.update(reveal(j))
 return opened,proved,F.queue(proved,types),seen
def trial(row,mask,views):
 assert row['id']==mask['id']
 bits=row['bits'];raw=row['raw'];cost=row['bytes'];data=mask['pre']
 def open_file(j):return {i:bits[i] for i,r in enumerate(raw) if r[2]==j}
 assert len(data)==len(raw)==len(bits) and all(len(s)==len(views) for s in data)
 n=sum(len(bytes.fromhex(x)) for x in mask['meta'])
 arms={}
 for k,t in enumerate(views+['unindexed']):
  aux=n if t!='unindexed' else 0
  known={i:r[k] for i,r in enumerate(data) if r[k]!=-1} if aux else {}
  assert all(v==bits[i] for i,v in known.items())
  result=dict(index=aux,resolved=len(known),positive=sum(known.values()),negative=len(known)-sum(known.values()))
  for m in ('vector','queue'):
   used,proved,queue,revealed=project(raw,row['types'],cost,known,m,open_file)
   if m=='vector':assert [revealed[i] for i in range(len(raw))]==bits
   assert sorted([a,f] for a,f in proved)==row['expected'] and queue==row['order']
   result[m]=dict(files=used,bytes=aux+sum(cost[j] for j in used))
  arms[t]=result
 return {k:row[k] for k in ('id','split','repo')}|dict(arms=arms)
def report(rows,m):
 result={}
 for arm in rows[0]['arms']:
  by=Counter();win=lose=0;totals=Counter()
  for r in rows:
   x=r['arms'][arm];dual=r['arms']['dual']
   d=x[m]['bytes']-dual[m]['bytes'];by[r['repo']]+=d;win+=d>0;lose+=d<0
   totals.update(bytes=x[m]['bytes'],opened=len(x[m]['files']),idx=x['index'],active=int(bool(x[m]['files'])),resolved=x['resolved'],positive=x['positive'],negative=x['negative'])
  result[arm]=dict(totals)|dict(gap=sum(by.values()),cheaper=win,costlier=lose,ties=len(rows)-win-lose,sign_p=F.sign(win,lose),
     by_repo=dict(sorted(by.items())),worst_remove_one=min(sum(by.values())-v for v in by.values()))
 strongest=min((a for a in result if a!='dual'),key=lambda a:result[a]['bytes'])
 return dict(n=len(rows),table=result,best=strongest,pass_screen=result[strongest]['gap']>0)
def run(atoms,root,out):
 out.mkdir(exist_ok=True,parents=True)
 info=json.loads((root/'projection.json').read_text());aa=atoms.read_bytes();bb=(root/'partial.jsonl').read_bytes()
 assert sha(aa)==info['atoms_sha256'] and sha(bb)==info['partial_sha256']
 refs={x['id']:x for x in map(json.loads,aa.splitlines())}
 masks={x['id']:x for x in map(json.loads,bb.splitlines())}
 assert refs.keys()==masks.keys() and len(refs)==263
 rows=[trial(r,masks[i],info['views']) for i,r in refs.items()]
 data=''.join(F.compact(r) for r in rows).encode()
 (out/'traces.jsonl').write_bytes(data)
 summary={'sha_traces':sha(data)}
 for m in ('vector','queue'):
  summary[m]={}
  for group in ('discovery','audit','all'):
   sel=[r for r in rows if group=='all' or r['split']==group]
   a=summary[m][group]=report(sel,m)
   print(m,group,a['n'],a['pass_screen'],a['best'])
   for name,z in a['table'].items():print(name,*(z[f] for f in ('bytes','idx','opened','active','resolved','positive','negative','gap','cheaper','costlier','sign_p','worst_remove_one')))
 summary['screen']=all(summary['vector'][g]['pass_screen'] for g in ('discovery','audit'))
 (out/'results.json').write_text(json.dumps(summary,sort_keys=True,indent=2)+'\n')
if __name__=='__main__':run(*map(Path,sys.argv[1:]))
