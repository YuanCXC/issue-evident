from assess import *
import base64,zlib,sys
if __name__=='__main__':
 for line in Path('SHA256SUMS').read_text().splitlines():
  expected,p=line.split('  ');assert sha(p)==expected,p
 files=json.loads(Path('numeric.z64.json').read_bytes())
 assert set(files)=={'input.jsonl','foundation.jsonl','metadata.json','summary.json'}
 for k,(h,v)in files.items():
  z=zlib.decompressobj();b=z.decompress(base64.b64decode(v,validate=True),750000)
  assert z.eof and not z.unused_data and digest(b)==h
  seal(k,b.decode())
 if '--refit'in sys.argv:
  from train import run;run()
 check();print('Verified.')
