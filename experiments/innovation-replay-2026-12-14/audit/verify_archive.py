"""Optional heavyweight check against 194, 200 sources read as data, not code.
For the lab files: python verify_archive.py ../candidate/cache
For an exact checkout: python verify_archive.py path/to/checkout
"""
from pathlib import Path
from audit_core import *
from control_text import freeze
import gzip,sys,random
def unshuffle(i,displayed):
 p=list(range(len(displayed)));random.Random('198-source-final-'+i).shuffle(p)
 return tuple(z for _,z in sorted(zip(p,displayed)))
def check(base,previous=None):
 run='runs/s3-function-locator/'
 aux='200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
 catalog='194-s3-behavior-evidence-planning/20261206-bound-verified/packets/'
 input_hash={}
 if previous is None:
  q=json.loads((root/'packet_git_hashes.json').read_text())
 else:
  x=json.loads(previous.read_text())
  assert x['sha']=='7674e774490021bcc6aea71b467d92a869484ae2'
  q={v['path']:v['sha'] for v in x['tree'] if v['type']=='blob'}
 def read(r):
  p=run+r;v=(base/p).read_bytes()
  h=hashlib.sha1(f"blob {len(v)}\x00".encode()+v).hexdigest()
  assert h==q[p],p
  input_hash[p]=h
  return v
 extra={r['iid']:r['extra'] for r in map(json.loads,read(aux).splitlines())}
 assert set(extra)==set(I)
 b={x['iid']:x for x in freeze()};diff=0
 for i in I:
  q194=json.loads(gzip.decompress(read(catalog+i+'.json.gz')))
  assert q194['iid']==i and q194['snapshot_id']==data['gold'][i]['snapshot_id']
  catalog_keys=[tuple(x['key']) for x in q194['library']+extra[i]]
  v=data['exchange'][i];r=data['candidates'][i]
  def tokeys(t): return tuple(catalog_keys[k] for k in t)
  assert tokeys(v['arms']['D']['table'])==unshuffle(i,C[i])
  assert set(tokeys(v['original']))&G[i]==set(keys(r['reference']))
  for arm in 'ABCD':
   assert set(tokeys(v['arms'][arm]['table']))&G[i]==set(keys(r['covered'][arm]))
  tx=tokeys(b[i]['text_abstain']);d=tokeys(b[i]['ast_abstain'])
  assert set(tx)&G[i]==set(d)&G[i]
  assert len(tx)==len(set(tx))==len(C[i])
  diff+=set(tx)!=set(d)
 assert diff==32
 print('Exact catalog: all 299 base, A/B/C/D and text abstention checks passed;',diff,'distinct sets.')
 if previous:dump('packet_git_hashes.json',dict(sorted(input_hash.items())))
if __name__=='__main__':check(Path(sys.argv[1]),Path(sys.argv[2]) if len(sys.argv)>2 else None)
