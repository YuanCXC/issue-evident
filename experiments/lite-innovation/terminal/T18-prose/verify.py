from replay import *
from opportunity import *
import base64,zlib
if __name__=='__main__':
 for line in Path('SHA256SUMS').read_text().splitlines():
  expected,p=line.split('  ');assert sha(p)==expected,p
 z=zlib.decompressobj()
 t=z.decompress(base64.b64decode(b''.join(Path('inputs.z64').read_bytes().split()),validate=True),2500000)
 assert z.eof and not z.unused_data and digest(t)==json.loads(Path('freeze.json').read_bytes())['inputs.jsonl']
 seal('inputs.jsonl',t.decode())
 run();check();extra()
 R=rows('prediction.jsonl');L=rows('labels.jsonl')
 print('Total gold in all active pools:',sum(len(set(r['pool'])&set(l['gold']))for r,l in zip(R,L)))
