from loss import *
from fit import fit,softmax
from rank import *
MODES=('full','additive','single','steps')
def train():
 test()
 R=data();lines=Path('labels.jsonl').read_text().splitlines();p0=rows('reference.jsonl')
 out=[{'iid':r['iid']}for r in R]
 hist={}
 for g in sorted({r['repo']for r in R}):
  train=[];Y=[];ids=[]
  for j,r in enumerate(R):
   if r['repo']==g or r['audit']:continue
   t=json.loads(lines[j]);assert r['iid']==t['iid']
   loc=[h for h,s in enumerate(r['D'])if s in t['gold']]
   if loc:train.append(r['D_x']);Y.append(loc);ids.append(j)
  X=np.asarray(train)/100;w0=fit(X,Y)
  hist[g]=dict(n=len(Y),multi=sum(len(s)>1 for s in Y))
  for name in ('rich','bare'):
   examples=[(x,y,R[h]['D_'+name])for x,y,h in zip(X,Y,ids)]
   B={k:learn(w0,build(examples,k))for k in MODES}
   for j,r in enumerate(R):
    if r['repo']!=g:continue
    x=np.asarray(r['T21_x'])/100;c=cap(r[name]);assert len(c)==10
    p=np.maximum(1,np.rint(1.e9*softmax(x@w0))).astype(np.int64).tolist()
    assert p==p0[j]['p']and p0[j]['iid']==r['iid']
    out[j][name]={k:np.rint((x@w-np.log(c))*1.e8).astype(np.int64).tolist()for k,w in B.items()}
 seal('pred.jsonl',''.join(dump(y)+'\n'for y in out));seal('folds.json',dump(hist)+'\n')
 print(sha('pred.jsonl'))
if __name__=='__main__':train()
