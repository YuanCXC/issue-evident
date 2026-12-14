"""AN same-seat comparison; only frozen pre-label inputs."""
from inventory import *
from fractions import Fraction
ARMS=('full','no_debit','no_provenance','unmatched','tight','passive','nomination','frequency','unique_frequency','rotated','order','lex','near','interval')
def auxiliary(p,m,L):
 out,roots,total,uniq=plan_rows(p,m,L);old=set(p['base'])
 d={j for j,k in enumerate(p['keys'][:len(p['bound'])]) if k in old}
 keys=list(roots);rotate={k:roots[keys[(i+1)%len(keys)]] for i,k in enumerate(keys)}
 nom=Counter(j for items in roots.values() for j in items)
 freq=Counter(j for a,_,__,___ in out.values() for j in a)
 dedup={}
 for plan in p['plans']:
  for mode,v in plan['arms'].items():
   if v is None:continue
   a=out[mode,tuple(plan['options'])][0]
   assert dedup.setdefault(v['sha256'],a)==a
 assert len(dedup)==uniq
 ufreq=Counter(j for a in dedup.values() for j in a)
 spill=Counter();rot=defaultdict(Counter)
 for (mode,P),(before,_,__,___) in out.items():
  if len(P)>2:continue
  eligible=[z for z in roots if z not in P and (mode,P+(z,)) in out]
  for x,y in combinations(eligible,2):
   A,sa,ca,la=out[mode,P+(x,)];B,sb,cb,lb=out[mode,P+(y,)]
   if len(A)!=len(B) or len(sa)!=len(sb) or not sa:continue
   for add,control,U,V,attr in ((x,y,A,B,sa),(y,x,B,A,sb)):
    spill.update((U-V)-attr-before-d)
    for j in rotate[add]-rotate[control]-before-d:
     rot[j]['op']+=1;rot[j]['net']+=int(j in attr and j not in V)-int(j in V and j not in U)
 return nom,freq,ufreq,spill,rot
def F(a,b):return Fraction(a,b) if b else Fraction()
def install(p,m,n,j):
 t=p['table'].copy();L=p['lib'];assert n>=10 and not locked(p,n) and j<len(p['bound']) and p['keys'][j] not in p['base']
 cap=scalar(render(L[t[n]],n),m);t[n]=j
 assert len({p['keys'][v] for v in t})==len(t)
 h,cost=m.meter(p['iid'],p['issue'],L,t)
 units=scalar(render(L[j],n),m)
 assert units[0]>0 and fits(units,cap)
 return dict(j=j,slot=n,tokens=cost,digest=h,units=units)
def decide(p,m,L,r):
 out=dict(id=r['id'],arms={},steps={});st=out['steps']
 if not r['stats']['positive']:return out
 st['positive']=1;t=p['table'];V=set(p['base'])
 room={k:scalar(render(p['lib'][j],k),m) for k,j in enumerate(t) if k>=10 and not locked(p,k)}
 if not room:return out
 st['mutable']=1;n=max(room,key=lambda k:(room[k][0],room[k][2],k))
 features={j:Counter(v) for j,v in r['features']}
 pool={}
 for j in range(len(p['bound'])):
  if p['keys'][j] in V:continue
  c=render(L[j],n)
  if not c['lines'] or len(c['lines'])>room[n][0] or not fits(scalar(c,m),room[n]):continue
  pool[j]=c
 valid=[j for j,s in features.items() if s['direct']>s['passive'] and j in pool]
 st['valid']=len(valid)
 if not valid:return out
 st['slots']=len(pool)
 nom,freq,ufreq,spill,rot=auxiliary(p,m,L)
 by=archived(p);w=dictionary(p,by);gaps=defaultdict(list)
 for k in p['base'][:10]:
  v=L[by[k][0]]['source_lines']
  if v:gaps[k[0]].append((min(v),max(v)))
 options=[]
 for j,c in pool.items():
  s=features.get(j,Counter());off=rot[j]
  raw=F(s['direct']-s['passive'],s['op']);non=F(s['direct'],s['op']);attr=F(s['unbound']-s['passive'],s['op'])
  unrestricted=F(s['all_direct']-s['all_loss'],s['all']);strict=F(s['tight_direct']-s['tight_passive'],s['tight'])
  placebo=F(off['net'],off['op'])
  assert raw==non==attr
  lex=sum(w[q] for q in shown(c)&w.keys())
  lo,hi=min(c['lines']),max(c['lines']);z=gaps[c['path']]
  start=min((abs(lo-a) for a,b in z),default=10**7)
  interval=min((max(0,lo-b,a-hi) for a,b in z),default=10**7)
  values=(raw,non,attr,unrestricted,strict,spill[j],nom[j],freq[j],ufreq[j],placebo,-j,lex,-start,-interval)
  assert len(values)==len(ARMS);options.append((j,values))
 selected={k:max(options,key=lambda a:(a[1][q],a[1][11],-a[0])) for q,k in enumerate(ARMS)}
 assert selected['full'][0] in valid
 out['active']={k:int(selected[k][1][q]>0) for q,k in enumerate(ARMS) if q<=9}
 memo={j:install(p,m,n,j) for j in {v[0] for v in selected.values()}}
 if not all(rec['tokens']<=p['estimate'] for rec in memo.values()):st['cap_failed']=1;return out
 out['arms']={k:memo[v[0]] for k,v in selected.items()}
 assert out['arms']['full']==out['arms']['no_debit']==out['arms']['no_provenance']
 return out
def run():
 verify_files()
 for f in ('AN-concept.sha256','inventory.sha256','projection.sha256','AN-rank.sha256','rank.sha256'):check_file(f)
 C={x['id']:x for x in map(json.loads,Path('results/projection.jl').read_text().splitlines())};assert C.keys()==SCOPE
 D=Reader();rows=[];tick=time.time();counts=Counter();diff=Counter();active=Counter();prompts=set();sums=defaultdict(Counter)
 for i in sorted(D.ref):
  p=D.packet(i);r=decide(p,D.m,p['lib'][:len(p['lib'])-len(D.add[i]['extra'])],C[kh(i)]);rows.append(r)
  counts.update(r['steps'])
  if r['arms']:
   counts['matched_cases']+=1;active.update(r['active']);a=r['arms'];counts['arm_records']+=len(a)
   assert len({rec['slot'] for rec in a.values()})==1
   for name,z in a.items():
    prompts.add((i,z['digest']));diff[name]+=int(a['full']['j']!=z['j'])
    sums[name].update(dict(old_prompt=p['estimate'],prompt=z['tokens'],lines=z['units'][0],source=z['units'][1],card=z['units'][2]))
  if len(rows)%25==0:print(len(rows),round(time.time()-tick,1),dict(counts),flush=True)
 f=Path('results/decisions.jl');f.write_text(''.join(json.dumps(r,separators=(',',':'),sort_keys=True)+'\n' for r in rows))
 out=dict(n=len(rows),decisions=filehash(f),counts=counts,active=active,difference=diff,distinct_modified_prompts=len(prompts),sums=sums,
          pass_gate=(counts['matched_cases']>=8 and all(diff[k]>=4 for k in ARMS[1:])))
 Path('results/forecast.json').write_text(json.dumps(out,sort_keys=True,indent=1)+'\n')
 print(out['decisions'],dict(counts),dict(diff),len(prompts))
if __name__=='__main__':run()
