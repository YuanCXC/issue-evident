"""Outcome-free list and prior-pool diagnostics. Only the original packet of each allowed task."""
from base import *
from observe import *
import sys,gzip
def project(r,cfg,packet):
 h,K,markers,ss,oh=cfg;i=r['iid']
 assert packet['iid']==i and ss==packet['snapshot_id']
 L=packet['library'][:len(packet['bound'])];U=K+[j for j in range(len(L))if j not in K]
 assert digest(dump([digest(dump([i,*L[j]['key']]).encode())for j in K]).encode())==oh
 q=json.loads(packet['terminal_prefix'].split('\n',1)[1])['issue'];Q=terms(q);title=terms(q.splitlines()[0]);N=len(U)
 atoms=[terms(L[j]['key'][1]+' '+'\n'.join(re.findall(r'^\d+: (.*)$',L[j]['text'],re.M)))for j in U]
 D=Counter(t for words in atoms for t in words)
 idf={t:math.log((N+1)/(1+D[t]))for t in Q}
 def mass(ts):return sum(idf[t]for t in sorted(ts&Q))
 weight=mass(Q);height=mass(title);base=set(range(len(K)))
 files=[L[j]['key'][0]for j in U];rank={L[j]['key'][0]:int(h) for h,j in markers.items()}
 def features(seq):
  from statistics import mean
  count=Counter(files[j]for j in seq);total=set().union(*(atoms[j]for j in seq))
  norm=[mass(atoms[j])/max(1.,weight)for j in seq]
  return [mass(total)/max(1.,weight),mass(total&title)/max(1.,height),len(total&Q)/max(1,len(Q)),
    max(norm),sorted(norm)[-2],mean(norm),max(count.values())/len(seq),min(1,len(count)/10),max(1/(1+rank.get(f,50))for f in count)]
 prior=[scale(len(Q)/40),scale(len(title)/10),scale(len(q)/1200),scale(N/300),scale(len(set(files))/30),scale(weight/60)]
 old=features(range(len(K)));wide=features(range(N))
 def data(mode):
  seq=r[mode];S=set(seq);ans=[]
  for u,j in enumerate(seq):
   a,b,p,w,*lex=r['value'][str(j)];ds=r['D'].index(j)if j in r['D']else 10
   ans.append([1/a,1/b,float(a<=10),float(b<=10),p,1/(1+ds)if ds<10 else 0,(10-ds)/10,
     max(0,1-j/len(K)),float(j in base),mass(atoms[j])/max(1.,weight),mass(atoms[j]&title)/max(1.,height),*[x/100 for x in lex]])
  active=features(seq);discard=features(base-S)
  summary=prior+wide+old+active+discard+[w-s for w,s in zip(wide,active)]+[s-d for s,d in zip(active,discard)]
  compressed=[sum(vals)/10 for vals in zip(*ans)]+[max(vals)for vals in zip(*ans)]
  return dict(X=[[unit(a)for a in v]for v in ans],H=[round(100*u)for u in summary+compressed])
 return dict(iid=i,repo=r['repo'],audit=r['audit'],transfer=r['transfer'],D=data('D'),T14=data('T14'))
def main(root):
 meta=json.loads(Path('metadata.json').read_bytes())
 assert sha('foundation.jsonl')=='cfefb08abed17e952e4fead0033ee92bb6c2e215a0e05f6b6e021807d232c0f9'
 out=[]
 for r in rows('foundation.jsonl'):
  i=r['iid'];assert re.fullmatch(r'[\w.-]+',i)
  b=(root/(i+'.json.gz')).read_bytes();assert digest(b)==meta[i][0]
  out.append(project(r,meta[i],json.loads(gzip.decompress(b))))
 assert len(out)==263
 seal('input.jsonl',''.join(dump(v)+'\n'for v in out));print('locked features',sha('input.jsonl'),len(out[0]['D']['H']),len(out[0]['D']['X'][0]))
if __name__=='__main__':main(Path(sys.argv[1]))
