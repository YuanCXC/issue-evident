"""Export only salted ID changes and issued-order prompt metadata for T10-intake. No outcomes."""
from pathlib import Path
import json,hashlib,sys
def emit(arm):
 assert arm in ('I1_full','I1_minus','I2_full','I2_minus','near','interval')
 src=Path('results/AE.jsonl');assert hashlib.sha256(src.read_bytes()).hexdigest()==Path('results/AE.sha256').read_text().split()[0]
 out=[]
 for r in map(json.loads,src.read_text().splitlines()):
  a=r['arms'][arm];pairs=[] if a['slot'] is None else [[a['slot'],a['new']]]
  out.append(dict(iid=r['iid'],snapshot_id=r['snapshot'],changes=pairs,prompt_sha256=a['hash'],prompt_tokens=a['tokens']))
 assert len(out)==263
 p=Path('results/T10_AE_'+arm+'.jsonl')
 p.write_text(''.join(json.dumps(row,separators=(',',':'))+'\n' for row in out))
 print(arm,hashlib.sha256(p.read_bytes()).hexdigest())
if __name__=='__main__':
 for arm in sys.argv[1:]:emit(arm)
