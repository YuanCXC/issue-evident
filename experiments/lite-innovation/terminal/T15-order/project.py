"""Extract list evidence from immutable 194 packets and the 263 T14 slates. Never uses outcome labels."""
from base import *
from observe import *
import gzip,random,sys
def extract(i,p,keys,cfg,changes):
 n=len(p['bound']);_,K,markers,ss,oh=cfg;assert ss==p['snapshot_id']and i==p['iid']
 lib=p['library'];L=K+[j for j in range(n) if j not in K]
 assert len(L)==len(set(L))==n
 actual=[digest(dump([i,*lib[j]['key']]).encode())for j in K]
 assert digest(dump(actual).encode())==oh
 T=keys['T7'].copy();D=keys['D'];A=changes['arms']['full']
 if A is not None:T[T.index(victim(keys))]=A
 order=list(range(len(K)));random.Random('198-source-final-'+i).shuffle(order)
 F={lib[j]['key'][0]:int(m)for m,j in markers.items()}
 issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
 q=terms(issue);qp=split(issue);title=split(issue.splitlines()[0]);data={}
 for j in sorted(set(T+D)):
  u=lib[L[j]];f,h=u['key'];body='\n'.join(re.findall(r'^\d+: (.*)$',u['text'],re.M))
  atom=terms(body);sub=split(body);own,_,name=h.rpartition('.')
  call=bool(re.search(r'(?<!\w)'+re.escape(name)+r'\s*\(',issue))
  fq=bool(re.search(r'(?<!\w)'+re.escape(name)+r'(?!\w)',issue))
  args=terms(re.findall(r'^.*?def\s+[\w_]+\((.*?)(?:\)|$)',body,re.M)[0]) if re.search(r'^.*?def\s+[\w_]+\(',body,re.M) else set()
  x=[1/(1+F[f])if f in F else 0,fq,call,scale(len(q&terms(own))),scale(len(split(name)&qp)),
     scale(len(q&atom)/4),scale(len(qp&sub)/4),scale(len(title&sub)),scale(len(title&split(h))),scale(len(split(f)&qp)),
     scale(len(args&q)),scale(len(atom)/20),scale(len(body)/500),name.startswith('__'),name.startswith('_')]
  a,b,m=keys['pos'][j] if j<len(K)else (21,21,0)
  data[str(j)]=[a,b,m,order.index(j) if j<len(K)else -1]+[unit(v)for v in x]
 return dict(iid=i,repo=keys['repo'],audit=keys['audit'],transfer=keys['transfer'],D=D,T14=T,n=len(K),value=data)
def main(archive,t14):
 meta=json.loads(Path('metadata.json').read_bytes());x=rows(t14/'input.jsonl');y=rows(t14/'offer.jsonl')
 assert sha(t14/'input.jsonl')=='f5064202646c08cf43a6b7961678eba6c915c51bf12bb06c91f55ea5d60ddae8'
 assert sha(t14/'offer.jsonl')=='47a61b1f8463cd9c8487e3c22b9abc645f74a1dffb43f535c6cb199ded4e5395'
 out=[]
 for k,a in zip(x,y):
  i=k['iid'];assert a['iid']==i and re.fullmatch(r'[\w.-]+',i)
  b=(archive/(i+'.json.gz')).read_bytes();assert digest(b)==meta[i][0]
  out.append(extract(i,json.loads(gzip.decompress(b)),k,meta[i],a))
 assert len(out)==263
 seal('input.jsonl',''.join(dump(z)+'\n'for z in out))
 print('pre-outcome data:',sha('input.jsonl'))
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
