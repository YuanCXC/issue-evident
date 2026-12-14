"""Run prelocked necessary-condition screens; no ranking or gold access here."""
from am_static import *
S=('same_name','source','bind','omission','first_guard','two_exits','both_visible','cue_difference','factual_positive','swap_exists','swap_and_visible','swap_positive','swap_positive_out')
def signatures(p,wanted):
 ix=defaultdict(list);paths=defaultdict(list)
 for j,(fp,name) in enumerate(p['keys'][:len(p['bound'])]):
  if not safe(fp):continue
  z=name.split('.')
  if len(z)!=1 and not (len(z)==2 and z[1]=='__init__'):continue
  if z[0] not in wanted:continue
  ix[z[0]].append(j)
  parts=fp[:-3].split('/')
  if parts and parts[0]=='src':parts=parts[1:]
  if parts and parts[-1]=='__init__':parts=parts[:-1]
  if parts:paths[(*parts,z[0])].append(j)
 return ix,paths
def resolve(i,p,ids):
 db={};needed=defaultdict(list)
 for j in ids:needed[p['keys'][j][0]].append(j)
 for path,b in files(i,p,set(needed)):
  try:
   src=b.decode('utf-8')
   if any(c in src for c in ("\v","\f","\x1c","\x1d","\x1e","\x85","\u2028","\u2029")):continue
   rows=src.splitlines();items=actual_definitions(ast.parse(src))
  except (SyntaxError,UnicodeError,ValueError,RecursionError):continue
  for j in needed[path]:
   q=p['keys'][j][1];card=lines(p['lib'][j])
   if q not in items or not card:continue
   fn,ctor=items[q];vis={ln for ln,_ in card}
   if not all(fn.lineno<=ln<=fn.end_lineno<=len(rows) and rows[ln-1]==txt for ln,txt in card):continue
   db[j]=(fn,ctor,vis)
 return db
def probe(i,p):
 forms=calls(p['issue']);q=words(p['issue']);old=set(p['base'])
 ix,paths=signatures(p,{name for raw,path,n,kw in forms for name in (raw,path[-1] if path else raw)})
 links=[]
 for raw,path,n,kw in forms:
  entries=ix[path[-1] if path else raw]
  for j in entries:links.append((j,n,kw,bool(path and paths[path]==[j]),raw))
 db=resolve(i,p,sorted({z[0] for z in links})) if links else {}
 marks=defaultdict(set);matches=[];reachable=defaultdict(set)
 for j,n,kw,exact,raw in links:
  def record(stage):
   for tag in (['wide','strict'] if exact else ['wide']):
    marks[tag+'_'+stage].add(j)
    if p['keys'][j] not in old:marks[tag+'_outside_'+stage].add(j)
  record('same_name')
  if j not in db:continue
  record('source')
  fn,ctor,vis=db[j]
  missing=omitted(fn,ctor,n,kw)
  if missing is None:continue
  record('bind')
  if not missing:continue
  record('omission')
  for key,v in missing.items():
   if exact:reachable[key].add((j,v))
  g=branch(fn,missing)
  if not g:continue
  record('first_guard')
  name,value,predicate,arms=g
  if not arms:continue
  record('two_exits')
  exclusions=words(p['keys'][j][1])|words(raw)
  ev=endpoint(g,vis,q,exclusions)
  if ev is not None:
   record('both_visible')
   if ev[0]!=ev[1]:record('cue_difference')
   if ev[predicate(value)]>0:record('factual_positive')
  if exact:matches.append((j,name,value,predicate,ev))
 for j,name,v,pred,ev in matches:
  alt=sorted((k,u) for k,u in reachable[name] if k!=j and pred(u)!=pred(v))
  if not alt:continue
  marks['strict_swap_exists'].add(j)
  if ev is None:continue
  marks['strict_swap_and_visible'].add(j)
  if ev[pred(v)]==0:continue
  marks['strict_swap_positive'].add(j)
  if p['keys'][j] not in old:marks['strict_swap_positive_out'].add(j)
 return dict(id=kh(i),syntax=len(forms),imports=sum(bool(t[1]) for t in forms),
             hit={k:len(v) for k,v in sorted(marks.items())},files=len({p['keys'][j][0] for j in db}))
def run():
 verify_files();check_file('AM-concept.sha256');check_file('probe.sha256')
 d=Reader();rows=[];t0=time.time()
 for i in sorted(d.ref):
  p=d.packet(i);rows.append(probe(i,p))
  if len(rows)%25==0:print(len(rows),round(time.time()-t0,1),flush=True)
 assert len(rows)==177 and {z['id'] for z in rows}==SCOPE
 f=Path('results/eligibility.jl');f.write_text(''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows))
 stages={}
 keys=[tag+suffix+k for tag in ('wide','strict') for suffix in ('_','_outside_') for k in S[:9]]+['strict_'+k for k in S[9:]]
 assert all(r['hit'].keys()<=set(keys) for r in rows)
 for key in keys:
  vals=[r['hit'].get(key,0) for r in rows]
  stages[key]=dict(issues=sum(x>0 for x in vals),within_issue_distinct_definitions=sum(vals))
 assert stages['strict_swap_positive_out']['issues']<=stages['strict_outside_factual_positive']['issues']
 out=dict(n=len(rows),projection=filehash(f),syntax_shapes=sum(r['syntax'] for r in rows),
          imported_shapes=sum(r['imports'] for r in rows),syntax_issues=sum(r['syntax']>0 for r in rows),
          imported_issues=sum(r['imports']>0 for r in rows),matched_file_count=sum(r['files'] for r in rows),
          pass_to_ranking=stages['strict_swap_positive_out']['issues']>=8,stages=stages)
 Path('results/census.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(out['projection'],out['syntax_issues'],out['imported_issues'],out['pass_to_ranking'],flush=True)
 print({k:z['issues'] for k,z in stages.items() if 'outside' not in k},flush=True)
if __name__=='__main__':run()
