"""Post hoc exclusions and rewired per-repository capacity. No model refitting."""
from choose import *
def report():
 R=unpack('numeric.z64');X=unpack('offers.z64');L=rows('labels.jsonl')
 def tab(ids,mode):
  V=run(R,X,mode,ids)
  return dict(n=len(ids),targets=sum(L[i]['n']for i in ids),hits={a:sum(len(set(t[i])&set(L[i]['gold']))for i in ids)for a,t in V.items()})
 allids=scopes(R)['all'];clean=scopes(R)['stricter'];out={}
 T22={'django-14534','sympy-14396','sympy-22005','sympy-24909'}
 for mode in ['T21','D']:
  dic={}
  for k,ids in [('main',allids),('stricter',clean)]:
   dic[k+'_without_T22']=tab([i for i in ids if R[i]['iid'].split('__')[-1]not in T22],mode)
  for repo in sorted(set(r['repo']for r in R)):
   dic['without_'+repo]=tab([i for i in allids if R[i]['repo']!=repo],mode)
  out[mode]=dic
 seal('sensitivity.json',dump(out)+'\n')
 print(out['T21']['without_django'],out['T21']['stricter_without_T22'])
if __name__=='__main__':report()
