"""Compact, score-free, identity-only outsider projection; read archived JSON as data only."""
import json,zlib,gzip,math,base64,re,hashlib,argparse
from pathlib import Path
from collections import Counter,defaultdict
def sha(b):return hashlib.sha256(b).hexdigest()
def dump(z):return json.dumps(z,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def key(i,v):return sha(dump([i,*v]).encode())
def write(f,b):
 p=Path(f)
 if p.exists():assert p.read_bytes()==b,str(f)
 else:p.write_bytes(b)
def read(p,h):
 b=p.read_bytes();assert sha(b)==h
 return b
def atoms(s):
 res=set()
 for k in re.findall('[A-Za-z_][A-Za-z0-9_]*',s):
  w=re.sub(r'([a-z0-9])([A-Z])',r'\1_\2',k)
  res.update(t for t in [k.lower().strip('_'),*w.lower().split('_')] if len(t)>=3)
 return res-set('python py init main self test tests class def and for with not the this command code function where from return get use all value'.split())
def capture(upstream,packets,meta,t23,t24):
 h=json.loads((upstream/'sealed.json').read_bytes())['digest']
 D={r['iid']:r for r in map(json.loads,read(upstream/'decisions.jl',h).splitlines())}
 M=json.loads(read(meta,'d7f1d960c7a8b0044eb6944bdcbaf1aa3fc521dab4d2ba718e2cdc9c8ed91b37'))
 T=json.loads(zlib.decompress(base64.b64decode(read(t23,'c1ea8e81de89f3e66ecf03eaa5b8b0e3eb485e5417a504d8ddebb2ba8563672e'))))
 Q=json.loads(zlib.decompress(base64.b64decode(read(t24,'ac3ed16be01ed43a4b926be19d1450d978a3b986e9e9926a7d17a75f7f096067'))))
 assert D.keys()==M.keys()=={r['iid']for r in T} and len(D)==len(T)==len(Q)==263
 output=[]
 for t,q in zip(T,Q):
  i=t['iid'];r=D[i];assert i==q['iid']
  ph,K,_,sid,kh=M[i]
  z=json.loads(gzip.decompress(read(packets/(i+'.json.gz'),ph)))
  assert sid==z['snapshot_id']==r['snapshot_id'] and z['iid']==i
  order=K+[j for j in range(len(z['bound']))if j not in K];lib=z['library']
  universe=[lib[j]['key']for j in order];scan=[key(i,k) for k in universe]
  assert len(set(scan))==len(scan)==t['count']
  old=q['allids'][q['old']];core=[q['allids'][j]for j in q['core']]
  assert core==[scan[j]for j in t['T21']] and old in core
  donor=r['donor'];blocked=False
  if donor:
   slot=donor['slot'];p=lib[slot]
   assert donor['key']==p['key']==z['bound'][donor['bound_slot']]
   assert donor['tokens']==p['tokens']and donor['lines']==len(p['source_lines'])and donor['id']==p['id']
   assert donor['text_digest']==sha(p['text'].encode())
   blocked=key(i,donor['key'])in(set(scan[:len(K)])|set(core))
  terms=lambda k:atoms(k[0]+' '+k[1])
  issue=atoms(json.loads(z['terminal_prefix'].split('\n',1)[1])['issue'])
  B=[terms(k)for k in universe];df=Counter(w for ts in B for w in ts)
  cover=set().union(*(B[j]for j in t['T21']if scan[j]!=old));U=B[scan.index(old)]&issue
  def mass(w):return sum(math.log((1+len(B))/(1+df[s]))for s in sorted(w))
  rec={k:t[k]for k in ['iid','repo','audit','transfer']}
  rec.update(core=core,old=old,blocked=blocked,alert=t['alarms']['minus'])
  for method in ('I1','I2'):
   f=r[method];out={}
   if f['fit']:
    assert donor and all(f['arms'].values())
    assert sha(json.dumps(f['arms']['full']['key'],separators=(',',':')).encode())in f['fit']
    for name,item in f['arms'].items():
     k=item['key'];hsh=key(i,k);a,b=item['span'];lines=item['source_lines']
     assert hsh not in set(scan) and item['id']==donor['id']and 0<item['tokens']<=donor['tokens']
     assert item['ranges']==[[a,min(a+7,b)]] and 0<len(lines)<=donor['lines']
     assert all(a<=n<=min(a+7,b)for n in lines)
     v=terms(k)&issue
     out[name]=[hsh,round(mass(v-cover)-mass(U-cover),8),round(mass(v)-mass(U),8)]
   else:assert not any(f['arms'].values())
   rec[method]=out
  output.append(rec)
 buf=dump(output).encode();write('projection.z64',base64.b64encode(zlib.compress(buf,9))+b'\n')
 write('intake.json',(dump(dict(decisions=h,projection=sha(buf)))+'\n').encode())
 print(h,sha(buf))
if __name__=='__main__':
 p=argparse.ArgumentParser()
 for v in 'upstream packets meta t23 t24'.split():p.add_argument(v,type=Path)
 a=p.parse_args();capture(a.upstream,a.packets,a.meta,a.t23,a.t24)
