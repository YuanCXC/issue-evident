"""Exact anti-join evidence replay, stdlib only. Each adaptive policy sees the same projection and file-open interface."""
import sys, json, hashlib, math, itertools
from collections import defaultdict,Counter
from pathlib import Path
from functools import lru_cache
from fractions import Fraction
from statistics import median
STRATS=['certificate','no_cover','role_only','cheap','old_first','offer_first','coverage','forced_coverage','blockers','projected','all_files']
def compact(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'))+'\n'
def digest(x):return hashlib.sha256(x).hexdigest()
def objective(files,cost):
 return sum(cost[j] for j in files),len(files),tuple(sorted(files))
def opt(clauses,cost):
 """Exact minimum covering set, tie by count then canonical file order."""
 @lru_cache(None)
 def solve(inset):
  if not inset:return frozenset()
  t=min(inset,key=lambda a:(len(a),sorted(a)))
  return min((solve(frozenset(c for c in inset if i not in c))|{i} for i in sorted(t)),key=lambda s:objective(s,cost))
 assert all(clauses)
 return solve(frozenset(frozenset(a) for a in clauses))
def terms(raw):
 base=defaultdict(list);incoming={}
 for bit,(role,pos,file,f,weak) in enumerate(raw):
  if not role:base[f].append(bit)
  else:assert (pos,f) not in incoming;incoming[pos,f]=bit
 return {k:[bit]+base[k[1]] for k,bit in incoming.items()}
def pending(terms,raw,seen):
 # Each state is live unless a base predicate was proved or the candidate was refuted.
 decided=set();view={}
 for key,conj in terms.items():
  if any(i in seen and seen[i]!=raw[i][0] for i in conj):continue
  rest=[i for i in conj if i not in seen]
  if not rest:decided.add(key); continue
  view[key]=rest
 return decided,view
def schedule(method,raw,states,cost):
 U=[];op=defaultdict(list);prior=set();cand=set();q=Counter();oldq=Counter()
 for k,residual in states.items():
  local=Counter();bq=Counter()
  for i in residual:
   role,pos,j,f,h=raw[i]
   # 4/5 vs 1/5. No statistical training, no stochastic approximation to final output.
   p=4 if method=='role_only' or h else 1
   if role:cand.add(j)
   else:prior.add(j);bq[j]=max(bq[j],p)
   local[j]=max(local[j],5-p if role else p)
  for j,p in local.items():
   op[j].append(k);q[j]+=p;oldq[j]+=bq[j]
  U.append(local)
 if method=='projected':return sorted(op)
 if method=='cheap':return [min(op,key=lambda j:(cost[j],j))]
 if method=='old_first' or method=='offer_first':
  sx=prior if method=='old_first' else cand
  return [min(sx or op,key=lambda j:(cost[j],j))]
 if method=='coverage': return [min(op,key=lambda j:(-Fraction(len(op[j]),cost[j]),cost[j],j))]
 must={next(iter(z)) for z in U if len(z)==1}
 if must:return [min(must,key=lambda j:(cost[j],j))]
 if method=='forced_coverage':return [min(op,key=lambda j:(-Fraction(len(op[j]),cost[j]),cost[j],j))]
 if method=='blockers':return [min(op,key=lambda j:(-Fraction(oldq[j],cost[j]),cost[j],j))]
 allowed=set(op)
 if method in ('certificate','role_only'):
  pred=[]
  for z in U:
   likely={j for j,p in z.items() if p>=3}
   if likely:pred.append(likely)
   else:pred.extend([{j} for j in z])
  allowed=opt(pred,cost)
 else:assert method=='no_cover'
 return [min(allowed,key=lambda j:(-Fraction(q[j],cost[j]),cost[j],j))]
def queue(decisions,types):
 order=defaultdict(Counter)
 for n,f in decisions:
  kind=types[f];order[n].update(strong=int(kind in {'frame','diagnostic','message'}),literal=int(kind=='literal'),count=1)
 return sorted(order,key=lambda n:(-order[n]['strong'],-order[n]['literal'],-order[n]['count'],n))
def policy(method,raw,types,cost,open_file):
 conjs=terms(raw);found={};opened=[]
 def read(j):
  assert j not in opened and 0<=j<len(cost)
  opened.append(j);found.update(open_file(j))
 if method=='all_files':
  for j in range(len(cost)):read(j)
 else:
  while True:
   _,states=pending(conjs,raw,found)
   if not states:break
   for j in schedule(method,raw,states,cost):read(j)
 z,unresolved=pending(conjs,raw,found)
 assert not unresolved
 return sorted([n,f] for n,f in z),queue(z,types),opened
def lower(raw,bits,cost):
 demands=[]
 for L in terms(raw).values():
  zeros={raw[i][2] for i in L if bits[i]!=raw[i][0]}
  if zeros:demands.append(zeros)
  else:demands.extend([{raw[i][2]} for i in L])
 return sorted(opt(demands,cost))
def one(row):
 raw=row['raw'];cost=row['bytes'];bits=row['bits']
 assert len(bits)==len(raw)
 assert set(i[2] for i in raw)==set(range(len(cost))) and all(c>0 for c in cost)
 def reveal(j):return {i:bits[i] for i,x in enumerate(raw) if x[2]==j}
 out={}
 def rec(name,opened):
  out[name]={'visits':opened,'bytes':sum(cost[j] for j in opened),'files':len(opened)}
 for method in STRATS:
  proved,order,visits=policy(method,raw,row['types'],cost,reveal)
  assert proved==row['expected'] and order==row['order'],(method,row['id'])
  rec(method,visits)
 best=lower(raw,bits,cost)
 values={i:bits[i] for i,x in enumerate(raw) if x[2] in best}
 new,unsettled=pending(terms(raw),raw,values)
 assert not unsettled and sorted([a,f] for a,f in new)==row['expected']
 rec('hindsight',best)
 assert all(out['hindsight']['bytes']<=v['bytes']<=sum(cost) for v in out.values())
 return {k:row[k] for k in ['id','split','repo']}|dict(costs=out)
def sign(a,b):
 if a+b==0:return 1
 return round(min(1,2*sum(math.comb(a+b,i) for i in range(min(a,b)+1))/2**(a+b)),8)
def report(seq):
 n=len(seq);out={}
 for method in [*STRATS,'hindsight']:
  totals=Counter();repo=Counter();win=lose=0
  for r in seq:
   o=r['costs'][method];a=r['costs']['certificate']
   totals.update(bytes=o['bytes'],files=o['files'],nonzero=bool(o['files']))
   d=o['bytes']-a['bytes'];win+=d>0;lose+=d<0;repo[r['repo']]+=d
  out[method]=dict(totals)|dict(saving_vs_method=sum(repo.values()),cheaper=win,costlier=lose,ties=n-win-lose,paired_sign_p=sign(win,lose),bytes_saved_by_repo=dict(sorted(repo.items())),least_saving_delete_one_repo=min(sum(repo.values())-v for v in repo.values()))
 valid=[a for a in STRATS if a!='certificate']
 return dict(issues=n,passed=all(out[m]['saving_vs_method']>0 for m in valid),best_comparator=min(valid,key=lambda a:out[a]['bytes']),table=out)
def replay(source,out):
 out.mkdir(exist_ok=True,parents=True)
 projected=source.read_bytes()
 rows=list(map(json.loads,projected.splitlines()))
 scored=list(map(one,rows))
 assert len(set(x['id'] for x in scored))==263
 log=''.join(compact(s) for s in scored).encode();(out/'traces.jsonl').write_bytes(log)
 result={'projected_sha256':digest(projected),'traces_sha256':digest(log),'methods':STRATS,'parity':[len(rows),len(STRATS)],'queue_nonempty':sum(bool(r['order']) for r in rows),'covered_clauses':sum(len(terms(r['raw'])) for r in rows),'proven_new':sum(len(r['expected']) for r in rows)}
 for split in ('discovery','audit','all'):
  cohort=[r for r in scored if split=='all' or r['split']==split]
  stats=result[split]=report(cohort);print(split,len(cohort),'pass',stats['passed'],'strongest',stats['best_comparator'])
  for m,r in stats['table'].items():print(m,*(r[f] for f in ('bytes','files','nonzero','cheaper','costlier','saving_vs_method','paired_sign_p','least_saving_delete_one_repo')))
 result['screen']=result['discovery']['passed'] and result['audit']['passed']
 (out/'results.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
if __name__=='__main__':replay(*map(Path,sys.argv[1:]))
