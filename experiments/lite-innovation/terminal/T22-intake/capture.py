"""Rebuild compact T22 inputs, if original archived files and admission action ledgers exist.
No scores, no lookup of ground truth, no execution of project sources. Python 3.12 stdlib.
"""
from pathlib import Path
import argparse,base64,hashlib,gzip,json,random,re,zlib
from collections import defaultdict
import io,tokenize,tarfile

HERE=Path(__file__).resolve().parent
GROUPS={'admission':'AB CD E FG HI','admission-next':'J K S M','admission-next2':'N O P Q R2 T U V X Y Z AA'}
BASEHASH='2bc0e910813ca835160e89cf9aa8849f82ee7c0c2dd80d852ca8cda6d928ce23'
STAGE={'214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl':'b811456ce8f70e1c2ce0e7af535f146bf059103f8d35fa96f01d4969b14faf32',
'200-s3-evidence-queries/20261207-executable-checks/execution.jsonl':'59dade3503ae378bfc67c16ba55ca22f98e3e628ec6864ee05df31a69c1f8f70',
'168-s3-string-ids/20261203T143256-pilot/interface.json':'47cdfd14869b3e2177a791890020dc1a1efe83a31ebb8a8c0196cc7a1de4ec9e'}
def digest(b):return hashlib.sha256(b).hexdigest()
def dumps(z):return json.dumps(z,ensure_ascii=False,separators=(',',':'))
def write(f,b):
 p=Path(f)
 if p.exists():assert b==p.read_bytes(),str(p)
 else:p.write_bytes(b)
def filtered(f,R):
 out={}
 for b in open(f,'rb'):
  m=re.search(br'"iid"\s*:\s*"([a-zA-Z0-9._-]+)"',b)
  if not m or m[1].decode() not in R:continue
  i=m[1].decode();v=json.loads(b)
  assert i==v['iid'] and i not in out
  out[i]=v
 return out
def card(a,t):
 obj=[(int(m[1]),m[2])for l in a['text'].split('\n')if(m:=re.fullmatch(r'(\d+): (.*)',l))]
 return dict(id='LOC_'+chr(65+t),path=a['key'][0],qname=a['key'][1],lines=[n for n,_ in obj],source='\n'.join(v for _,v in obj))
def synthetic(i,r,lib,action,snapshots,ledgers):
 a=ledgers/'admission-next'
 wanted={x['key'][0]:x['sha'] for x in action if x.get('expanded')}
 sources={}
 if wanted:
  repo,commit,sid=json.loads((a/'static_manifest.json').read_text())[i]
  assert sid==r['snapshot_id'] and re.fullmatch('[0-9a-f]{40}',commit)
  f=snapshots/(i+'.tgz')
  assert digest(f.read_bytes())==json.loads((a/'source_digests.json').read_text())[i]
  with tarfile.open(f,mode='r|gz')as tar:
   for m in tar:
    root,sep,path=m.name.partition('/')
    if path not in wanted:continue
    assert sep and root.endswith('-'+commit)and m.isfile()and not m.issym() and not m.islnk()
    assert '..'not in path.split('/')and path.endswith('.py') and not path.startswith('/') and 0<m.size<10000000
    src=tar.extractfile(m).read()
    assert digest(src)==wanted[path]
    sources[path]=src.decode(tokenize.detect_encoding(io.BytesIO(src).readline)[0]).splitlines()
    if sources.keys()==wanted.keys():break
  assert sources.keys()==wanted.keys()
 n0=len(lib);idx={}
 for x in action:
  if x.get('expanded'):
   assert x['index']>=n0
   raw=sources[x['key'][0]];assert all(1<=n<=len(raw) for n in x['ln'])
   rows=['%s: %s'%(n,raw[n-1])for n in x['ln']]
  else:
   assert x['index']==n0
   src,l,h=x['slice'];assert 0<=src<n0 and lib[src]['key']==x['key']
   rows=[z for z in lib[src]['text'].split('\n')if re.fullmatch(r'(\d+): (.*)',z)]
   assert 0<=l<h<=len(rows);rows=rows[l:h]
  idx[id(x)]=len(lib)
  lib.append({'key':x['key'],'text':'\n'.join(rows)})
 return idx
def capture(archive,ledgers,ref,output,snapshots):
 b=(ref/'reference.jsonl').read_bytes();assert digest(b)==BASEHASH
 R={z['iid']:z for z in map(json.loads,b.splitlines())};assert len(R)==263
 for f,h in STAGE.items():assert digest((archive/f).read_bytes())==h
 d,e,g=STAGE
 D={i:v['arms']['D'] for i,v in filtered(archive/d,R).items()}
 X={i:v['extra']for i,v in filtered(archive/e,R).items()}
 instruction=json.loads((archive/g).read_bytes())['instruction']
 res=defaultdict(dict);hs={};packet_hashes=[]
 for sub,stems in GROUPS.items():
  for stem in stems.split():
   f=ledgers/sub/'results'/(stem+'.jsonl');b=f.read_bytes()
   hs[stem]=digest(b);assert hs[stem]==f.with_suffix('.sha256').read_text().split()[0],stem
   rows=filtered(f,R)
   if stem=='M':assert rows.keys()==res['S.full'].keys()
   else:assert rows.keys()==R.keys()
   for i,v in rows.items():
    assert not v.get('excluded')
    if v.get('base'):assert R[i]['base']==[digest(dumps([i,*k]).encode()) for k in v['base']]
    if 'hash'in v:assert R[i]['base_hash']==v['hash']
    for method,m in v.get('methods',{stem:v}).items():
     for a,c in m.get('arms',{}).items():
      name=method+'.'+a
      assert i not in res[name]
      if not c:continue
      swaps=c.get('swaps')
      if swaps is None:swaps=[[c.get('seat',v.get('seat')),c['index']]]
      res[name][i]=(tuple(sorted((j,k)for j,k in swaps)),c['hash'],c['tokens'],c.get('key'),c if c.get('expanded')or c.get('slice')else None)
 out={};names=sorted(res)
 for i in sorted(R):
  r=R[i];q=D[i];tbl=q['table']
  fp=archive/'194-s3-behavior-evidence-planning/20261206-bound-verified/packets'/(i+'.json.gz')
  b=fp.read_bytes();p=json.loads(gzip.decompress(b));packet_hashes.append(digest(b))
  assert i==p['iid'] and r['snapshot_id']==p['snapshot_id']
  assert q['sha256']==r['base_hash'] and q['estimate']==r['base_tokens']
  lib=p['library']+X[i];issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
  action=[res[name][i][-1]for name in names if i in res[name] and res[name][i][-1]]
  idx=synthetic(i,r,lib,action,snapshots,ledgers)
  cache={};unq={};idents=[];proposals=[];actions=[]
  def identity(k):return digest(dumps([i,*lib[k]['key']]).encode())
  def check(swaps,h,n):
   if swaps in cache:assert cache[swaps]==(h,n);return
   cache[swaps]=(h,n)
   assert 0<n<=r['base_tokens'] and len(set(x for x,_ in swaps))==len(swaps)
   sel=tbl.copy()
   for no,k in swaps:
    assert 0<=no<len(tbl) and 0<=k<len(lib)
    sel[no]=k
   cards=[card(lib[k],j)for j,k in enumerate(sel)]
   random.Random('198-source-final-'+i).shuffle(cards)
   txt=instruction+dumps(dict(issue=issue,candidates=cards))
   assert digest(txt.encode())==h
   ids=[identity(k)for k in sel];assert len(set(ids))==len(ids)
   ch=[]
   for j,v in enumerate(ids):
    if v==r['base'][j]:continue
    if v not in idents:idents.append(v)
    ch.append([j,idents.index(v)])
   if not swaps:assert not ch and h==r['base_hash']
   if h not in unq:
    unq[h]=len(proposals);proposals.append([h,n,ch])
   else:assert proposals[unq[h]]==[h,n,ch]
  check((),r['base_hash'],r['base_tokens'])
  for name in names:
   if i not in res[name]:actions.append(0);continue
   swaps,h,n,k,custom=res[name][i]
   if custom:swaps=((swaps[0][0],idx[id(custom)]),)
   if k is not None:assert len(swaps)==1 and k==lib[swaps[0][1]]['key']
   check(swaps,h,n);actions.append(unq[h])
  out[i]=[idents,proposals,actions]
 buf=dumps(dict(names=names,issues=out)).encode()
 write(output/'projection.b64',base64.encodebytes(zlib.compress(buf,9)))
 proof=dict(inputs=hs,archive=STAGE,packets=digest(dumps(packet_hashes).encode()),reference=BASEHASH,projection=digest(buf),protocol=digest((HERE/'protocol.txt').read_bytes()),method=digest((HERE/'capture.py').read_bytes()))
 write(output/'freeze.json',(json.dumps(proof,sort_keys=True,indent=2)+'\n').encode())
 print('projection',digest(buf),len(names),len(out),sum(len(v[1])-1 for v in out.values()))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('archive',type=Path);p.add_argument('ledgers',type=Path);p.add_argument('intake',type=Path);p.add_argument('--output',type=Path,default=HERE)
 p.add_argument('snapshots',type=Path);a=p.parse_args();capture(a.archive,a.ledgers,a.intake,a.output,a.snapshots)
