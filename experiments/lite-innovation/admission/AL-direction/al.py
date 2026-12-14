"""AL: unlabelled opportunity, never read targets or execute benchmark text."""
from common import *
from vocabulary import *
LABELS=('pair','both_defined','one_in_D','one_in_D_evidence','one_in_D_joint','missing_opposite_to_D','both_out','both_out_evidence',
        'both_out_direction','both_out_joint','both_out_mutable','both_out_card_cap','both_out_joint_card_cap','both_out_joint_prompt_cap','joint','direction','evidence')
A=('full','reverse','pair_order','pair_name','pair_lex','pair_near','pair_interval','order','name','lex','near','interval')
def split_name(name):
 s=re.sub(r'([a-z0-9])([A-Z])',r'\1_\2',name)
 s=re.sub(r'([A-Z])([A-Z][a-z])',r'\1_\2',s)
 return tuple(re.findall('[a-z]+|[0-9]+',s.lower()))
def roles(txt):
 vf=set()
 for match in re.finditer(r'[^.!?;\n\r]+',txt):
  line=match[0];x0=match.start()
  # Use standalone words rather than components of identifiers or call expressions.
  w=list(re.finditer(r'[A-Za-z0-9_]+',line))
  err=[j for j,r in enumerate(w) if r[0].lower() in FAULT]
  if not err:continue
  for j,r in enumerate(w):
   a=DIRECTION.get(r[0].lower())
   if a is None or min(abs(k-j) for k in err)>9:continue
   b,e=x0+r.start(),x0+r.end()
   if (b and txt[b-1] in '._\x60') or (e<len(txt) and txt[e] in '_\x60'):continue
   if re.match(r'\s*\(',txt[e:]):continue
   vf.add(a)
 return vf
def sibling(p):
 ix=defaultdict(lambda:[[],[]])
 for j,(path,q) in enumerate(p['keys'][:len(p['bound'])]):
  owner,_,leaf=q.rpartition('.');z=split_name(leaf)
  for pos,y in enumerate(z):
   for b,ab in enumerate(PAIRS):
    if y in ab:col=ab.index(y);plural=False
    elif ab==('load','dump') and y in ('loads','dumps'):col=('loads','dumps').index(y);plural=True
    else:continue
    ix[(path,owner,z[:pos],z[pos+1:],b,plural)][col].append(j)
 seen=set()
 for (path,owner,a,c,b,plural),(first,second) in sorted(ix.items()):
  for x in first:
   for y in second:
    assert x!=y
    key=tuple(sorted((x,y)));assert key not in seen;seen.add(key)
    yield (x,y),PAIRS[b],(path,owner,a+c)
def definition(p,j):
 name=p['keys'][j][1].rsplit('.',1)[-1]
 return any(re.match(r'^\s*(?:async\s+)?def\s+'+re.escape(name)+r'\s*\(',row) for n,row in lines(p['lib'][j]))
def evidence(p,pair,details,q):
 path,owner,stem=details;z=[];names=set()
 for j in pair:
  name=p['keys'][j][1].rsplit('.',1)[-1]
  names.add(name.strip('_').lower())
  ls=lines(p['lib'][j])
  index=next(i for i,(n,x) in enumerate(ls) if re.match(r'^\s*(?:async\s+)?def\s+'+re.escape(name)+r'\s*\(',x))
  z.append(words('\n'.join(x for _,x in ls[index+1:])))
 ownerwords=set((*stem,*split_name(owner),*split_name(Path(path).stem)))
 return (q-names)&(ownerwords|(z[0]&z[1]))
def install(p,m,n,j):
 assert not locked(p,n) and n>=10 and j<len(p['bound']) and p['keys'][j] not in p['base']
 t=p['table'].copy();old=t[n];t[n]=j
 assert len(set(p['keys'][a] for a in t))==len(t)
 h,b=m.meter(p['iid'],p['issue'],p['lib'],t)
 costs=scalar(render(p['lib'][j],n),m)
 assert fits(costs,scalar(render(p['lib'][old],n),m))
 return dict(slot=n,receiver=j,digest=h,tokens=b,units=costs)
def compare(p,m,n,pair,full,room,base,units):
 L=p['lib'];by=archived(p);w=dictionary(p,by);gaps=defaultdict(list)
 for k in p['base'][:10]:
  if k in by:
   v=L[by[k][0]]['source_lines']
   if v:gaps[k[0]].append((min(v),max(v)))
 pool=[]
 for j in range(len(p['bound'])):
  if p['keys'][j] in base or not units(n,j)[0] or not fits(units(n,j),room[n]):continue
  c=render(L[j],n);qname=c['qname'].rsplit('.',1)[-1]
  hits=len(re.findall(r'(?<!\w)'+re.escape(qname)+r'(?!\w)',p['issue']))
  lex=sum(w[v] for v in shown(c)&w.keys())
  lo,hi=min(c['lines']),max(c['lines']);z=gaps[c['path']]
  gap=min((abs(lo-a) for a,b in z),default=10**7)
  interval=min((max(0,lo-b,a-hi) for a,b in z),default=10**7)
  pool.append((j,-j,hits,lex,-gap,-interval))
 assert set(pair)<={q[0] for q in pool}
 choice={'full':full,'reverse':next(j for j in pair if j!=full)}
 for label,offers in [('',pool),('pair_',[q for q in pool if q[0] in pair])]:
  for i,key in enumerate(('order','name','lex','near','interval'),1):
   choice[label+key]=max(offers,key=lambda q:(q[i],q[3],-q[0]))[0]
 assert set(choice)==set(A)
 memo={j:install(p,m,n,j) for j in set(choice.values())}
 if any(v['tokens']>p['estimate'] for v in memo.values()):return {}
 return {k:memo[j] for k,j in choice.items()}
def probe(p,m):
 t=p['table'];V=set(p['base']);L=p['lib'];q=words(p['issue'])-set(DIRECTION)-FAULT
 direction=roles(p['issue'])
 @functools.lru_cache(None)
 def units(n,j):return scalar(render(L[j],n),m)
 room={n:units(n,j) for n,j in enumerate(t) if n>=10 and not locked(p,n)}
 seats=sorted(room,key=lambda n:(room[n][0],room[n][2],n),reverse=True);count=Counter();active=defaultdict(list)
 for pair,ab,detail in sibling(p):
  count['pair']+=1
  if not all(definition(p,j) for j in pair):continue
  count['both_defined']+=1
  evidence_words=evidence(p,pair,detail,q)
  sides=[j for j,side in zip(pair,ab) if side in direction]
  definite=len(sides)==1;joint=definite and bool(evidence_words)
  count['direction']+=int(definite);count['evidence']+=int(bool(evidence_words));count['joint']+=int(joint)
  old=[k for k in pair if p['keys'][k] in V]
  if len(old)==1:
   count['one_in_D']+=1;count['one_in_D_evidence']+=int(bool(evidence_words));count['one_in_D_joint']+=int(joint)
   count['missing_opposite_to_D']+=int(joint and sides[0] not in old)
  if old:continue
  count['both_out']+=1;count['both_out_evidence']+=int(bool(evidence_words))
  count['both_out_direction']+=int(definite);count['both_out_joint']+=int(joint)
  count['both_out_mutable']+=int(bool(seats))
  possible=[n for n in seats if all(fits(units(n,j),room[n]) for j in pair)]
  if not possible:continue
  count['both_out_card_cap']+=1
  if not joint:continue
  count['both_out_joint_card_cap']+=1
  got=False
  for n in possible:
   if all(install(p,m,n,j)['tokens']<=p['estimate'] for j in pair):
    active[n].append((len(evidence_words),pair,sides[0]));got=True;break
  count['both_out_joint_prompt_cap']+=int(got)
 z={}
 if active:
  chosen=next(n for n in seats if active[n])
  strength,pair,target=max(active[chosen],key=lambda a:(a[0],-min(a[1]),-max(a[1])))
  z=compare(p,m,chosen,pair,target,room,V,units)
 assert count.keys()<=set(LABELS)
 return dict(id=kh(p['iid']),pairs=dict(count),seats=len(room),arms=z)
def run():
 check_file('AL-concept.sha256');check_file('probe.sha256');verify_files()
 d=Reader();rows=[];tot=Counter();cases=Counter();repl=0;diff=Counter();seen=set()
 for i in sorted(d.ref):
  p=d.packet(i);r=probe(p,d.m);rows.append(r)
  tot.update(r['pairs']);cases.update(k for k,v in r['pairs'].items() if v>0)
  if r['arms']:
   repl+=1;a=r['arms'];assert len({v['slot'] for v in a.values()})==1
   assert a['reverse']['receiver']!=a['full']['receiver']
   for arm,v in a.items():
    assert v['tokens']<=p['estimate']
    diff[arm]+=int(v['receiver']!=a['full']['receiver']);seen.add((i,v['digest']))
  if len(rows)%50==0:print(len(rows),'ready',flush=True)
 assert len(rows)==len(SCOPE) and {r['id'] for r in rows}==SCOPE
 f=Path('results/decisions.jl');f.write_text(''.join(json.dumps(x,separators=(',',':'),sort_keys=True)+'\n' for x in rows))
 out=dict(n=len(rows),pred_sha256=filehash(f),held_card_available=sum(bool(r['seats']) for r in rows),
          stages={k:dict(pairs=tot[k],questions=cases[k]) for k in LABELS},
          interventions=repl,distinct_modified_prompts=len(seen),
          diffs={k:diff[k] for k in A},pass_gate=(repl>=8 and all(diff[k]>=4 for k in A if k not in ('full','order'))))
 Path('results/census.json').write_text(json.dumps(out,sort_keys=True,indent=1)+'\n')
 print(out)
if __name__=='__main__':run()
