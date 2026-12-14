from metrics import *
import sys,base64,zlib
if __name__=='__main__':
 for line in Path('SHA256SUMS').read_text().splitlines():
  expected,p=line.split('  ');assert sha(p)==expected,p
 files=json.loads(Path('numeric.z64.json').read_bytes());proof=json.loads(Path('freeze.json').read_bytes())
 assert set(files)=={'input.jsonl','old.jsonl','order.jsonl','fields.jsonl','metadata.json'}
 for k,v in files.items():
  z=zlib.decompressobj();b=z.decompress(base64.b64decode(v,validate=True),500000)
  assert z.eof and not z.unused_data and digest(b)==proof[k]
  seal(k,b.decode())
 seal('input15.jsonl',Path('input.jsonl').read_text())
 if '--refit'in sys.argv:
  import rank;rank.run()
 check()
 print('Verified.')
