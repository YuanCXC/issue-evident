"""Evaluate outcome differences only after verifying immutable decisions. stdlib only."""
from base import *
def sig(a,b):
 w=a+b
 return min(1.,2*sum(math.comb(w,j)for j in range(min(a,b)+1))/2**w)
def evalgroup(rows,labels,logging=False):
 arms=list(rows[0]['picks']);scores={};dif={};logs=[]
 def hit(r,k):return set(r['picks'][k])&set(labels[r['iid']]['gold'])
 def den(r):return labels[r['iid']]['n']
 def total(fn):return sum(fn(r)for r in rows)
 for k in arms:
  scores[k]=dict(hits=total(lambda r:len(hit(r,k))),single=total(lambda r:den(r)==1 and bool(hit(r,k))),
    complete=total(lambda r:den(r)>=2 and len(hit(r,k))==den(r)),swaps=total(lambda r:r['picks'][k]!=r['picks']['T7']),
    ineligible=total(lambda r:not den(r)),macro=round(total(lambda r:len(hit(r,k))/den(r) if den(r)else 0)/max(1,total(lambda r:den(r)>0)),8))
  if k=='full':continue
  w=l=plus=minus=forks=0;rs=Counter()
  for r in rows:
   u=hit(r,'full');v=hit(r,k)
   a=len(u-v);b=len(v-u);plus+=a;minus+=b;w+=a>b;l+=a<b
   forks+=r['picks'][k]!=r['picks']['full']
   rs[r['repo']]+=a-b
   if logging and (a or b):logs.append(dict(iid=r['iid'],against=k,recovered=sorted(u-v),lost=sorted(v-u)))
  dif[k]=dict(gained=plus,lost=minus,net=plus-minus,w=w,l=l,paired_sign=sig(w,l),forks=forks,repo_net=dict(rs),drop_repo_net={h:plus-minus-v for h,v in rs.items()})
 return dict(n=len(rows),targets=total(den),nsingle=total(lambda r:den(r)==1),nmulti=total(lambda r:den(r)>=2),scores=scores,against=dif),logs
def check():
 for p,h in json.loads(Path('freeze.json').read_bytes()).items():
  if not p.endswith('.z64') or Path(p).exists():assert sha(p)==h,p
 R=rows('prediction.jsonl');L={x['iid']:x for x in rows('labels.jsonl')}
 assert len(R)==len(L)==263
 groups={'all':R,'audit':[x for x in R if x['audit']],'transfer':[x for x in R if x['transfer']]}
 for h in sorted({x['repo']for x in R}):groups['repo_'+h]=[x for x in R if x['repo']==h]
 out={}
 for k,g in groups.items():
  z,log=evalgroup(g,L,k=='all')
  out[k]=z
  if k=='all':
   seal('paired.jsonl',''.join(dump(x)+'\n'for x in log))
   assert z['scores']['D']['hits']==184 and z['scores']['T7']['hits']==188 and z['targets']==276
  if k in ('all','audit','transfer'):
   print(k,z['n'],z['targets'],z['nsingle'],z['nmulti'])
   print('arm hits single complete full: gained/lost forks')
   for a,v in z['scores'].items():
    d=z['against'].get(a,{});print(a,v['hits'],v['single'],v['complete'],d.get('gained','-'),d.get('lost','-'),d.get('forks','-'))
 print('full vs T7',out['all']['against']['T7'])
 seal('summary.json',dump(out)+'\n')
if __name__=='__main__':check()
