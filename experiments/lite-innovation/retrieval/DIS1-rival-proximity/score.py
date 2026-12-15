"""DIS1. Gated evaluation; no row-level labels are written out."""
from collections import Counter
from pathlib import Path
from fractions import Fraction as F
import sys,re,json,math,hashlib
sys.path.insert(0,str(Path(__file__).resolve().parent))
import inputs as b
from verify import verify,ARMS
HERE=Path(__file__).resolve().parent
def labels(home,rows):
 valid={}
 for r,t,paths,meta,archive in b.cases(home):
  assert all(r[x]==rows[r['idx']][x]for x in ('idx','group','guard'))
  if r['guard']:continue
  assert len(paths)==len(rows[r['idx']]['files'])
  valid[archive.stem]=(r['idx'],paths)
 assert len(valid)==171
 tree=json.loads((home/'retrieval/git-tree.json').read_bytes())
 pins={x['path']:x['sha'] for x in tree['tree']if x['type']=='blob'}
 assert b.sha(b.js(sorted(pins.items())).encode())==b.TREE and tree['sha']==b.REV
 def subset(lines,key):
  found={}
  for ln in lines.splitlines():
   x=re.search(rb'"iid"\s*:\s*"([A-Za-z0-9_\-]+)"',ln)
   assert x
   i=x[1].decode()
   if i not in valid:continue
   m=re.search(rb'"'+key+rb'"\s*:\s*',ln)
   assert m and i not in found
   y,_=json.JSONDecoder().raw_decode(ln[m.end():].decode())
   found[i]=y
  assert set(found)==set(valid)
  return found
 gold=subset(b.blob(home/'retrieval/spool',b.ORDER,pins),b'gold_files')
 cross=subset((home/'retrieval/retrieval/learn.jl').read_bytes(),b'file')
 out={}
 for i,(j,paths)in valid.items():
  assert isinstance(cross[i],str)and gold[i]==[cross[i]]
  out[j]=paths.index(cross[i])if cross[i]in paths else -1
 return out
def rank(sel,goal,n):
 if sel is None:sel=0
 assert 0<=sel<n
 order=([sel]+[j for j in range(n)if j!=sel])[:10]
 assert len(set(order))==len(order)==10
 return 1+order.index(goal)if goal in order else 0
def rr(v):return F(1,v)if v else F(0)
def num(a):return round(float(a),9)
def sig(a,b):
 n=a+b
 return num(min(1,F(sum(math.comb(n,t)for t in range(min(a,b)+1)),2**n)*2))
def metrics(rows,goal,matched):
 members=[*ARMS,'tie_total'];pred={k:{}for k in members};groups={}
 for i,g in goal.items():
  r=rows[i];d=r['decisions'];groups[i]=r['group']
  for k in members:
   sel=0 if matched and d['full']is None else d[k]
   pred[k][i]=rank(sel,g,len(r['files']))
 stats={};compare={};passed=True
 for k,x in pred.items():
  stats[k]=dict(mrr10=num(sum(map(rr,x.values()))/len(goal)),hit1=sum(r==1 for r in x.values()),hit10=sum(r>0 for r in x.values()))
  if k=='full':continue
  full=pred['full']
  delta={i:rr(full[i])-rr(x[i])for i in goal};hit={i:int(bool(full[i]))-int(bool(x[i]))for i in goal}
  win=sum(v>0 for v in delta.values());loss=sum(v<0 for v in delta.values())
  if k!='tie_total':passed&=sum(delta.values())>0 and sum(hit.values())>=0
  removed=[];hits=[]
  for group in set(groups.values()):
   idx=[i for i in goal if groups[i]!=group]
   removed.append(sum(delta[i]for i in idx)/len(idx));hits.append(sum(hit[i]for i in idx))
  compare[k]=dict(delta_rr=num(sum(delta.values())/len(delta)),wins=win,losses=loss,sign_p=sig(win,loss),rescues=sum(v==1 for v in hit.values()),displacements=sum(v==-1 for v in hit.values()),drop_group_delta_mrr=[num(min(removed)),num(max(removed))],drop_group_delta_hit=[min(hits),max(hits)])
 return dict(gate=passed,metrics=stats,full_minus_control=compare)
if __name__=='__main__':
 assert __debug__ and sys.version_info[:2]==(3,12)
 assert sys.argv[2]=='--independently-verified'
 for lock in ('prelock.sha256','method.sha256','scorelock.sha256'):
  for s in (HERE/lock).read_text().splitlines():
   h,name=s.split();b.hread(HERE/name,h)
 rows=[json.loads(s)for s in (HERE/'rows.jl').read_text().splitlines()]
 support=verify(rows)
 assert support==json.loads((HERE/'summary.json').read_text())and support['gate']
 y=labels(Path(sys.argv[1]).resolve(),rows)
 a=metrics(rows,y,True);c=metrics(rows,y,False)
 assert a['metrics']['full']==c['metrics']['full']
 print(json.dumps(dict(n=len(y),outside_window=sum(u==-1 for u in y.values()),matched=a,free=c,gate=(a['gate']and c['gate'])),indent=2,sort_keys=True))
