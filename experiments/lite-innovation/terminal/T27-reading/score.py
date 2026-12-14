from rank import *
def actual(v,T,C):
 s=0;n=0
 for j in v:
  n+=1;s|=1<<j
  if j in T:break
 assert T or C[s]==C[-1]
 return C[s],n
def pvalue(a,b):
 n=a+b
 return min(1.,sum(math.comb(n,j)for j in range(min(a,b)+1))*2/(2**n))
def score():
 for k,h in json.loads(Path('freeze.json').read_text()).items():assert sha(k)==h
 R=data();L=rows('labels.jsonl');V=json.loads(zlib.decompress(base64.b64decode(Path('orders.z64').read_bytes())))
 assert len(V)==len(R)==len(L)==263 and all(r['iid']==l['iid']for r,l in zip(R,L))
 exclusions=set('django-16408 matplotlib-22835 matplotlib-23562 pytest-5413 sympy-13647 sympy-16988 matplotlib-23563 sympy-23117 sympy-14396 django-14534 sympy-22005 sympy-24909'.split())
 parts=dict(all=list(range(263)),audit=[j for j,r in enumerate(R)if r['audit']],transfer=[j for j,r in enumerate(R)if r['transfer']],exact=[j for j,r in enumerate(R)if not r['fallback']],strict=[j for j,r in enumerate(R)if r['iid'].split('__')[-1]not in exclusions])
 for g in sorted({t['repo']for t in R}):parts['without_'+g]=[j for j,r in enumerate(R)if r['repo']!=g]
 O={};pairs=[]
 for metric in ['rich','bare']:
  actuals=[]
  for j,r in enumerate(R):
   C=costs(r[metric]);T={k for k,x in enumerate(r['T21'])if x in L[j]['gold']}
   z={k:actual(v,T,C)for k,v in V[j][metric].items()}
   pairs.append(dict(iid=r['iid'],metric=metric,cap=C[-1],orders=z))
   actuals.append((z,C[-1],len(T)))
  report={}
  for name,ids in parts.items():
   result={}
   for arm in V[0][metric]:
    length=0;ratio=0.;weighted=0;aa=0;w=l=nf=tg=0;fr=set()
    for i in ids:
     t,total,b=actuals[i];c,n=t[arm]
     tg+=b;w+=int(t['full'][0]<c);l+=int(t['full'][0]>c)
     if V[i][metric]['full']!=V[i][metric][arm]:
      nf+=1;fr.add(R[i]['repo'])
     length+=c;ratio+=c/total;weighted+=n;aa+=total
    result[arm]=dict(n=len(ids),read=length,all=aa,targets_found=tg,avg_cards=round(weighted/len(ids),8),mean_cost=round(ratio/len(ids),9),full_wins=w,full_losses=l,sign_p=round(pvalue(w,l),9),different=nf,repos=len(fr))
   report[name]=result
   if name in ['all','audit','transfer','exact','strict']:print(metric,name,{k:round(d['mean_cost']*100,4)for k,d in result.items()})
  O[metric]=report
 assert O['rich']['all']['full']['targets_found']==194
 seal('results.json',dump(O)+'\n');seal('paired.z64',encode(pairs))
if __name__=='__main__':score()
