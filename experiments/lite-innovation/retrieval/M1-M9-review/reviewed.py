"""Post hoc audit of actually sealed choices only. No new policy or inference."""
from pathlib import Path
from collections import Counter
import json,sys,hashlib,math
def alias(i):return hashlib.sha256(('Lite-M:'+i).encode()).hexdigest()[:12]
def rows(p):
 records=list(map(json.loads,Path(p).read_text().splitlines()));out={z['iid']:z for z in records};assert len(out)==len(records)
 return out
def check(p,f='decisions.jl'):
 lock=json.load(open(p/'sealed.json'));h=hashlib.sha256((p/f).read_bytes()).hexdigest();assert h==lock.get('digest',lock.get('pred_sha256'))
 return rows(p/f),h
def sign(g,l):
 n=g+l;return min(1,2*sum(math.comb(n,j) for j in range(min(g,l)+1))/2**n)
def run(R,A,B,C,D,E,F):
 expected=rows(R/'cross.jl');V=rows(R/'views.jl');Y=rows(R/'truth.jl');P=rows(R/'pool.jl');extra=rows(R/'imports.jl')
 XA,ha=check(A);XB,hb=check(B);XC,hc=check(C,'choices.jl');XD,hd=check(D);XE,he=check(E,'choices.jl');XF,hf=check(F)
 assert all(x.keys()==expected.keys() for x in (XA,XB,XC,XD,XE,XF,V)) and len(expected)==263
 scores={m:{} for m in range(1,10)};remote=set();miss=set();orig=set()
 for i in sorted(expected):
  f=Y[i]['file'];rank=P[i]['files'];old=rank[:10]+extra[i]['extra']
  assert not P[i]['skip'] and len(set(old))==len(old)==15
  if f not in rank:remote.add(i)
  if f not in old:miss.add(i)
  else:orig.add(i)
  for m,r in [(1,XA[i]['M1']),(2,XA[i]['M2']),(3,XB[i]['M3']),(4,XB[i]['M4']),(5,XC[i]),(6,XD[i]['M6']),(7,XD[i]['M7']),(8,XE[i]),(9,XF[i])]:
   k=r['n'];t={}
   for name,z in r['arms'].items():
    paths=[V[i]['files'][j] for j in z] if m==5 else z
    assert len(paths)==len(set(paths))==k and not set(paths)&set(old)
    t[name]=f in paths or f in old[:15-k]
   scores[m][i]=t
 data={}
 for m,c in scores.items():
  f={i for i,v in c.items() if v['full']};minus={i for i,v in c.items() if v['minus']}
  any_ctrl={i for i,v in c.items() if any(y for k,y in v.items() if k!='full')}
  data[m]=(f,minus,any_ctrl)
  if m in (1,2,3,4,6,7):
   pp={1:A,2:A,3:B,4:B,6:D,7:D}[m];prior=json.load(open(pp/('M%d-summary.json'%m)))['all']['hit15']
  else:prior=json.load(open({5:C,8:E,9:F}[m]/'summary.json'))['all']['hits' if m==9 else 'hit15']
  assert set(prior)==set(c[next(iter(c))])|{'original'} and prior['original']==len(orig)
  for k,total in prior.items():
   if k!='original':assert sum(t[k] for t in c.values())==total
 methods={}
 for m,(f,minus,other) in data.items():
  methods['M%d'%m]=dict(hits=len(f),over_original=[len(f-orig),len(orig-f)],over_direct=[len(f-minus),len(minus-f)],direct_only_win=sorted(map(alias,f-minus)),miss_recovered=sorted(map(alias,f-orig)),full_only_on_misses=sorted(map(alias,f-orig-other)),better_than_every_ctrl=sorted(map(alias,f-other)),shared_on_misses=len((f&other)-orig))
 def combine(ms,group):
  full=set.union(*(data[m][0] for m in ms));base=set.union(*(data[m][2] for m in ms));arm_result={}
  for label,subset in [('miss15',miss),('miss15and50',miss&remote)]:
   u=group&subset;a=u&full;b=u&base
   arm_result[label]=dict(n=len(u),full_any=len(a),ctrl_any=len(b),both=len(a&b),full_only=sorted(map(alias,a-b)),ctrl_only=sorted(map(alias,b-a)),neither=len(u-(a|b)))
  return arm_result
 frontier={}
 for name,ms in [('all',range(1,10)),('static_no_extra_prompt',[1,2,4,6,7,8,9])]:
  frontier[name]={group:combine(ms,{i for i in expected if group=='all' or P[i]['split']==group}) for group in ('all','discovery','audit')}
 c=scores[5];q1={i for i,v in c.items() if v['votes']};q2={i for i,v in c.items() if v['union']}
 ds=[sum(not i.startswith(repo+'__') for i in q1-orig)-sum(not i.startswith(repo+'__') for i in orig-q1) for repo in {i.split('__')[0] for i in expected}]
 q5=dict(vote_hits=len(q1),union_hits=len(q2),hit_disagreements=len(q1^q2),wins=sorted(map(alias,q1-orig)),losses=sorted(map(alias,orig-q1)),p=sign(len(q1-orig),len(orig-q1)),drop_one=[min(ds),max(ds)])
 return dict(digests=[ha,hb,hc,hd,he,hf],methods=methods,frontier=frontier,M5_control=q5)
if __name__=='__main__':print(json.dumps(run(*map(Path,sys.argv[1:])),sort_keys=True,indent=2))
