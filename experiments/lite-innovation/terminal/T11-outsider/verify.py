"""Pure JSONL reconstruction from standard zlib + base64. No network, subprocess or eval."""
import zlib,base64
from score import *
def check_manifest():
 for line in Path('SHA256SUMS').read_text().splitlines():
  expected,p=line.split('  ');assert sha(p)==expected,p
def recover():
 M=json.loads(Path('freeze.json').read_text())
 b=base64.b64decode(b''.join(Path('input.z64').read_bytes().split()),validate=True)
 z=zlib.decompressobj();s=z.decompress(b,2500000)
 assert z.eof and not z.unused_data and digest(s)==M['input.jsonl']
 seal('input.jsonl',s.decode())
if __name__=='__main__':
 check_manifest();recover();commit(list(map(choose,rows('input.jsonl'))));check()
 print('Verified projected data, all actions and all paired scores.')
