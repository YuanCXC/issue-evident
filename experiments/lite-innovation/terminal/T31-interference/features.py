"""Only preterminal information. Do not use response files or target labels here."""
from data import *
import random,gzip,itertools,math
def render(card,j):
 pairs=[(int(m[1]),m[2]) for line in card['text'].split('\n') if (m:=re.fullmatch(r'(\d+): (.*)',line))]
 return dict(id='LOC_'+chr(65+j),path=card['key'][0],qname=card['key'][1],lines=[n for n,_ in pairs],source='\n'.join(v for _,v in pairs))
def words(s):return set(x.lower()for x in re.findall('[A-Za-z_][A-Za-z0-9_]*',s)if len(x)>1)
def cos(a,b):return round(len(a&b)/math.sqrt(len(a)*len(b)),8)if a and b else 0.
def cardfeat(c,j,p,n,Q,checks):
 f=c['path'];q=c['qname'];name=q.split('.')[-1];par=q.rpartition('.')[0]
 toks=words(f+' '+q+' '+c['source']);a=cos(Q,toks);mention=int(name.lower()in Q)
 file=int(any(z['path']==f for z in checks))
 plan=int(any(z['path']==f and z['symbol'].split('.')[-1]==name for z in checks))
 r=round(1/(j+1)+mention+.5*plan+.25*file+a,8);tier=4*(j<10)+2*(p<(n+1)//2)+int(mention or plan)
 return ([r,a,tier],[r,a,round(math.log1p(len(c['source']))/8,8),mention,plan,file],f,par,name,toks,toks&Q)
def link(a,j):
 return [int(a[2]==j[2]),int(a[2]==j[2]and a[3]and a[3]==j[3]or False),int(a[4]==j[4]),cos(a[5],j[5]),cos(a[6],j[6])]
def diff(a,b):return [round(i-j,8)for i,j in zip(a,b)]
def pair(h,k,ca,cb,t,p):
 if len(ca)!=len(cb):return
 z=[j for j,(a,b)in enumerate(zip(ca,cb))if a!=b]
 if len(z)!=1:return
 u=z[0];a=t[h][u];b=t[k][u]
 fields=diff(a[1],b[1]);rel=[]
 for j,x in enumerate(t[h]):
  if j==u:continue
  rel.append(diff(link(a,x),link(b,x)))
 return [h,k,u,fields,rel]
def make(C,A,F,W,U,V,T):
 from tokenizers import Tokenizer
 R=cohort(C);B=manifest(F)
 candidates={j['iid']:j['known'] for j in map(json.loads,check(A,'d456174d6a8eb89656af047c74936377f25a8fc3e9cb50df5a16f969af886810').splitlines())}
 assert len(R)==263 and set(candidates)==set(R)
 ids=sorted([k[:-8]for k in B if k.endswith('.json.gz')],key=lambda i:sha('blind-W11.'+i))
 assert len(ids)==299
 w11=dict(zip(ids,json.loads(check(W,'00a37decb0c7a72f8b6cbd5037c807e8541200a64b905d381027141a86614f76'))))
 check(T,'aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4')
 tok=Tokenizer.from_file(str(T))
 def raw(k):
  assert k in ('200_execution.jsonl','208_rows.jsonl','214.rows','200_plan.jsonl','interface.json')or k.endswith('.json.gz')and k[:-8]in R
  path,h=B[k]
  return blob(U/k if (U/k).is_file()else V/path,h)
 def tab(k):
  d={iid(s):json.loads(s)for s in raw(k).splitlines() if iid(s)in R}
  assert d.keys()==R.keys()
  return d
 X=tab('200_execution.jsonl');Y=tab('208_rows.jsonl');D=tab('214.rows');P=tab('200_plan.jsonl')
 cfg=json.loads(raw('interface.json'));m=cfg['request_config']
 assert (m['model'],m['temperature'],m['max_tokens'])==('Qwen/Qwen3-8B',0.3,128)
 head='<|im_start|>system\n'+m['system']+'<|im_end|>\n<|im_start|>user\n'
 end='<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
 named=set('django-16408 matplotlib-22835 matplotlib-23562 pytest-5413 sympy-13647 sympy-16988 matplotlib-23563 sympy-23117 sympy-14396 django-14534 sympy-22005 sympy-24909'.split())
 out=[]
 for i,r in sorted(R.items(),key=lambda z:aid(z[0])):
  packet=json.loads(gzip.decompress(raw(i+'.json.gz')));assert packet['iid']==i
  L=packet['library']+X[i]['extra'];issue=json.loads(packet['terminal_prefix'].split('\n',1)[1])['issue'];Q=words(issue);checks=P[i]['checks'];assert len(checks)==3
  ids=[X[i]['tables']['new_evidence'],Y[i]['tables']['baseline'],Y[i]['tables']['no_conflict'],D[i]['arms']['D']['table']]
  meta=[];tags=[];states=[];tables=[];alias=[];p=None
  for j,table in enumerate(ids):
   rows=[render(L[v],w)for w,v in enumerate(table)];n=len(rows)
   assert n in (25,26)
   order=list(range(n));random.Random('198-source-final-'+i).shuffle(order);disp=[order.index(v)for v in range(n)]
   if p is not None:assert p==disp
   p=disp
   text=cfg['instruction']+dump(dict(issue=issue,candidates=[rows[w]for w in order]))
   h=sha(text);keys=[sha(dump([i,c['path'],c['qname']]))for c in rows]
   assert len(set(keys))==n and [M[j],h,sha(dump(keys))]==candidates[i][j]
   if h not in tags:
    tags.append(h)
    t=[cardfeat(c,z,disp[z],n,Q,checks)for z,c in enumerate(rows)]
    states.append(t)
    tables.append([sha(dump(dict(c,id='LOC_A')))for c in rows])
    meta.append([h,len(tok.encode(head+text+end,add_special_tokens=False).ids),[v[0]for v in t]])
   alias.append(tags.index(h))
  assert meta[alias[3]][1]==D[i]['arms']['D']['estimate']
  assert w11[i][0]==int(alias[3]!=alias[2])
  pairs=[]
  for a,b in itertools.combinations(range(len(tags)),2):
   marked=pair(a,b,tables[a],tables[b],states,p)
   if marked:pairs.append(marked)
  out.append(dict(id=aid(i),repo=i.split('__')[0],dev=int(r['split']=='discovery'),strict=int(i.split('__')[-1]not in named),w=w11[i],alias=alias,disp=p,tables=meta,pairs=pairs))
 assert len({z['id']for z in out})==263
 store('candidate.b64',out)
 for key,S in [('discovery',[v for v in out if v['dev']]),('audit',[v for v in out if not v['dev']])]:
  q=[(z,pair)for z in S for pair in z['pairs']]
  d=[(z,pair)for z,pair in q if z['alias'][3]in pair[:2]]
  g=[(z,pair)for z,pair in d if z['tables'][sum(pair[:2])-z['alias'][3]][1]<=z['tables'][z['alias'][3]][1]]
  print(key,len(S),[(len(set(z['id']for z,p in w)),len(w))for w in (q,d,g)],sum(len(p[4])for _,p in q))
  if key=='discovery':assert (len(set(z['id']for z,p in q)),len(q),sum(len(p[4])for _,p in q))==(76,89,2225)
if __name__=='__main__':
 import sys
 make(*map(Path,sys.argv[1:8]))
