"""T32 deployment side: no score labels or request text. Reads the original title and name catalog only."""
from io32 import *
import gzip,itertools,collections,math
def checked_rows(p,h,R):
 m={iid(b):json.loads(b)for b in check(p,h).splitlines()if iid(b)in R}
 assert set(m)==set(R)
 return m
def unique(seq):return list(dict.fromkeys(seq))
def filehash(i,k):return sha(dump([i,k]))[:20]
def choices(d,files,extra):
 p=unique(x for x,y in d)
 assert 1<=len(p)<=10 and len(set(files))==10 and len(extra)==5 and len(set(files+extra))==15
 alt=unique(p+[t for v in itertools.zip_longest(files,extra)for t in v if t])[:10]
 fill=unique(p+files)[:10];assert len(alt)==len(fill)==10
 return dict(implicit=p,fallback=alt,original=files,plain=fill)
SENSITIVE=re.compile(r'(?i)\b(?:unauthori[zs]ed|security|secret|auth|csrf|credentials?|passwords?|secrets?|injection|vulnerab\w*|xss|sqli|cve|malicious|exploit|attack|rce|authenticat\w*)\b')
TOK=re.compile(r'[a-zA-Z_][a-zA-Z_0-9]*')
ADD=set('add adds adding added support supports supporting allow allows allowing provide provides providing implement implements introducing introduce enable enables include includes expose exposes create creates permit permits ability feature enhancement missing new'.split())
BUG=set('wrong incorrect fails fail failing failure errors error bug broken crashes crash throws raises exception unexpected invalid regression'.split())
def shape(title,keys,plan,d,files):
 # No interpretation of missing member as proof of non-existence outside the catalog.
 t=TOK.findall(title);q={z.lower()for z in t if len(z)>2};add=int(bool(q&ADD));bug=int(bool(q&BUG))
 heads=set();leaves=set();bound=set();where=collections.defaultdict(set)
 for f,n in keys:
  parts=n.lower().split('.');leaves.add(parts[-1]);heads.update(parts[:-1]);where[f].update(parts);bound.add((f,n.lower()))
 have=leaves|heads
 atoms={a.lower()for a in t if len(a)>2 and (a[:1].isupper()or '_'in a)}
 dotted={(a.lower(),b.lower())for a,b in re.findall(r'([a-zA-Z_]\w*)\s*\.\s*([a-zA-Z_]\w*)',title,re.ASCII)}
 pairs={(a,b)for f,n in bound for a,b in zip(n.split('.'),n.split('.')[1:])}
 refs=[(p,k[-1],k[-2]if len(k)>1 else '') for p,s in plan if (k:=TOK.findall(s.lower()))]
 missing=sum(z not in where[f]for f,z,_ in refs);known_file=sum(f in where and bool(where[f])for f,z,_ in refs)
 own_gap=sum(a in heads and (a,z)not in pairs for f,z,a in refs if a)
 own_only=sum(z in heads-leaves for f,z,_ in refs)
 named=sum(z in leaves for f,z,_ in refs)
 paths=collections.Counter(f for f,n in d)
 first=set(files[:10]);matched=set(paths)&first
 dheads={a for f,n in d for a in n.lower().split('.')[:-1]};dleaves={n.lower().split('.')[-1]for f,n in d}
 qn=max(1,len(q));nq=max(1,len(atoms))
 voice=[add,bug,add*(1-bug),min(1.,len(t)/30),min(1.,len(atoms)/8),min(1.,len(dotted)/3)]
 generic=voice+[
  len(paths)/10,max(paths.values())/10,len(matched)/len(paths),int(d[0][0]in first),
  int(bool(q&(dheads|dleaves))),len(q&have)/qn,len(atoms&have)/nq,
  sum(z in have for _,z,_ in refs)/3,missing/3,known_file/3,
  len({p for p,s in plan})/3,sum(p in paths for p,s in plan)/3,sum(p in first for p,s in plan)/3]
 role=[int(bool(q&(heads-leaves))),int(bool(q&leaves)),int(bool(q&(dheads-dleaves))),int(bool(q&dleaves)),
       len(atoms&(heads-leaves))/nq,len(atoms&leaves)/nq,own_gap/3,own_only/3,named/3,
       int(any(a in heads and (a,b)not in pairs for a,b in dotted)),int(any((a,b)in pairs for a,b in dotted)),
       int(bool(q&heads)and not bool(q&leaves)),int(bool(q&dheads)and not bool(q&dleaves))]
 role.extend([add*role[11],add*role[12],add*(own_gap+own_only)/3,add*(1-int(bool(q&leaves)))])
 return [round(x,8)for x in generic],[round(x,8)for x in role]
def make(C,F,V,U,W,L,P):
 R=cohort(C);B=manifest(F)
 A=checked_rows(W,'8b09a9bb430f61d78a47f674e571e7070b7811a8aad373b14bae1f11a2ff901a',R)
 S=checked_rows(L/'pool.jl','6e14b8b8e32f8c5b7ec9c7d771d8cfb996ebb50b53e5c6f8c6f15a8fdf95c347',R)
 I=checked_rows(L/'imports.jl','3c569a8da502ac7c320b6edfd844de993fb3692d1187e86e79c0bf9b60712f4d',R)
 T=checked_rows(P,'8cd6fa4d4cd1f6cee4ab4c25299618ea3146851f4bf733630d4957aeb59e9b8a',R)
 plan={iid(b):json.loads(b)['checks']for b in blob(U/'200_plan.jsonl',B['200_plan.jsonl'][1]).splitlines()if iid(b)in R}
 out=[]
 for i,r in sorted(R.items(),key=lambda z:aid(z[0])):
  q,h=B[i+'.json.gz'];d=json.loads(gzip.decompress(blob(V/q,h)))
  assert d['iid']==i and d['snapshot_id']==r['snapshot_id']and not S[i]['skip']
  # Historical 214-D is the actual deployed answer; no references to target fields.
  v=A[i]['arms']['214D'];sel=[tuple(v['keys'][j])for j in v['sel']];assert len(set(sel))==len(sel)==10
  files=S[i]['files'][:10];choices0=choices(sel,files,I[i]['extra'])
  title=json.loads(d['terminal_prefix'].split('\n',1)[1])['issue'].strip().splitlines()[0][:500]
  checks=[(x['path'],x['symbol'])for x in plan[i]];assert len(checks)==3
  protect=int(bool(SENSITIVE.search(title)))
  if protect:title='';checks=[]
  keys=[(f,n)for f,n in d['bound']if not SENSITIVE.search(f.replace('_',' '))]
  generic,role=shape(title,keys,checks,sel,files)
  t=T[i]['D']
  out.append(dict(id=aid(i),repo=i.split('__')[0],dev=int(r['split']=='discovery'),protect=protect,
      generic=generic,role=role,confidence=[t[k]for k in ('max_low','gap_low','minus','full')],
      files={a:[filehash(i,f)for f in fs]for a,fs in choices0.items()},
      d=[sha(dump([i,*k]))for k in sel]))
 assert len(out)==len({r['id']for r in out})==263
 store('observed.b64',out)
 print('observed',len(out),'protected',sum(r['protect']for r in out),'generic',len(out[0]['generic']),'role',len(out[0]['role']))
if __name__=='__main__':
 import sys
 make(*map(Path,sys.argv[1:8]))
