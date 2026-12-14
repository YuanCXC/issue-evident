from rank import *
def predict():
 R=data();p=rows('reference.jsonl');z=rows('pred.jsonl');out=calculate(R,p)
 for j,row in enumerate(out):
  assert p[j]['iid']==z[j]['iid']==R[j]['iid']
  for a,v in row.items():
   v['t27']=v.pop('full')
   for k,x in z[j][a].items():
    assert k not in v;v[k]=sorted(range(10),key=lambda h:-x[h])
 seal('orders.z64',encode(out))
 files=['PLAN.md','prior.sha256','numeric.z64','bindings.json','learn.py','execute.py','loss.py','pred.jsonl','orders.z64','folds.json']
 seal('freeze.json',dump({f:sha(f)for f in files})+'\n')
 for a in ['rich','bare']:
  print(a, {k:sum(z[a]['full']!=z[a][k]for z in out)for k in out[0][a]})
if __name__=='__main__':predict()
