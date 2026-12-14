"""Compare hidden regular slots and pre-change wider-catalogue entries. Build features without targets."""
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
 D=r['D'];covered=set().union(*(B[j]for j in D));A=[];score=defaultdict(list);ags=Counter(fields[j]for j in D)
 for j,v in enumerate(L):
  f,g=v['key'];q=B[j]&Q;u=split(text[j]);l=min(v['source_lines']);h=max(v['source_lines'])
  matching=[t for t in D if fields[t]==f]
  d=min([abs(l-min(L[t]['source_lines']))for t in matching]+[10**8])
  gap=min([max(0,l-max(L[t]['source_lines']),min(L[t]['source_lines'])-h)for t in matching]+[10**8])
  def inv(d):return 1/(1+math.log1p(d))if d<10**8 else 0
  b=role.get((f,g),10**5)
  x=[1/(1+rank.get(f,999)),scale(mass(q)/5),scale(len(Qt&u)/3),scale(len(Title&u)),scale(len(split(g)&Qt)),
    names[j]in Q,scale(len(terms(owners[j])&Q)),scale(len(B[j])/20),scale(len(split(f)&Qt)),
    1/(1+b),b<10,inv(d),inv(gap),scale(ags[f]),any(owners[t]==owners[j]for t in matching)and bool(owners[j]),
    any(names[j]in B[t]for t in D),any(names[t]in B[j]for t in D),scale(mass(q-covered)/4),scale(mass(q&covered)/4),
    max([scale(mass((B[j]&B[t])-Q)/8)for t in D]+[0])]
  A.append([unit(v)for v in x])
  if j not in r['T14'] and j not in D:
   score['near'].append((-d,mass(q),-j));score['gap'].append((-gap,mass(q),-j));score['lex'].append((mass(q),0,-j))
 return A,{k:-max(v)[-1]for k,v in score.items()}
def build(root,R):
 M=json.loads(Path('metadata.json').read_bytes());X=[]
 for r in R:
  i=r['iid'];assert re.fullmatch(r'[\w.-]+',i)
  b=(root/(i+'.json.gz')).read_bytes();assert digest(b)==M[i][0]
  A,s=project(r,json.loads(gzip.decompress(b)),M[i]);assert len(A)==r['count'] and s=={k:v for k,v in r['simple'].items() if k!='T12'}
  X.extend(A)
 v=b''.join(bytes(y)for y in X)
 seal('matrix.z64',base64.b64encode(zlib.compress(v,9)).decode()+'\n')
 print(len(X),sha('matrix.z64'))
if __name__=='__main__':
 build(Path(sys.argv[1]),rows('inputs.jsonl'))
