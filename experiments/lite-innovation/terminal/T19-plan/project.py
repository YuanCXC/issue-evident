from base import *
from observe import *
import re,gzip,sys
def main(packets,t14,plan):
 assert sha(t14/'input.jsonl')=='f5064202646c08cf43a6b7961678eba6c915c51bf12bb06c91f55ea5d60ddae8' and sha(t14/'offer.jsonl')=='47a61b1f8463cd9c8487e3c22b9abc645f74a1dffb43f535c6cb199ded4e5395'
 assert sha(plan)=='f936d679121bc9789cfa3d12a6d5404f7556d99dcc9e34835137c1ba830d8524'
 R=rows(t14/'input.jsonl');A=rows(t14/'offer.jsonl');M=json.loads(Path('metadata.json').read_bytes());assert len(R)==len(M)==len(A)==263
 Q={}
 with open(plan,'rb')as fi:
  for b in fi:
   m=re.search(br'"iid"\s*:\s*"([a-zA-Z0-9._-]+)"',b)
   if m and m[1].decode()in M:
    y=json.loads(b);assert y['iid']==m[1].decode();Q[y['iid']]=y['checks']
 assert Q.keys()==M.keys()
 Z=[]
 for r,a in zip(R,A):
  i=r['iid'];assert i==a['iid']and len(Q[i])==3
  z={k:r[k]for k in ('iid','repo','audit','transfer','pos','D','T7','n')};z['prev']=a['arms']['full'];z['members']=[];Z.append(z)
  if z['prev']is not None:continue
  h,K,markers,ss,oh=M[i];b=(packets/(i+'.json.gz')).read_bytes();assert digest(b)==h
  p=json.loads(gzip.decompress(b));assert p['iid']==i and p['snapshot_id']==ss
  cards=p['library'][:len(p['bound'])];files={cards[j]['key'][0]for j in K}
  assert digest(dump([digest(dump([i,*cards[j]['key']]).encode())for j in K]).encode())==oh
  rank={cards[j]['key'][0]:int(t)for t,j in markers.items()}
  words=terms(json.loads(p['terminal_prefix'].split('\n',1)[1])['issue'])
  pair=[(terms(t['when']),terms(t['effect']))for t in Q[i]]
  Z1=[terms(v['key'][1]+' '+'\n'.join(re.findall(r'^\d+: (.*)$',v['text'],re.M)))for v in cards]
  cnt=Counter(w for tokens in Z1 for w in tokens)
  def mass(s):return round(sum(math.log((len(cards)+1)/(1+cnt[t]))for t in sorted(s)),6)
  off=[t['path']for t in Q[i]if t['path']not in files]
  z['external']=bool(off);z['reachable']=any(t['key'][0]in off for t in cards)
  outside=[k for k in range(len(cards))if k not in K];z['rows']=0
  assert len(outside)==z['n']
  for j,k in enumerate(outside):
   path=cards[k]['key'][0]
   if path in files:continue
   z['rows']+=1;w=Z1[k]
   both=[]
   for l,g in pair:
    both.append([mass(w&l),mass(w&g)])
   bits=[int(bool((w&l)and(w&g)and len((w&l)|(w&g))>=2))for l,_ in pair for _,g in pair]
   z['members'].append([j,both,bits,mass(w&words),rank.get(path,999)])
 seal('raw.jsonl',''.join(dump(v)+'\n'for v in Z))
 print('reachable',sum(v.get('external',0)for v in Z),sum(v.get('reachable',0)for v in Z),sum(v.get('rows',0)for v in Z))
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
