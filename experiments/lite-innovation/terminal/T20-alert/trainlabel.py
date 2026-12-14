from base import *
R=rows('foundation.jsonl');L=rows('../t14/labels.jsonl');assert sha('../t14/labels.jsonl')=='07aad6c4dd8f9d5ef50b7a40e1dcf9ee5c06dea27dfcf509d459779be6a74917'
T=[]
for r,l in zip(R,L):
 assert r['iid']==l['iid']
 if not r['audit']and l['n']>0:
  T.append(dict(iid=r['iid'],hits=[j for j,t in enumerate(r['D'])if t in l['gold']],wide_present=int(bool(l['gold']))))
seal('train.jsonl',''.join(dump(t)+'\n'for t in T))
