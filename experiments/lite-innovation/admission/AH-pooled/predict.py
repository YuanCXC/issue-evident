"""Enumerate shared and individual 3-card admissions. No target read or historical terminal outcomes."""
from common import *
COMB=tuple(itertools.permutations(range(3)))
def packing(mask):
 return next((pm for pm in COMB if all(mask[pm[s]]&(1<<s) for s in range(3))),None)
match={(a,b,c):packing((a,b,c)) for a,b,c in itertools.product(range(8),repeat=3)}
Item=collections.namedtuple('Item','j f n code card mask seen offer lex dist iv')
def make(p,m,seats,caps,old):
 by=archived(p);weights=dictionary(p,by)
 kept=coverage([c for n,c in enumerate(old) if n not in seats],weights)
 previous=coverage(old,weights)
 index={w:1<<i for i,w in enumerate(weights)}
 vals={i:weights[w] for w,i in index.items()}
 @functools.lru_cache(None)
 def value(bits):
  answer=0
  while bits:
   k=bits&-bits;answer+=vals[k];bits^=k
  return answer
 req1=req2=none=solo=solelost=0
 for w,v in previous.items():
  gap=min(2,len(v))-len(kept[w]);b=index[w]
  if gap>=1:req1|=b
  if gap==2:req2|=b
  if not v:none|=b
  elif len(v)==1:
   if kept[w]:solo|=b
   else:solelost|=b
 def wordmask(ws,f):
  seen=offer=0
  for w in ws&weights.keys():
   bit=index[w];seen|=bit
   if f not in kept[w]:offer|=bit
  return seen,offer
 anchors=defaultdict(list);lib=p['lib']
 for k in p['base'][:10]:
  if k in by:
   r=lib[by[k][0]]['source_lines']
   if r:anchors[k[0]].append((min(r),max(r)))
 stats={};fixed=set(p['base']);newbit=none|solo
 for k,jj in by.items():
  if k in fixed:continue
  j=jj[0];card=lib[j];r=lines(card)
  if len(r)<2:continue
  assert len(card['ranges'])==1 and [n for n,_ in r]==card['source_lines'] and re.match(r'^\s*(async )?def\s+',r[0][1])
  f=k[0];lo,hi=r[0][0],r[-1][0]
  dist=min((abs(lo-z) for z,t in anchors[f]),default=10**7)
  iv=min((max(0,lo-t,z-hi) for z,t in anchors[f]),default=10**7)
  c=render(card,0);seen,offer=wordmask(shown(c),f)
  stats[j]=(dist,iv,-value(seen),j,-value(offer&req1),-value(offer&newbit))
 chosen=set()
 for idx in range(6):
  chosen.update(sorted(stats,key=lambda j:(stats[j][idx],stats[j][2],j))[:5])
 variants={}
 for j in sorted(chosen):
  f=p['keys'][j][0];vc={}
  for n in range(2,min(len(lib[j]['source_lines']),8)+1):
   c=render(clip(lib[j],n),seats[0]);seen,offer=wordmask(shown(c),f)
   ct=scalar(c,m);mask=sum((1<<t) for t,cap in enumerate(caps) if fits(ct,cap))
   vc[n]=Item(j,f,n,ct[1],ct[2],mask,seen,offer,value(seen),stats[j][0],stats[j][1])
  variants[j]=vc
 return variants,(req1,req2,none,solo,solelost),value,len(stats)
def choose(v,params,value,caps,q):
 req1,req2,none,solo,solelost=params
 best={};qualified=[];unions={'shared':set(),'private':set(),'equal':set(),'available':set()}
 def compete(key,r,ijk):
  if key not in best or r>best[key][0]:best[key]=(r,ijk)
 budget=total(caps)
 # All ordered visible allocations, assigned to an unordered triple of original primary-card IDs.
 splits=[(a,b,3*q-a-b) for a in range(2,9) for b in range(2,9) if 2<=3*q-a-b<=8]
 reachable=0;permitted=0
 for i,j,k in itertools.combinations(v,3):
  vi,vj,vk=v[i],v[j],v[k]
  for x,y,z in splits:
   if x not in vi or y not in vj or z not in vk:continue
   a,b,c=vi[x],vj[y],vk[z];code=a.code+b.code+c.code;card=a.card+b.card+c.card
   if code>budget[1] or card>budget[2]:continue
   reachable+=1;unions['available'].update((i,j,k))
   once=a.offer|b.offer|c.offer
   twice=((a.offer&b.offer) if a.f!=b.f else 0)|((b.offer&c.offer) if b.f!=c.f else 0)|((a.offer&c.offer) if a.f!=c.f else 0)
   protected=(not req1&~once) and (not req2&~twice)
   gain=value(once&(none|solo))+value(twice&(none|solelost))
   lexical=a.lex+b.lex+c.lex
   ids=(-i,-j,-k,x,y,z)
   r=(gain,-(a.dist+b.dist+c.dist),lexical,ids)
   data=(a,b,c)
   compete('no_protect',r,data)
   compete('near',(tuple(sorted(((-h.dist,h.lex,-h.j) for h in data),reverse=True)),ids),data)
   compete('interval',(tuple(sorted(((-h.iv,h.lex,-h.j) for h in data),reverse=True)),ids),data)
   compete('lex',(tuple(sorted(((h.lex,-h.j) for h in data),reverse=True)),ids),data)
   compete('order',ids,data)
   if not protected:continue
   permitted+=1;unions['shared'].update((i,j,k));qualified.append((code,card,r,data))
   compete('full',r,data)
   compete('presence',(value(once&none),*r[1:]),data)
   if x==y==z:
    unions['equal'].update((i,j,k));compete('equal',r,data)
   if match[(a.mask,b.mask,c.mask)] is not None:
    unions['private'].update((i,j,k));compete('no_pool',r,data)
 if 'full' not in best:return None,'no protected triple'
 if 'no_pool' not in best:return None,'no private triple'
 if 'equal' not in best:return None,'no equal triple'
 if best['full'][0][0]<=0:return None,'no increase'
 b2=best['no_pool'][1];smax=sum(h.code for h in b2);cmax=sum(h.card for h in b2)
 for code,card,r,data in qualified:
  if code<=smax and card<=cmax:compete('tight',r,data)
 assert set(best)==set(ARMS)
 return (best,{k:sorted(vv) for k,vv in unions.items()},reachable,permitted),'active'
def one(d,i):
 p=d.packet(i);m=d.m;lib=p['lib'];old=[render(lib[j],n) for n,j in enumerate(p['table'])]
 costs=[scalar(c,m) for c in old];cand=[n for n in range(len(old)) if not locked(p,n)]
 s=ref_S(p,m)
 row=dict(id=kh(i),width=len(old),base=total(costs),original=p['sha'],tokens=p['estimate'],eligible=cand,ref=s)
 def skip(why):
  row.update(reason=why,draw={},seats=[]);return row
 if len(cand)<3:return skip('few unprotected seats')
 seats=sorted(sorted(cand,key=lambda n:(costs[n][0],costs[n][2],n),reverse=True)[:3]);caps=[costs[n] for n in seats]
 v,params,value,src=make(p,m,seats,caps,old)
 row.update(primary=src,offers=list(v),gap=params[0].bit_count()+params[1].bit_count(),caps=caps)
 for q in range(min(5,sum(r[0] for r in caps)//3),1,-1):
  chosen,why=choose(v,params,value,caps,q)
  if chosen is not None:break
 else:return skip(locals().get('why','line shortage'))
 best,unions,reachable,permitted=chosen
 draw={};memo={}
 for name in ARMS:
  rank,data=best[name];pm=match[tuple(c.mask for c in data)];frag=tuple((data[t].j,data[t].n) for t in (pm or COMB[0]))
  if frag not in memo:
   out=show(m,p,seats,frag)
   assert out['edit']==(3*q,sum(c.code for c in data),sum(c.card for c in data)) and fits(out['edit'],total(caps))
   out.update(nonlocal_set=pm is None)
   memo[frag]=out
  result=memo[frag]
  if name=='tight' and result['tokens']>draw['no_pool']['tokens']:result=draw['no_pool']
  elif result['tokens']>p['estimate']:return skip('prompt limit')
  draw[name]=result
 assert fits(draw['tight']['edit'],draw['no_pool']['edit']) and not draw['no_pool']['nonlocal_set']
 row.update(reason='active',q=q,union=unions,visible_triples=reachable,preserved_triples=permitted,draw=draw,seats=seats)
 return row
def seal():
 verify_files();check_file('method.sha256')
 d=Reader();rows=[];tick=time.time()
 for i in sorted(d.ref):
  rows.append(one(d,i))
  if len(rows)%15==0:print(len(rows),round(time.time()-tick,2),dict(Counter(r['reason'] for r in rows)),flush=True)
 assert {r['id'] for r in rows}==SCOPE
 dst=Path('results/decisions.jl');dst.write_text(''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows))
 Path('results/prediction.sha256').write_text(filehash(dst)+'  '+str(dst)+'\n')
 active=[r for r in rows if r['draw']]
 def keys(a):return {j for _,j,_ in a['swaps']}
 meta={'n':len(rows),'frequencies':dict(Counter(r['reason'] for r in rows)),'active':len(active),'different':{n:sum(keys(r['draw'][n])!=keys(r['draw']['full']) for r in active) for n in ARMS},'different_hash':{n:sum(r['draw'][n]['hash']!=r['draw']['full']['hash'] for r in active) for n in ARMS},'gain_of_support':sum(len(set(r['union']['shared'])-set(r['union']['private'])) for r in active),'shared_only_triples_selected':sum(r['draw']['full']['nonlocal_set'] for r in active),'rows_with_gap':sum(r['gap']>0 for r in active),'pool':sum(len(r['offers']) for r in active),'new_excerpt_rows':sum(3*r['q'] for r in active)}
 Path('results/design.json').write_text(json.dumps(meta,sort_keys=True,indent=1)+'\n')
 print(filehash(dst),meta,flush=True)
if __name__=='__main__':seal()
