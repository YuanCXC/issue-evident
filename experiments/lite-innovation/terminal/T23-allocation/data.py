from pathlib import Path
import json,hashlib,zlib,base64
from collections import Counter,defaultdict
def digest(b):return hashlib.sha256(b).hexdigest()
def sha(p):return digest(Path(p).read_bytes())
def rows(p):return [json.loads(s)for s in Path(p).read_text().splitlines()]
def dump(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def seal(f,txt):
 p=Path(f);b=txt.encode()
 if p.exists():assert p.read_bytes()==b,f
 else:p.write_bytes(b)
def pack(f,v):seal(f,base64.b64encode(zlib.compress(dump(v).encode(),9)).decode()+'\n')
def unpack(f):return json.loads(zlib.decompress(base64.b64decode(Path(f).read_text().strip(),validate=True)))
def prepare(parent):
 a,b,c,d=parent/'t21/inputs.jsonl',parent/'t21/offers.jsonl',parent/'t12/input.jsonl',parent/'t20/input.jsonl'
 expected=['fa54f15deed4226a5a756c948e7592d4cb24d14bf271350d63d7056439da9aff','74dfece029ea3f21bc720662ab8ff844d9ed04e8d7f73b953f19821b02759b26','21318ce30dec4e25eefc6863d121197a4c0be707ade13ffedcc33c3760f30cd6','f30be2ecdbc301e0cc15908f450fc905765af37741f5f303cd25417987657fba']
 assert list(map(sha,[a,b,c,d]))==expected
 A,B,C,U=map(rows,[a,b,c,d]);P=[]
 ids=sorted(range(len(A)),key=lambda j:(-A[j]['alarms']['minus'],digest(('T20-priority:'+A[j]['iid']).encode())))[:52]
 for j,(v,t,x,y) in enumerate(zip(A,B,C,U)):
  i=v['iid'];assert i==x['iid']==y['iid'] and len(x['pos'])==v['n']
  t21=v['T14'].copy()
  if j in ids and not v['prior']:t21[t21.index(v['old'])]=t['full']
  assert len(set(t21))==10
  p={k:v[k]for k in ('iid','repo','audit','transfer','D','count','n','alarms')}
  p.update(h=y['D']['H'],pos=x['pos'],T21=t21)
  P.append(p)
 assert len(P)==263;pack('numeric.z64',P)
if __name__=='__main__':prepare(Path('..'))
