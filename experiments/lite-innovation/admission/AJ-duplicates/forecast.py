"""AJ unlabelled matched decisions. Only benchmark static pre-fix cards; no labels or model outcomes."""
from fractions import Fraction
from structures import *
A=('full','raw','overlap','text_near','lexical','near','interval','order')
B=('structural','lexical','last')
def dice(a,b):
 d=sum(a.values())+sum(b.values())
 return Fraction(2*sum((a&b).values()),d) if d else Fraction()
def bag(c):
 s=c['qname']+' '+c['source']
 return Counter(t for w in re.findall(r'[A-Za-z_]\w*',s,re.ASCII) for t in words(w))
def render_one(p,m,n,j):
 t=p['table'].copy();assert not locked(p,n) and j<len(p['bound']) and p['keys'][j] not in p['base']
 old=t[n];t[n]=j;assert len(set(p['keys'][idx] for idx in t))==len(t)
 h,cost=m.meter(p['iid'],p['issue'],p['lib'],t)
 units=scalar(render(p['lib'][j],n),m)
 assert fits(units,scalar(render(p['lib'][old],n),m))
 return dict(slot=n,j=j,digest=h,tokens=cost,units=units)
def choices(p,m,db,peers):
 t=p['table'];L=p['lib'];N=len(p['bound']);V=set(p['base'])
 assert V.isdisjoint({p['keys'][j] for j in db if j not in t})
 cards={j:render(L[j],0) for j in db};bags={j:bag(c) for j,c in cards.items()}
 def shape(n):
  return max(dice(db[t[n]]['edges'],db[t[v]]['edges']) for v in peers[n])
 def plain(n):
  return max(dice(bags[t[n]],bags[t[v]]) for v in peers[n])
 choose=dict(structural=max(peers,key=lambda n:(shape(n),n)),lexical=max(peers,key=lambda n:(plain(n),n)),last=max(peers))
 slot=choose['structural']
 caps={u:scalar(render(L[t[u]],u),m) for u in set(choose.values())}
 by=archived(p);freq=Counter(w for rec in db.values() for w in rec['code'])
 weights={w:1+round(1000000*math.log((len(db)+1)/(q+1))) for w,q in freq.items()};lexw=dictionary(p,by)
 value=lambda w:sum(weights[z] for z in w);gaps=defaultdict(list)
 for k in p['base'][:10]:
  if k in by:
   v=L[by[k][0]]['source_lines']
   if v:gaps[k[0]].append((min(v),max(v)))
 seen=[k for n,k in enumerate(t) if n!=slot and k in db]
 # A word never needs to be rewarded twice in the same candidate.
 offers=[];stats=Counter();Bopts=[]
 for j in sorted(db):
  if j in t:continue
  assert j<N and p['keys'][j] not in V
  c=render(L[j],slot);cost=scalar(c,m)
  if not c['lines'] or not fits(cost,caps[slot]):continue
  ev=db[j]['code'];serial=shown(c)&lexw.keys()
  old=set();near=set();txt=set()
  for k in seen:
   common=ev&db[k]['code']
   if not common or not separated(db[j],db[k]):continue
   old.update(common)
   if similar(db[j]['edges'],db[k]['edges']):near.update(common)
   if dice(bags[j],bags[k])>=Fraction(2,3):txt.update(common)
  lo,hi=min(c['lines']),max(c['lines']);pairs=gaps[c['path']]
  start=min((abs(lo-a) for a,b in pairs),default=10**7)
  interval=min((max(0,lo-b,a-hi) for a,b in pairs),default=10**7)
  idf=sum(lexw[z] for z in serial)
  row=(j,value(ev-near),value(ev),value(ev-old),value(ev-txt),idf,-start,-interval,-j)
  offers.append(row)
  stats.update(dict(any_code=int(bool(ev)),discount=int(bool(near)),text_discount=int(bool(txt)),novel=int(bool(ev-near)),changes_vs_text=int(near!=txt)))
  if len(peers)>=2 and all(fits(scalar(render(L[j],u),m),h) for u,h in caps.items()):Bopts.append(row)
 row=dict(donors=choose,offers=offers,stats=dict(stats),pair_pool=[r[0] for r in Bopts],A={},B={})
 if len(offers)>=2:
  selected={n:max(offers,key=lambda r:(r[q],r[5],-r[0]))[0] for q,n in enumerate(A,1)}
  memo={j:render_one(p,m,slot,j) for j in set(selected.values())}
  if all(w['tokens']<=p['estimate'] for w in memo.values()):row['A']={k:memo[j] for k,j in selected.items()}
 if Bopts:
  b=max(Bopts,key=lambda r:(r[2],r[5],-r[0]))[0]
  data={n:render_one(p,m,u,b) for n,u in choose.items()}
  if all(w['tokens']<=p['estimate'] for w in data.values()):row['B']=data
 return row
def run():
 verify_files();check_file('census.sha256');check_file('forecast.sha256')
 assert filehash('results/census.jl')==Path('donor.sha256').read_text().strip()
 C={r['id']:r for r in map(json.loads,Path('results/census.jl').read_text().splitlines())}
 assert C.keys()==SCOPE
 D=Reader();rows=[];meta=Counter();tick=time.time()
 for i in sorted(D.ref):
  c=C[kh(i)];r=dict(id=kh(i),A={},B={})
  if c['pairs']:
   p=D.packet(i);t=p['table'];V=set(p['base']);N=len(p['bound'])
   assert set(p['keys'][:N])==set(map(tuple,p['bound']))
   db=projection(i,p,[*t,*[j for j in range(N) if p['keys'][j] not in V]])
   peers,_=slots(p,db);assert sorted([n,v] for n,v in peers.items())==c['pairs']
   r.update(choices(p,D.m,db,peers));meta.update(dict(donors=1,multiple=int(len(peers)>=2)))
   if r['A']:
    meta['A']+=1
    meta['options']+=len(r['offers']);meta.update(r['stats'])
    meta['case_with_discount']+=int(r['stats']['discount']>0);meta['case_with_changed_discount']+=int(r['stats']['changes_vs_text']>0)
    for n,v in r['A'].items():meta['A_diff_'+n]+=int(v['j']!=r['A']['full']['j'])
   if r['B']:
    meta['B']+=1
    for n,v in r['B'].items():meta['B_diff_'+n]+=int(v['slot']!=r['B']['structural']['slot'])
  rows.append(r)
 f=Path('results/decisions.jl');f.write_text(''.join(json.dumps(x,separators=(',',':'),sort_keys=True)+'\n' for x in rows))
 Path('results/prediction.sha256').write_text(filehash(f)+'  '+str(f)+'\n')
 out=dict(n=len(rows),prediction=filehash(f),metrics=dict(meta))
 Path('results/forecast.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(out)
if __name__=='__main__':run()
