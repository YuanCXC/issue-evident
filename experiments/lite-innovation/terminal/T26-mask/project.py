"""Leave-self-out, placebo, self-in and inference context; no labels."""
from base import *
from observe import *
import sys,gzip,zlib,base64
def project(r,p,M):
 i=r['iid'];h,K,markers,ss,kh=M
 assert p['iid']==i and p['snapshot_id']==ss
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue'];Q=terms(issue);Qt=split(issue);Title=split(issue.splitlines()[0])
 lib=p['library'];order=K+[j for j in range(len(p['bound'])) if j not in K];L=[lib[j]for j in order]
 assert digest(dump([digest(dump([i,*lib[j]['key']]).encode())for j in K]).encode())==kh
 rank={lib[j]['key'][0]:int(t)for t,j in markers.items()};role={}
 for o in p['options']:
  arm=o['arms']['behavior']
  for j,u in enumerate(arm['heads']+arm['rest']):
   k=tuple(lib[u]['key']);role[k]=min(role.get(k,10**6),j)
 fields=[v['key'][0]for v in L];names=[v['key'][1].split('.')[-1].lower().strip('_')for v in L]
 owners=[v['key'][1].rpartition('.')[0]for v in L]
 text=[v['key'][1]+' '+'\n'.join(re.findall(r'^\d+: (.*)$',v['text'],re.M))for v in L];B=[terms(s)for s in text]
 idf={t:math.log((len(L)+1)/(d+1)) for t,d in Counter(w for v in B for w in v).items()}
 def mass(a):
  return sum(idf[t]for t in sorted(a))

 D=r['D'];position={t:j for j,t in enumerate(D)};old=r['old']
 assert old in D and old in r['T21']and D.index(old)>=5
 slots=[]
 for skip in range(10):
  ids=D[:skip]+D[skip+1:];assert len(ids)==9
  slots.append((ids,set().union(*(B[j]for j in ids)),Counter(fields[j]for j in ids)))
 def inv(d):return 1/(1+math.log1p(d))if d<10**8 else 0
 def evidence(j,f,q,l,h,skip):
  ids,covered,ags=slots[skip]
  matching=[t for t in ids if fields[t]==f]
  d=min([abs(l-min(L[t]['source_lines']))for t in matching]+[10**8])
  gap=min([max(0,l-max(L[t]['source_lines']),min(L[t]['source_lines'])-h)for t in matching]+[10**8])
  xs=[inv(d),inv(gap),scale(ags[f]),any(owners[t]==owners[j]for t in matching)and bool(owners[j]),any(names[j]in B[t]for t in ids),any(names[t]in B[j]for t in ids),scale(mass(q-covered)/4),scale(mass(q&covered)/4),max([scale(mass((B[j]&B[t])-Q)/8)for t in ids]+[0])]
  return [unit(v)for v in xs]
 out=[]
 for j,v in enumerate(L):
  f,g=v['key'];q=B[j]&Q;u=split(text[j]);l=min(v['source_lines']);h=max(v['source_lines']);b=role.get((f,g),10**5)
  stat=[1/(1+rank.get(f,999)),scale(mass(q)/5),scale(len(Qt&u)/3),scale(len(Title&u)),scale(len(split(g)&Qt)),names[j]in Q,scale(len(terms(owners[j])&Q)),scale(len(B[j])/20),scale(len(split(f)&Qt)),1/(1+b),b<10]
  # Skip 9 means fixed D[:9] in zero-based indexing. All screen comparisons use the same nine witnesses.
  skips=[position.get(j,9),9,(position[j]+1)%10 if j in position else 9,position[old]]
  seen={t:evidence(j,f,q,l,h,t)for t in set(skips)}
  out.append([unit(v)for v in stat]+sum([seen[t]for t in skips],[]))
 return out
def load(f,d):
 b=Path(f).read_bytes();assert digest(b)==d
 return json.loads(zlib.decompress(base64.b64decode(b)))
def build(root,m,t23,t24):
 R=load(t23,'c1ea8e81de89f3e66ecf03eaa5b8b0e3eb485e5417a504d8ddebb2ba8563672e')
 C=load(t24,'ac3ed16be01ed43a4b926be19d1450d978a3b986e9e9926a7d17a75f7f096067')
 assert sha(m)=='d7f1d960c7a8b0044eb6944bdcbaf1aa3fc521dab4d2ba718e2cdc9c8ed91b37'
 M=json.loads(Path(m).read_bytes());A=[];X=[]
 for x,c in zip(R,C):
  r={k:x[k]for k in ('iid','repo','audit','transfer','count','D','T21')};i=r['iid'];assert i==c['iid']
  r['old']=r['T21'][c['core'].index(c['old'])]
  b=(root/(i+'.json.gz')).read_bytes();assert digest(b)==M[i][0]
  F=project(r,json.loads(gzip.decompress(b)),M[i])
  assert len(F)==r['count'];X.extend(F);A.append(r)
 assert len(A)==263 and len(X)==126574
 seal('inputs.jsonl',''.join(dump(r)+'\n'for r in A))
 raw=b''.join(bytes(x)for x in X);assert len(raw)==126574*47
 seal('matrix.z64',base64.b64encode(zlib.compress(raw,9)).decode()+'\n')
 seal('projection.json',dump(dict(raw=digest(raw),inputs=sha('inputs.jsonl')))+'\n')
 print(len(X),sha('matrix.z64'),sha('inputs.jsonl'))
if __name__=='__main__':build(*map(Path,sys.argv[1:5]))
