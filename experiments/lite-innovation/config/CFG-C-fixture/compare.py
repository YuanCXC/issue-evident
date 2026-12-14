"""Rank-based controlled replay on ordinal projections; no untrusted execution."""
from source import *
def stats(rows,preds,labels,m='full'):
 assert len(rows)==len(preds)==len(labels)
 def evaluate(I):
  names=list(preds[0]);a={};pairs={}
  def rank(j,member):
   it=preds[j][member]
   return it.index(labels[j])+1 if labels[j] in it else 0
  for member in names:
   assert all(len(preds[j][member])==10 and len(set(preds[j][member]))==10 and all(0<=z<rows[j]['n'] for z in preds[j][member]) for j in I)
   a[member]=[rank(j,member) for j in I]
  def sign(w,l):
   n=w+l;return round(min(1,2*sum(math.comb(n,k) for k in range(min(w,l)+1))/2**n),7)
  def rr(k):return 1/k if k else 0.
  h={}
  for name,v in a.items():
   h[name]=dict(rr10=round(sum(map(rr,v))/(len(I) or 1),8),hit1=v.count(1),hit10=sum(bool(k) for k in v))
   if name==m:continue
   y=list(zip(map(rr,a[m]),map(rr,v)));g=sum(x>t for x,t in y);l=sum(x<t for x,t in y)
   pairs[name]=dict(diff_top1=sum(preds[j][m][0]!=preds[j][name][0] for j in I),diff_set=sum(set(preds[j][m])!=set(preds[j][name]) for j in I),diff_order=sum(preds[j][m]!=preds[j][name] for j in I),rr_win=g,rr_loss=l,sign_rr=sign(g,l),top1_gain=sum(x==1 and t!=1 for x,t in y),top1_loss=sum(x!=1 and t==1 for x,t in y),rescue=sum(x>0 and t==0 for x,t in y),loss=sum(x==0 and t>0 for x,t in y))
  return dict(n=len(I),active=sum(rows[j]['active'] for j in I),metrics=h,compare=pairs,screen=all(h[m]['rr10']>h[c]['rr10'] and h[m]['hit10']>=h[c]['hit10'] for c in pairs))
 result=evaluate(range(len(rows)))
 gains={k:[] for k in result['compare']}
 for repo in sorted({v['repo'] for v in rows}):
  scores=evaluate([j for j,r in enumerate(rows) if r['repo']!=repo])['metrics']
  for k in gains:gains[k].append(round(scores[m]['rr10']-scores[k]['rr10'],8))
 result['deletion_delta_rr10']={k:[min(v),max(v)] for k,v in gains.items()}
 return result
def label_projection(base,phase,ids):
 p='learn.jl' if phase=='discovery' else 'truth.jl'
 labels={x['iid']:x['file'] for x in map(json.loads,(base/'retrieval'/p).read_text().splitlines()) if x['iid'] in ids}
 assert set(labels)==set(ids)
 pool=load(base/'retrieval'/'pool.jl')
 return [pool[i]['files'].index(labels[i]) if labels[i] in pool[i]['files'] else -1 for i in ids]
def safealias(repo):return sha(('group:'+repo).encode())[:12]
def rowhash(d):return sha((compact(d)+'\n').encode())
def save_or_check(path,z,verify):
 if verify:assert Path(path).read_bytes()==(compact(z)+'\n').encode(),path
 else:
  assert not Path(path).exists(),path
  write(path,z)
