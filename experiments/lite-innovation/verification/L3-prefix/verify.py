"""Independent packet checks for the anonymous bundle. Source-side rebuild is separate."""
from pathlib import Path
from collections import Counter
import hashlib,itertools,json,sys,tempfile,zlib,struct
sys.path.insert(0,str(Path(__file__).resolve().parent))
import evaluate,pressure
def check():
 root=Path('data');atoms=root/'atoms.jsonl'
 for row in Path('MANIFEST').read_text().splitlines():
  sha,f=row.split()
  assert hashlib.sha256(Path(f).read_bytes()).hexdigest()==sha,f
 def ledger(name):return {r['id']:r for r in map(json.loads,(root/name).open())}
 cost=json.loads((root/'cost.json').read_text());entries=ledger('cost_rows.jsonl');reference=ledger('atoms.jsonl')
 masks=ledger('partial.jsonl');assert len(masks)==263 and entries.keys()==masks.keys()==reference.keys()
 totals=Counter();raw=[]
 for k,m in masks.items():
  r=entries[k];mm=[bytes.fromhex(h) for h in m['meta']]
  assert len(mm)==r['records'] and sum(map(len,mm))==r['metadata']
  assert r['all_paths']==r['warm_194']==len(reference[k]['bytes'])
  assert r['logical_bytes']==sum(reference[k]['bytes'])==r['historical_only_bytes']+r['materialized_bytes']
  totals.update({a:v for a,v in r.items() if a!='id'});raw.extend(mm)
 assert totals==cost['totals']
 pos=[0,*itertools.accumulate(map(len,raw))]
 data=struct.pack('<'+'I'*len(pos),*pos)+b''.join(raw)
 assert cost['boundary']==dict(payload=pos[-1],offset4=len(data),fixed=len(raw)*max(map(len,raw)),maximum=max(map(len,raw)),zlib_offset4=len(zlib.compress(data,9)))
 with tempfile.TemporaryDirectory() as t:
  out=Path(t);evaluate.run(atoms,root,out)
  (out/'extras.jsonl').write_bytes((root/'extras.jsonl').read_bytes())
  pressure.compare(atoms,root,out)
  for f in ['traces.jsonl','results.json','pressure.json']:assert (out/f).read_bytes()==(root/f).read_bytes()
 print('OK: 263 cases; initial and adverse arms; metadata counters and costs; no source access')
if __name__=='__main__':check()
