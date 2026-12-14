from replay import *
from opportunity import *
import sys,base64,zlib
if __name__=='__main__':
 for line in Path('SHA256SUMS').read_text().splitlines():
  expected,p=line.split('  ');assert sha(p)==expected,p
 files=json.loads(Path('numeric.z64.json').read_bytes());proof=json.loads(Path('freeze.json').read_bytes())
 assert set(files)=={'inputs.jsonl','prediction.jsonl'}
 for k,v in files.items():
  z=zlib.decompressobj();b=z.decompress(base64.b64decode(v,validate=True),3200000)
  assert z.eof and not z.unused_data and digest(b)==proof[k]
  seal(k,b.decode())
 run();check();extra()
 R=rows('prediction.jsonl');L=rows('labels.jsonl')
 for k in ['pool','eligible']:
  print(k,sum(len(v[k])for v in R),sum(len(set(v[k])&set(l['gold']))for v,l in zip(R,L)))
